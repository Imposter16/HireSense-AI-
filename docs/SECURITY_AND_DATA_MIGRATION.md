# Managed deployment and legacy data handling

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
| `HIRESENSE_DATABASE_SSLMODE` | TLS mode: `verify-full` by default; `require`, `verify-ca`, or `verify-full` accepted |
| `HIRESENSE_DATABASE_SCHEMA` | Dedicated schema name; defaults to `hiresense` |
| `HIRESENSE_S3_ENDPOINT_URL` | HTTPS endpoint for the private S3-compatible service |
| `HIRESENSE_S3_BUCKET` | Private bucket name |
| `HIRESENSE_S3_REGION` | S3 region |
| `HIRESENSE_S3_ACCESS_KEY_ID` | Storage access key |
| `HIRESENSE_S3_SECRET_ACCESS_KEY` | Storage secret |
| `HIRESENSE_S3_SESSION_TOKEN` | Optional short-lived session token |

Use a dedicated PostgreSQL role that is neither a superuser nor `BYPASSRLS`.
HireSense creates or validates only its dedicated schema, checks forced
row-level security policies on every tenant table, and fails closed on unknown,
incomplete, or unsupported schemas. Do not point it at a shared application
schema.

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
