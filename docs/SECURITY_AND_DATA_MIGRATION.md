# Managed deployment and legacy data handling

## Streamlit Community Cloud setup

Community Cloud builds a fresh Linux environment from the repository on every
deploy, so runtime requirements must be explicit and committed:

- **Python 3.13.** The repository pins 3.13 in `.python-version`, and
  `pyproject.toml` requires `>=3.13`. Community Cloud defaults to 3.12 and does
  not read `runtime.txt`; select **3.13** in the app's Advanced settings at
  deploy time (and in the app settings if the version must change later). A
  3.12 build fails dependency resolution instead of running unsupported code.
- **One dependency manifest: `uv.lock`.** Community Cloud checks for `uv.lock`
  first, before `Pipfile`, `environment.yml`, `requirements.txt`, and
  `pyproject.toml`. The committed lock file is generated from
  `pyproject.toml`, pins every runtime dependency (including
  `streamlit==1.68.0`), and is verified with `uv lock --check`. Do not add a
  second dependency file alongside it; updating the lock file is the only
  dependency change required. Re-run `uv lock` after changing dependencies
  and commit the result.
- **Secrets.** Copy `.streamlit/secrets.toml.example` into the app's Secrets
  editor and replace every placeholder. The template contains placeholders
  only and is safe to commit; real values belong only in the Secrets editor or
  a gitignored local `.streamlit/secrets.toml`. Managed mode never reads
  `.env`, so OIDC, PostgreSQL, and object-storage values must come from
  secrets or protected environment variables. Hosted Groq requests require
  a personal session key; never configure a shared `GROQ_API_KEY`. Never add the
  one-time bootstrap database URL to Cloud secrets.
- **Configuration.** `.streamlit/config.toml` sets
  `enableStaticServing = false` so no repository or upload directory is
  exposed as a public URL. Keep this the only Streamlit config file in the
  repository, at the repository root.
- **Entrypoint.** Deploy `app.py` from the repository root on the release
  branch. The app must keep its existing URL; do not create a second app or
  entrypoint to change deployment settings.
- **Activation order.** Keep `[storage] managed_hr_enabled = false` until
  PostgreSQL roles, schema bootstrap, forced RLS validation, and the private
  bucket policy have all been verified with synthetic data. Changing a secret
  requires rebooting the app; rotate a compromised credential by updating the
  secret, rebooting, verifying, and then revoking the old value.

## Google OIDC

The Streamlit app is unavailable until a user authenticates. Configure Streamlit
OIDC in the deployment's secret manager using the standard `[auth]` settings:
`client_id`, `client_secret`, `redirect_uri`, `cookie_secret`, and
`server_metadata_url`. Use Google's OIDC metadata endpoint:

`https://accounts.google.com/.well-known/openid-configuration`

Client credentials belong only in the deployment secret manager or protected
environment variables; never commit them. Gmail and Google Workspace accounts
are accepted. HireSense requires a Google issuer, a non-empty `sub`, and
`email_verified` equal to boolean `true`; it does not require the `hd` claim or
an email domain. The workspace key is derived from the verified issuer and
subject, not the email address or session state. Changing the authenticated
subject clears session state.

## Managed-mode synthetic demo and HR activation

Google authentication is required in every mode. Managed mode defaults to an
immutable, read-only synthetic demo. It uses fictional records embedded in
application code and does not initialize PostgreSQL/S3, read local files,
accept uploads, offer CSV exports, or create an LLM provider.

Managed HR workflows require an explicit server-side opt-in:

- `HIRESENSE_MANAGED_HR_ENABLED=true` in the protected process environment, or
- `[storage] managed_hr_enabled = true` in Streamlit secrets.

The environment setting takes precedence; only the literal value `true`
enables managed workflows. Keep it unset/false until the deployment owner has
verified PostgreSQL role/RLS, private bucket policy, encryption, backup/restore,
network access, and operational controls using synthetic data. Enabling this
flag is an operator assertion; the application cannot independently verify
those external controls. Missing managed storage configuration after opt-in
fails closed and does not select SQLite.

## Managed storage configuration

The default `HIRESENSE_STORAGE_MODE` is `managed`. With managed HR disabled,
the authenticated synthetic demo is shown without opening storage. Missing or
invalid settings after explicit HR enablement stop startup; the app never
falls back to the historical shared SQLite database.

Set these values in protected environment variables or Streamlit's `[storage]`
secrets section (use the corresponding names without the `HIRESENSE_` prefix
in the section):

| Environment variable | Purpose |
| --- | --- |
| `HIRESENSE_DATABASE_URL` | PostgreSQL connection URI |
| `HIRESENSE_DATABASE_RUNTIME_ROLE` | Pre-created restricted role name, used by the one-off bootstrap command |
| `HIRESENSE_DATABASE_SSLMODE` | TLS mode: `verify-full` by default; `require`, `verify-ca`, or `verify-full` accepted |
| `HIRESENSE_DATABASE_SCHEMA` | Dedicated schema name; defaults to `hiresense` |
| `HIRESENSE_S3_ENDPOINT_URL` | HTTPS endpoint for the private S3-compatible service |
| `HIRESENSE_S3_BUCKET` | Private bucket name |
| `HIRESENSE_S3_REGION` | S3 region |
| `HIRESENSE_S3_ACCESS_KEY_ID` | Storage access key |
| `HIRESENSE_S3_SECRET_ACCESS_KEY` | Storage secret |
| `HIRESENSE_S3_SESSION_TOKEN` | Optional short-lived session token |

### PostgreSQL roles and explicit bootstrap

The application runtime never creates or migrates PostgreSQL schemas, tables,
indexes, or policies. It validates the existing version, role privileges,
ownership, and forced RLS policies and fails closed on any mismatch. SQLite
initialization remains unchanged for local development and tests.

Create separate login roles in the Neon SQL Editor using an authorized Neon
administrative connection. Replace the password placeholders securely; never
put real passwords in this document, source control, or command history:

```sql
CREATE ROLE hiresense_bootstrap LOGIN
    PASSWORD '<unique-bootstrap-password>'
    NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;

CREATE ROLE hiresense_runtime LOGIN
    PASSWORD '<different-runtime-password>'
    NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;

GRANT CONNECT ON DATABASE neondb
    TO hiresense_bootstrap, hiresense_runtime;
GRANT CREATE ON DATABASE neondb TO hiresense_bootstrap;
```

Do not grant role membership between these accounts. The bootstrap role will
own the new `hiresense` schema and its objects. The bootstrap command grants
the runtime role schema `USAGE`, `SELECT` on schema metadata, `SELECT`/`INSERT`/
`UPDATE`/`DELETE` on application tables, and sequence `USAGE`/`SELECT`. It does
not grant schema `CREATE`, table ownership, `TRUNCATE`, or RLS bypass. The
runtime role must not be a superuser, `BYPASSRLS`, database/schema owner, or a
member of another role. Validation also rejects database `CREATE` and
`TEMPORARY` privileges and `CREATE` on any non-system schema. The `TEMPORARY`
requirement needs one explicit database-wide step; see the next section.

### Database `TEMPORARY` privilege (required before bootstrap)

PostgreSQL grants every role `CONNECT` and `TEMPORARY` on each database through
the default `PUBLIC` privileges (`pg_database.datacl` is `NULL` until the ACL is
changed). Privileges cannot be denied per role, so
`REVOKE TEMPORARY ON DATABASE neondb FROM hiresense_runtime` on its own has no
effect while `PUBLIC` still holds the grant. Both `hiresense-db-bootstrap`
(which validates the runtime role before creating the schema) and
`hiresense-db-validate`/application startup therefore refuse a runtime role
that still holds `TEMPORARY`; a restricted runtime must not be able to create
temporary relations.

On a database dedicated to HireSense, run the following as the database owner
(for example `neondb_owner`) in the SQL Editor after selecting the exact
staging project and branch. This is a database-wide change; do not run it on a
database shared with workloads that use temporary tables.

```sql
-- 1. Read-only review: NULL datacl means the default PUBLIC grants apply.
SELECT datname, datacl FROM pg_database WHERE datname = current_database();

-- 2. Roles that can create temporary tables now (expect every role).
SELECT r.rolname
FROM pg_roles r
WHERE has_database_privilege(r.oid, current_database(), 'TEMPORARY')
ORDER BY r.rolname;

-- 3. Apply the restriction to the dedicated HireSense database.
REVOKE TEMPORARY ON DATABASE neondb FROM PUBLIC;

-- 4. Verify: this must return false for the runtime role.
SELECT has_database_privilege(
           'hiresense_runtime', current_database(), 'TEMPORARY'
       ) AS runtime_can_create_temp;

-- 5. Repeat step 2: only deliberately granted roles may remain.
SELECT r.rolname
FROM pg_roles r
WHERE has_database_privilege(r.oid, current_database(), 'TEMPORARY')
ORDER BY r.rolname;
```

Run step 3 before `hiresense-db-bootstrap`; while the runtime role still holds
`TEMPORARY`, bootstrap stops before creating the schema. If validation still
reports a `TEMPORARY` or database `CREATE` problem, confirm you connected to
the intended branch and database and recheck steps 2 and 4 rather than
loosening the check. If the database is shared and temporary tables are
required there, use a dedicated Neon project, branch, or database for HireSense
instead of weakening validation. To restore the default on a database you
deliberately share again: `GRANT TEMPORARY ON DATABASE neondb TO PUBLIC;`.

Before bootstrapping, select the exact staging project, branch, and database in
Neon. Use read-only catalog queries to verify that the configured schema does
not already exist and contains no tables:

```sql
SELECT nspname FROM pg_namespace WHERE nspname = 'hiresense';
SELECT table_name
FROM information_schema.tables
WHERE table_schema = 'hiresense';
```

If either query returns rows, stop and investigate; do not point bootstrap at
that schema. The command refuses every existing schema, including an empty
one, and performs no migration or overwrite. Take a staging backup before
proceeding.

For the one-time bootstrap process, provide these settings through a
short-lived protected environment (not the deployed app's environment):

| Variable | Value |
| --- | --- |
| `HIRESENSE_DATABASE_BOOTSTRAP_URL` | Direct Neon endpoint URI authenticated as `hiresense_bootstrap` |
| `HIRESENSE_DATABASE_RUNTIME_ROLE` | `hiresense_runtime` |
| `HIRESENSE_DATABASE_SCHEMA` | `hiresense` |
| `HIRESENSE_DATABASE_SSLMODE` | `verify-full` where Neon certificate verification is available; otherwise at least `require` |

Run the explicit command from the project environment:

```powershell
uv run hiresense-db-bootstrap
```

The bootstrap command requires the bootstrap URL and role name separately; it
never falls back to `HIRESENSE_DATABASE_URL`. It creates only a new schema.
Afterward, configure the restricted role's **pooled** Neon connection as
`HIRESENSE_DATABASE_URL` and validate it without enabling managed HR or
configuring object storage:

```powershell
uv run hiresense-db-validate
```

The validation command is read-only and checks that the current connection
role is restricted, does not own the schema/tables, has only the required
application grants, and sees the supported forced-RLS policies. Do not add the
bootstrap URL to Cloud secrets. Keep `HIRESENSE_MANAGED_HR_ENABLED` unset or
false; Cloud continues to render the authenticated synthetic demo without
connecting to PostgreSQL.

Use the pooled endpoint (`-pooler`) for `HIRESENSE_DATABASE_URL`. Each app
transaction configures `search_path` and `hiresense.workspace_id` with
transaction-local `set_config(..., true)` calls, so context is reset at commit
or rollback and does not depend on session state. The explicit bootstrap may
use Neon’s direct endpoint. The app validates forced row-level security on
every tenant table and fails closed on unknown, incomplete, or unsupported
schemas. Do not point it at a shared application schema.

### Credential rotation

If a database or API credential is pasted into chat, a terminal transcript, or
another unapproved location, treat it as compromised. Rotate it in the
provider's console, replace it in the protected secret store, restart/redeploy
the service, verify the new credential, and revoke the old one. Rotate
bootstrap and runtime credentials independently. Never log DSNs or print
secret values; the bootstrap and validation commands emit only status messages.

Use a private bucket with public access blocked and a bucket policy restricted
to the app's required operations. Resume object keys are prefixed by the
authenticated workspace ID; the app uses authenticated object-store requests,
server-side encryption, and does not create public or presigned URLs. Configure
provider-side encryption, backups, retention, access logging, and recovery
according to the deployment's HR-data policy. Startup verifies bucket
accessibility, but S3-compatible APIs do not provide a provider-neutral way
for this app to prove the bucket's public-access policy; verify that policy
outside the application.

`sqlite-dev` and `sqlite-test` are local-only modes. An unmarked runtime is
classified as hosted; setting `HIRESENSE_STORAGE_MODE` to either SQLite mode
then fails closed. The Windows `run-local.ps1` launcher sets the explicit
`HIRESENSE_LOCAL_DEV=1` marker, selects `sqlite-dev`, and sets a dedicated data
root under `%LOCALAPPDATA%\HireSense\local-dev`, requiring no managed backend
settings. Do not set the local marker in a hosted deployment.
Local SQLite stores are isolated beneath
`HIRESENSE_DATA_DIR/workspaces/<workspace-hash>`.
They are not a production HR-data backend. `.env` loading is limited to
explicit `sqlite-dev`; managed mode reads backend settings only from the
process environment or Streamlit secrets. The unauthenticated legacy CLI is
disabled in managed mode.

Managed ranking CSV generation requires the current workspace store and
re-resolves requested rows through its scoped repositories before
serialization. Screening-result CSV export accepts persisted screening IDs
plus the current workspace store; it reloads the job, candidate, file, and
screening records before writing. Raw transient result objects are rejected.
The unauthenticated legacy CLI does not write candidate CSV files.

## Existing shared SQLite data and uploads

The old shared SQLite database and `uploads/<sha256>.pdf` files have no
trustworthy workspace owner. The application does not open, modify, migrate,
assign, or delete those records automatically. Its per-identity workspace
path is separate; an unowned database presented directly to the new local
store is rejected without changing its schema or contents.

Before any separately approved migration:

1. Stop the old application and prevent writes.
2. Have an authorized data custodian create one encrypted, access-restricted
   offline backup containing the database and its corresponding upload files.
   Record a cryptographic checksum for the backup and retain the decryption
   key separately. Do not place the backup in the application workspace,
   source control, email, or an unapproved cloud location.
3. Keep the original data and backup restricted as a legacy archive. No
   authenticated user can view it through the current app.
4. Establish ownership only through a documented, offline process approved by
   the data controller. Do not infer ownership from a Google email address,
   domain, first login, candidate contact, or file name.
5. Any future import must be designed and tested on a disposable copy after
   ownership is mapped and approved. Preserve the original backup until the
   imported record counts and file checksums have been independently verified.

There is no automatic legacy importer in this release. Do not use the old
database as the configured PostgreSQL database or copy its files into a
workspace prefix. A new deployment requires a fresh dedicated PostgreSQL
schema and private object-storage bucket. Do not process real HR data until
those managed services, access policies, backups, and operational controls are
provisioned and independently validated.

## Verification boundaries

Automated tests use temporary SQLite databases, fictional records/PDF bytes,
mocked S3 calls, and mocked LLM providers. They do not prove compatibility with
a particular PostgreSQL or S3-compatible vendor. Before production, validate
the configured database role/RLS, network access, object permissions,
encryption, backup/restore, and deletion behavior in a non-production
environment using synthetic data.
