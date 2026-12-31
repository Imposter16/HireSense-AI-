"""Workspace-scoped SQLite development and managed PostgreSQL persistence."""

from __future__ import annotations

import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from hiresense.config import (
    PostgresConfig,
    StorageConfigurationError,
)

def _postgres_connection_failure_hint(exc: Exception) -> str:
    """Classify connection failures without exposing driver text or secrets."""
    state = getattr(exc, "sqlstate", None)
    # libpq connection errors often lack SQLSTATE. Inspect the message only
    # in memory; return exclusively fixed, credential-free text.
    detail = str(exc).lower()
    if state in {"28P01", "28000"} or any(
        token in detail
        for token in ("password authentication failed", "authentication failed",
                      "invalid password", "password required", "no password supplied",
                      "role does not exist", "sasl authentication")
    ):
        return "Authentication rejected: verify the restricted runtime role and password."
    if state == "3D000" or ("database" in detail and "does not exist" in detail):
        return "Database not found: verify the database name and endpoint."
    if "channel binding" in detail or "channel_binding" in detail:
        return "TLS channel binding failed: verify the driver and endpoint."
    if any(token in detail for token in (
        "certificate", "sslrootcert", "ssl mode", "sslmode", "tls", "ssl error",
    )):
        return "TLS verification failed: verify the trusted CA and endpoint hostname."
    if any(token in detail for token in (
        "could not translate host name", "name or service not known",
        "temporary failure in name resolution", "getaddrinfo", "dns",
        "nodename nor servname",
    )):
        return "DNS resolution failed: verify the PostgreSQL endpoint."
    if any(token in detail for token in ("timeout", "timed out")):
        return "Connection timed out: verify compute availability and network access."
    if any(token in detail for token in (
        "connection refused", "network is unreachable", "no route to host",
        "connection reset", "server closed the connection",
    )):
        return "Network connection failed: verify the endpoint and compute availability."
    return "Check the private connection settings and network access."


SCHEMA_VERSION = 4
POSTGRES_SCHEMA_VERSION = 1

_MIGRATION_V1 = """
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace_id TEXT NOT NULL,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    must_have_skills TEXT NOT NULL,
    nice_to_have_skills TEXT NOT NULL,
    min_experience_years INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (workspace_id, id)
);

CREATE TABLE IF NOT EXISTS candidates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace_id TEXT NOT NULL,
    name TEXT NOT NULL,
    email TEXT NOT NULL DEFAULT '',
    phone TEXT NOT NULL DEFAULT '',
    review_status TEXT NOT NULL DEFAULT 'Needs Review'
        CHECK (review_status IN
               ('Needs Review', 'Shortlisted', 'Rejected', 'On Hold')),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (workspace_id, id)
);

CREATE TABLE IF NOT EXISTS resume_files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace_id TEXT NOT NULL,
    candidate_id INTEGER NOT NULL,
    original_filename TEXT NOT NULL,
    stored_path TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    page_count INTEGER,
    created_at TEXT NOT NULL,
    UNIQUE (workspace_id, candidate_id, sha256),
    UNIQUE (workspace_id, id),
    FOREIGN KEY (workspace_id, candidate_id)
        REFERENCES candidates(workspace_id, id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS screening_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace_id TEXT NOT NULL,
    job_id INTEGER NOT NULL,
    candidate_id INTEGER NOT NULL,
    resume_file_id INTEGER NOT NULL,
    experience_years REAL NOT NULL,
    keyword_score REAL NOT NULL,
    llm_score INTEGER NOT NULL,
    final_score REAL NOT NULL,
    matched_must_have TEXT NOT NULL,
    matched_nice_to_have TEXT NOT NULL,
    reason TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (workspace_id, job_id, resume_file_id),
    UNIQUE (workspace_id, id),
    FOREIGN KEY (workspace_id, job_id)
        REFERENCES jobs(workspace_id, id) ON DELETE CASCADE,
    FOREIGN KEY (workspace_id, candidate_id)
        REFERENCES candidates(workspace_id, id) ON DELETE CASCADE,
    FOREIGN KEY (workspace_id, resume_file_id)
        REFERENCES resume_files(workspace_id, id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS duplicate_decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace_id TEXT NOT NULL,
    candidate_id INTEGER NOT NULL,
    matched_candidate_id INTEGER NOT NULL,
    decision TEXT NOT NULL CHECK (decision IN ('linked', 'ignored')),
    created_at TEXT NOT NULL,
    UNIQUE (workspace_id, candidate_id, matched_candidate_id),
    FOREIGN KEY (workspace_id, candidate_id)
        REFERENCES candidates(workspace_id, id) ON DELETE CASCADE,
    FOREIGN KEY (workspace_id, matched_candidate_id)
        REFERENCES candidates(workspace_id, id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS hiresense_workspace (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    workspace_id TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_candidates_email
    ON candidates(workspace_id, email);
CREATE INDEX IF NOT EXISTS idx_candidates_phone
    ON candidates(workspace_id, phone);
CREATE INDEX IF NOT EXISTS idx_resume_files_sha
    ON resume_files(workspace_id, sha256);
CREATE INDEX IF NOT EXISTS idx_screenings_job
    ON screening_results(workspace_id, job_id);
CREATE INDEX IF NOT EXISTS idx_screenings_candidate
    ON screening_results(workspace_id, candidate_id);
"""

_MIGRATION_V2 = """
ALTER TABLE jobs ADD COLUMN location TEXT NOT NULL DEFAULT '';
ALTER TABLE jobs ADD COLUMN employment_type TEXT NOT NULL DEFAULT '';
ALTER TABLE jobs ADD COLUMN archived_at TEXT;

CREATE INDEX IF NOT EXISTS idx_jobs_archived ON jobs(archived_at);
"""

_MIGRATION_V3 = """
ALTER TABLE screening_results
    ADD COLUMN employment_history TEXT NOT NULL DEFAULT '[]';
ALTER TABLE screening_results
    ADD COLUMN employment_history_extracted INTEGER NOT NULL DEFAULT 0;
"""

_MIGRATION_V4 = """
CREATE INDEX IF NOT EXISTS idx_jobs_workspace ON jobs(workspace_id, id);
CREATE INDEX IF NOT EXISTS idx_candidates_workspace
    ON candidates(workspace_id, id);
CREATE INDEX IF NOT EXISTS idx_resume_files_workspace
    ON resume_files(workspace_id, id);
CREATE INDEX IF NOT EXISTS idx_screenings_workspace
    ON screening_results(workspace_id, id);
CREATE INDEX IF NOT EXISTS idx_duplicates_workspace
    ON duplicate_decisions(workspace_id, id);
"""

MIGRATIONS: tuple[str, ...] = (
    _MIGRATION_V1,
    _MIGRATION_V2,
    _MIGRATION_V3,
    _MIGRATION_V4,
)


def utc_now() -> str:
    """Return a stable UTC ISO-8601 timestamp for stored rows."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Database:
    """Owns one isolated SQLite development/test workspace."""

    def __init__(self, path: str | Path, workspace_id: str) -> None:
        self.path = Path(path)
        self.workspace_id = workspace_id

    def connect(self) -> sqlite3.Connection:
        """Open a connection with foreign keys and dict-like rows enabled."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        """Yield a connection in a transaction and always close it."""
        connection = self.connect()
        try:
            yield connection
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    def initialize(self) -> None:
        """Create or migrate the schema to :data:`SCHEMA_VERSION`."""
        with self.connection() as connection:
            current = int(
                connection.execute("PRAGMA user_version").fetchone()[0]
            )
            tables = {
                row["name"]
                for row in connection.execute(
                    """
                    SELECT name FROM sqlite_master
                    WHERE type = 'table' AND name NOT LIKE 'sqlite_%'
                    """
                ).fetchall()
            }
            if current and "hiresense_workspace" not in tables:
                raise StorageConfigurationError(
                    "This SQLite database has no trusted workspace owner "
                    "marker and was left unchanged. Choose a new isolated "
                    "development data directory."
                )
            if not current and tables:
                raise StorageConfigurationError(
                    "This SQLite file already contains unowned tables and "
                    "was left unchanged."
                )
            if current > len(MIGRATIONS):
                raise RuntimeError(
                    "This database was created by a newer HireSense version. "
                    "Update the app instead of downgrading."
                )
            if current:
                owner = connection.execute(
                    "SELECT workspace_id FROM hiresense_workspace "
                    "WHERE singleton = 1"
                ).fetchone()
                if owner is None or owner["workspace_id"] != self.workspace_id:
                    raise StorageConfigurationError(
                        "This SQLite workspace has no matching owner marker "
                        "and was left unchanged."
                    )
            for version, script in enumerate(
                MIGRATIONS[current:], start=current + 1
            ):
                connection.executescript(script)
                connection.execute(f"PRAGMA user_version = {version}")
            if not current:
                connection.execute(
                    """
                    INSERT INTO hiresense_workspace (singleton, workspace_id)
                    VALUES (1, ?)
                    """,
                    (self.workspace_id,),
                )
            connection.commit()

    def schema_version(self) -> int:
        """Return the stored schema version."""
        with self.connection() as connection:
            return int(
                connection.execute("PRAGMA user_version").fetchone()[0]
            )


class _PostgresConnection:
    """Small DB-API adapter retaining the repository's ``?`` placeholders."""

    def __init__(self, connection: Any) -> None:
        self._connection = connection

    def execute(self, query: str, parameters: tuple | list = ()) -> Any:
        return self._connection.execute(query.replace("?", "%s"), parameters)


class PostgresDatabase:
    """Tenant-scoped PostgreSQL access with forced row-level security."""

    _TABLES = (
        "jobs",
        "candidates",
        "resume_files",
        "screening_results",
        "duplicate_decisions",
    )

    def __init__(
        self,
        settings: PostgresConfig,
        workspace_id: str | None = None,
    ) -> None:
        schema = settings.database_schema
        if (
            not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,62}", schema)
            or schema.lower() in {"public", "information_schema"}
            or schema.lower().startswith("pg_")
        ):
            raise StorageConfigurationError(
                "A dedicated, non-system PostgreSQL schema is required."
            )
        if workspace_id is not None and (
            len(workspace_id) != 64
            or any(char not in "0123456789abcdef" for char in workspace_id)
        ):
            raise StorageConfigurationError("Invalid workspace identifier.")
        self.settings = settings
        self.workspace_id = workspace_id

    @staticmethod
    def _is_strict_workspace_policy(expression: Any) -> bool:
        if not isinstance(expression, str):
            return False
        compact = re.sub(r"[\s()']", "", expression.lower()).replace(
            "::text", ""
        )
        return compact == (
            "workspace_id=current_settinghiresense.workspace_id,true"
        )

    @classmethod
    def _has_strict_workspace_policies(cls, policy_rows: list[Any]) -> bool:
        policies: dict[str, list[Any]] = {
            table: [] for table in cls._TABLES
        }
        for row in policy_rows:
            table = str(row["tablename"])
            if table not in policies:
                return False
            policies[table].append(row)
        return all(
            len(table_policies) == 1
            and table_policies[0]["policyname"]
            == "hiresense_workspace_isolation"
            and table_policies[0]["permissive"] == "PERMISSIVE"
            and table_policies[0]["cmd"] == "ALL"
            and cls._is_strict_workspace_policy(table_policies[0]["qual"])
            and cls._is_strict_workspace_policy(
                table_policies[0]["with_check"]
            )
            for table_policies in policies.values()
        )

    def _connect(self) -> Any:
        # Keep driver imports outside the connection handler: a missing or
        # broken psycopg install is not a database/network failure, and
        # reporting it as one hides the real cause of startup problems.
        import psycopg
        from psycopg.rows import dict_row

        try:
            # Community Cloud's bundled libpq may not discover the OS trust
            # store via the special "system" value. Use the installed Mozilla
            # CA bundle explicitly for this setting; preserve custom CA files,
            # sslmode and channel binding. Never retry with weaker TLS.
            from psycopg.conninfo import conninfo_to_dict

            kwargs: dict[str, Any] = {}
            if (
                self.settings.database_sslmode in {"verify-full", "verify-ca"}
                and conninfo_to_dict(self.settings.database_url).get("sslrootcert")
                == "system"
            ):
                import certifi

                kwargs["sslrootcert"] = certifi.where()

            return psycopg.connect(
                self.settings.database_url,
                sslmode=self.settings.database_sslmode,
                connect_timeout=10,
                row_factory=dict_row,
                **kwargs,
            )
        except psycopg.Error as exc:  # Never echo a DSN or credential.
            raise StorageConfigurationError(
                "Managed PostgreSQL is unavailable. "
                + _postgres_connection_failure_hint(exc)
            ) from None

    @contextmanager
    def connection(self) -> Iterator[_PostgresConnection]:
        if self.workspace_id is None:
            raise StorageConfigurationError(
                "A verified workspace is required for PostgreSQL access."
            )

        raw = self._connect()
        try:
            raw.execute(
                "SELECT set_config('search_path', %s, true)",
                (self._search_path_value(),),
            )
            raw.execute(
                "SELECT set_config('hiresense.workspace_id', %s, true)",
                (self.workspace_id,),
            )
            yield _PostgresConnection(raw)
            raw.commit()
        except BaseException:
            raw.rollback()
            raise
        finally:
            raw.close()

    def _search_path_value(self) -> str:
        schema = self.settings.database_schema.replace('"', '""')
        return f'pg_catalog, "{schema}"'

    def _bootstrap_search_path_value(self) -> str:
        """Resolve unqualified bootstrap DDL to the application schema.

        ``pg_catalog`` is searched implicitly first when it is absent from
        ``search_path``, but an explicit entry keeps its listed position. The
        runtime keeps it first; bootstrap places the empty target schema
        first so ``CREATE TABLE``/``CREATE INDEX`` never target
        ``pg_catalog``, where the bootstrap role has no ``CREATE``.
        """
        schema = self.settings.database_schema.replace('"', '""')
        return f'"{schema}", pg_catalog'

    def bootstrap(self, runtime_role: str) -> None:
        """Create a fresh schema using this instance's privileged connection."""
        from psycopg import sql

        if (
            not runtime_role
            or not runtime_role[0].isalpha()
            or not runtime_role.replace("_", "").isalnum()
        ):
            raise StorageConfigurationError(
                "The PostgreSQL runtime role name is invalid."
            )

        raw = self._connect()
        try:
            bootstrap_role = raw.execute(
                """
                SELECT roles.rolname AS role_name, rolsuper, rolbypassrls,
                       rolcreatedb, rolcreaterole, rolinherit,
                       has_database_privilege(
                           current_user, current_database(), 'CREATE'
                       ) AS database_create,
                       EXISTS (
                           SELECT 1 FROM pg_auth_members
                           WHERE member = roles.oid
                       ) AS has_role_memberships
                FROM pg_roles AS roles WHERE rolname = current_user
                """
            ).fetchone()
            if bootstrap_role is None or any(
                bootstrap_role[name]
                for name in (
                    "rolsuper",
                    "rolbypassrls",
                    "rolcreatedb",
                    "rolcreaterole",
                    "rolinherit",
                    "has_role_memberships",
                )
            ) or not bootstrap_role["database_create"]:
                raise StorageConfigurationError(
                    "Use a dedicated NOINHERIT, non-superuser bootstrap role "
                    "with database CREATE and without role memberships or "
                    "BYPASSRLS."
                )
            if bootstrap_role["role_name"] == runtime_role:
                raise StorageConfigurationError(
                    "The bootstrap and runtime PostgreSQL roles must be "
                    "different."
                )

            runtime = raw.execute(
                """
                SELECT oid, rolcanlogin, rolsuper, rolbypassrls, rolcreatedb,
                       rolcreaterole, rolinherit,
                       has_database_privilege(
                           oid, current_database(), 'CREATE'
                       ) AS database_create,
                       has_database_privilege(
                           oid, current_database(), 'TEMPORARY'
                       ) AS database_temp,
                       EXISTS (
                           SELECT 1
                           FROM pg_namespace ns
                           WHERE ns.nspname <> 'information_schema'
                             AND left(ns.nspname, 3) <> 'pg_'
                             AND has_schema_privilege(oid, ns.oid, 'CREATE')
                       ) AS any_schema_create
                FROM pg_roles WHERE rolname = %s
                """,
                (runtime_role,),
            ).fetchone()
            if (
                runtime is None
                or not runtime["rolcanlogin"]
                or runtime["rolsuper"]
                or runtime["rolbypassrls"]
                or runtime["rolcreatedb"]
                or runtime["rolcreaterole"]
                or runtime["rolinherit"]
                or runtime["database_create"]
                or runtime["database_temp"]
                or runtime["any_schema_create"]
            ):
                raise StorageConfigurationError(
                    "The pre-created runtime role must be LOGIN, "
                    "non-superuser, "
                    "NOINHERIT, NOCREATEDB, NOCREATEROLE, and NOBYPASSRLS."
                )
            membership = raw.execute(
                """
                SELECT EXISTS (
                    SELECT 1 FROM pg_auth_members
                    WHERE member = %s
                ) AS has_role_memberships
                """,
                (runtime["oid"],),
            ).fetchone()
            if membership is None or membership["has_role_memberships"]:
                raise StorageConfigurationError(
                    "The runtime role must not inherit privileges from other "
                    "PostgreSQL roles."
                )

            schema_exists = raw.execute(
                "SELECT EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = %s) "
                "AS schema_exists",
                (self.settings.database_schema,),
            ).fetchone()
            if schema_exists is None or schema_exists["schema_exists"]:
                raise StorageConfigurationError(
                    "Bootstrap only creates a new, absent schema. Existing "
                    "schemas are never migrated or overwritten."
                )

            raw.execute(
                sql.SQL("CREATE SCHEMA {}").format(
                    sql.Identifier(self.settings.database_schema)
                )
            )
            raw.execute(
                "SELECT set_config('search_path', %s, true)",
                (self._bootstrap_search_path_value(),),
            )
            connection = _PostgresConnection(raw)
            self._create_application_tables(connection)
            for table in self._TABLES:
                connection.execute(
                    f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY"
                )
                connection.execute(
                    f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY"
                )
                connection.execute(
                    f"""
                    CREATE POLICY hiresense_workspace_isolation ON {table}
                    USING (workspace_id =
                           current_setting('hiresense.workspace_id', true))
                    WITH CHECK (workspace_id =
                                current_setting('hiresense.workspace_id', true))
                    """
                )
            connection.execute(
                "INSERT INTO hiresense_schema_meta (singleton, version) "
                "VALUES (1, ?)",
                (POSTGRES_SCHEMA_VERSION,),
            )

            schema_identifier = sql.Identifier(self.settings.database_schema)
            role_identifier = sql.Identifier(runtime_role)
            table_identifiers = sql.SQL(", ").join(
                sql.Identifier(table) for table in self._TABLES
            )
            raw.execute(
                sql.SQL("REVOKE ALL ON SCHEMA {} FROM PUBLIC").format(
                    schema_identifier
                )
            )
            raw.execute(
                sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(
                    schema_identifier, role_identifier
                )
            )
            raw.execute(
                sql.SQL("REVOKE CREATE ON SCHEMA {} FROM {}").format(
                    schema_identifier, role_identifier
                )
            )
            raw.execute(
                sql.SQL("GRANT SELECT ON TABLE {} TO {}").format(
                    sql.Identifier("hiresense_schema_meta"), role_identifier
                )
            )
            raw.execute(
                sql.SQL(
                    "GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE {} TO {}"
                ).format(table_identifiers, role_identifier)
            )
            raw.execute(
                sql.SQL(
                    "GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA {} TO {}"
                ).format(schema_identifier, role_identifier)
            )
            raw.commit()
        except StorageConfigurationError:
            raw.rollback()
            raise
        except Exception:  # noqa: BLE001 - never echo a DSN or credential
            raw.rollback()
            raise StorageConfigurationError(
                "PostgreSQL bootstrap failed. Verify the one-time bootstrap "
                "permissions and that the target schema is new."
            ) from None
        finally:
            raw.close()

    @classmethod
    def _create_application_tables(
        cls, connection: _PostgresConnection
    ) -> None:
        connection.execute(
            """
            CREATE TABLE hiresense_schema_meta (
                singleton SMALLINT PRIMARY KEY CHECK (singleton = 1),
                version INTEGER NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE jobs (
                id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
                workspace_id TEXT NOT NULL DEFAULT
                    current_setting('hiresense.workspace_id', true),
                title TEXT NOT NULL,
                description TEXT NOT NULL,
                must_have_skills TEXT NOT NULL,
                nice_to_have_skills TEXT NOT NULL,
                min_experience_years INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                location TEXT NOT NULL DEFAULT '',
                employment_type TEXT NOT NULL DEFAULT '',
                archived_at TEXT,
                UNIQUE (workspace_id, id)
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE candidates (
                id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
                workspace_id TEXT NOT NULL DEFAULT
                    current_setting('hiresense.workspace_id', true),
                name TEXT NOT NULL,
                email TEXT NOT NULL DEFAULT '',
                phone TEXT NOT NULL DEFAULT '',
                review_status TEXT NOT NULL DEFAULT 'Needs Review'
                    CHECK (review_status IN
                        ('Needs Review', 'Shortlisted', 'Rejected', 'On Hold')),
                notes TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE (workspace_id, id)
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE resume_files (
                id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
                workspace_id TEXT NOT NULL DEFAULT
                    current_setting('hiresense.workspace_id', true),
                candidate_id BIGINT NOT NULL,
                original_filename TEXT NOT NULL,
                stored_path TEXT NOT NULL,
                sha256 TEXT NOT NULL,
                size_bytes BIGINT NOT NULL,
                page_count INTEGER,
                created_at TEXT NOT NULL,
                UNIQUE (workspace_id, id),
                UNIQUE (workspace_id, candidate_id, sha256),
                FOREIGN KEY (workspace_id, candidate_id)
                    REFERENCES candidates(workspace_id, id) ON DELETE CASCADE
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE screening_results (
                id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
                workspace_id TEXT NOT NULL DEFAULT
                    current_setting('hiresense.workspace_id', true),
                job_id BIGINT NOT NULL,
                candidate_id BIGINT NOT NULL,
                resume_file_id BIGINT NOT NULL,
                experience_years DOUBLE PRECISION NOT NULL,
                keyword_score DOUBLE PRECISION NOT NULL,
                llm_score INTEGER NOT NULL,
                final_score DOUBLE PRECISION NOT NULL,
                matched_must_have TEXT NOT NULL,
                matched_nice_to_have TEXT NOT NULL,
                reason TEXT NOT NULL,
                created_at TEXT NOT NULL,
                employment_history TEXT NOT NULL DEFAULT '[]',
                employment_history_extracted BOOLEAN NOT NULL DEFAULT FALSE,
                UNIQUE (workspace_id, id),
                UNIQUE (workspace_id, job_id, resume_file_id),
                FOREIGN KEY (workspace_id, job_id)
                    REFERENCES jobs(workspace_id, id) ON DELETE CASCADE,
                FOREIGN KEY (workspace_id, candidate_id)
                    REFERENCES candidates(workspace_id, id) ON DELETE CASCADE,
                FOREIGN KEY (workspace_id, resume_file_id)
                    REFERENCES resume_files(workspace_id, id) ON DELETE CASCADE
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE duplicate_decisions (
                id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
                workspace_id TEXT NOT NULL DEFAULT
                    current_setting('hiresense.workspace_id', true),
                candidate_id BIGINT NOT NULL,
                matched_candidate_id BIGINT NOT NULL,
                decision TEXT NOT NULL
                    CHECK (decision IN ('linked', 'ignored')),
                created_at TEXT NOT NULL,
                UNIQUE (workspace_id, candidate_id, matched_candidate_id),
                FOREIGN KEY (workspace_id, candidate_id)
                    REFERENCES candidates(workspace_id, id) ON DELETE CASCADE,
                FOREIGN KEY (workspace_id, matched_candidate_id)
                    REFERENCES candidates(workspace_id, id) ON DELETE CASCADE
            )
            """
        )
        for name, table, columns in (
            ("idx_jobs_workspace", "jobs", "workspace_id, id"),
            ("idx_candidates_email", "candidates", "workspace_id, email"),
            ("idx_candidates_phone", "candidates", "workspace_id, phone"),
            ("idx_resume_files_sha", "resume_files", "workspace_id, sha256"),
            (
                "idx_screenings_job",
                "screening_results",
                "workspace_id, job_id",
            ),
            (
                "idx_screenings_candidate",
                "screening_results",
                "workspace_id, candidate_id",
            ),
            ("idx_duplicates_workspace", "duplicate_decisions", "workspace_id, id"),
        ):
            connection.execute(
                f"CREATE INDEX {name} ON {table} ({columns})"
            )

    def initialize(self) -> None:
        """Validate the pre-bootstrapped schema without changing it."""
        try:
            self._validate_schema()
        except StorageConfigurationError:
            raise
        except Exception:  # noqa: BLE001 - prevent driver details leaking DSNs
            raise StorageConfigurationError(
                "PostgreSQL schema validation failed. Verify the restricted "
                "runtime role and supported schema configuration."
            ) from None

    def _validate_schema(self) -> None:
        with self.connection() as connection:
            role = connection.execute(
                """
                SELECT roles.oid, rolsuper, rolbypassrls, rolcreatedb,
                       rolcreaterole, rolinherit,
                       EXISTS (
                           SELECT 1 FROM pg_auth_members
                           WHERE member = roles.oid
                       ) AS has_role_memberships
                FROM pg_roles AS roles WHERE rolname = current_user
                """
            ).fetchone()
            if role is None or any(
                role[name]
                for name in (
                    "rolsuper",
                    "rolbypassrls",
                    "rolcreatedb",
                    "rolcreaterole",
                    "rolinherit",
                    "has_role_memberships",
                )
            ):
                raise StorageConfigurationError(
                    "The runtime PostgreSQL role must be non-superuser, "
                    "NOBYPASSRLS, NOCREATEDB, and NOCREATEROLE."
                )

            schema_info = connection.execute(
                """
                SELECT n.nspowner = r.oid AS schema_owner,
                       has_schema_privilege(r.oid, n.oid, 'CREATE')
                           AS schema_create,
                       EXISTS (
                           SELECT 1
                           FROM pg_namespace other_ns
                           WHERE other_ns.nspname <> 'information_schema'
                             AND left(other_ns.nspname, 3) <> 'pg_'
                             AND has_schema_privilege(
                                 r.oid, other_ns.oid, 'CREATE'
                             )
                       ) AS any_schema_create,
                       has_database_privilege(
                           r.oid, current_database(), 'CREATE'
                       ) AS database_create,
                       has_database_privilege(
                           r.oid, current_database(), 'TEMPORARY'
                       ) AS database_temp,
                       pg_has_role(r.oid, n.nspowner, 'MEMBER')
                           AS inherits_schema_owner
                FROM pg_namespace n
                JOIN pg_roles r ON r.rolname = current_user
                WHERE n.nspname = ?
                """,
                (self.settings.database_schema,),
            ).fetchone()
            if schema_info is None:
                raise StorageConfigurationError(
                    "The configured PostgreSQL schema has not been "
                    "bootstrapped; runtime startup never creates it."
                )
            if any(
                schema_info[name]
                for name in (
                    "schema_owner",
                    "schema_create",
                    "any_schema_create",
                    "database_create",
                    "database_temp",
                    "inherits_schema_owner",
                )
            ):
                raise StorageConfigurationError(
                    "The runtime PostgreSQL role must not own the schema, "
                    "inherit its owner's role, or have schema/database CREATE."
                )

            table_ownership = connection.execute(
                """
                SELECT EXISTS (
                    SELECT 1
                    FROM pg_class cls
                    JOIN pg_namespace ns ON ns.oid = cls.relnamespace
                    WHERE ns.nspname = ?
                      AND cls.relname = ANY(?)
                      AND cls.relowner = ?
                ) AS owns_tables
                """,
                (
                    self.settings.database_schema,
                    [*self._TABLES, "hiresense_schema_meta"],
                    role["oid"],
                ),
            ).fetchone()
            if table_ownership is None or table_ownership["owns_tables"]:
                raise StorageConfigurationError(
                    "The runtime PostgreSQL role must not own application "
                    "tables."
                )

            application_grants = connection.execute(
                """
                SELECT bool_and(has_table_privilege(
                           current_user,
                           quote_ident(?) || '.' || quote_ident(table_name),
                           'SELECT'
                       )) AS can_select,
                       bool_and(has_table_privilege(
                           current_user,
                           quote_ident(?) || '.' || quote_ident(table_name),
                           'INSERT'
                       )) AS can_insert,
                       bool_and(has_table_privilege(
                           current_user,
                           quote_ident(?) || '.' || quote_ident(table_name),
                           'UPDATE'
                       )) AS can_update,
                       bool_and(has_table_privilege(
                           current_user,
                           quote_ident(?) || '.' || quote_ident(table_name),
                           'DELETE'
                       )) AS can_delete,
                       bool_or(has_table_privilege(
                           current_user,
                           quote_ident(?) || '.' || quote_ident(table_name),
                           'TRUNCATE'
                       )) AS can_truncate,
                       bool_or(has_table_privilege(
                           current_user,
                           quote_ident(?) || '.' || quote_ident(table_name),
                           'REFERENCES'
                       )) AS can_references,
                       bool_or(has_table_privilege(
                           current_user,
                           quote_ident(?) || '.' || quote_ident(table_name),
                           'TRIGGER'
                       )) AS can_trigger
                FROM unnest(?::text[]) AS app_tables(table_name)
                """,
                (
                    self.settings.database_schema,
                    self.settings.database_schema,
                    self.settings.database_schema,
                    self.settings.database_schema,
                    self.settings.database_schema,
                    self.settings.database_schema,
                    self.settings.database_schema,
                    list(self._TABLES),
                ),
            ).fetchone()
            metadata_grants = connection.execute(
                """
                SELECT has_table_privilege(
                           current_user,
                           quote_ident(?) || '.' ||
                               quote_ident('hiresense_schema_meta'),
                           'SELECT'
                       ) AS can_select,
                       has_table_privilege(
                           current_user,
                           quote_ident(?) || '.' ||
                               quote_ident('hiresense_schema_meta'),
                           'INSERT'
                       ) AS can_insert,
                       has_table_privilege(
                           current_user,
                           quote_ident(?) || '.' ||
                               quote_ident('hiresense_schema_meta'),
                           'UPDATE'
                       ) AS can_update,
                       has_table_privilege(
                           current_user,
                           quote_ident(?) || '.' ||
                               quote_ident('hiresense_schema_meta'),
                           'DELETE'
                       ) AS can_delete,
                       has_table_privilege(
                           current_user,
                           quote_ident(?) || '.' ||
                               quote_ident('hiresense_schema_meta'),
                           'TRUNCATE'
                       ) AS can_truncate
                """,
                (
                    self.settings.database_schema,
                    self.settings.database_schema,
                    self.settings.database_schema,
                    self.settings.database_schema,
                    self.settings.database_schema,
                ),
            ).fetchone()
            sequence_grants = connection.execute(
                """
                SELECT COALESCE(bool_and(has_sequence_privilege(
                           current_user, cls.oid, 'USAGE'
                       )), true) AS can_use_sequences,
                       COALESCE(bool_and(has_sequence_privilege(
                           current_user, cls.oid, 'SELECT'
                       )), true) AS can_select_sequences,
                       COALESCE(bool_or(has_sequence_privilege(
                           current_user, cls.oid, 'UPDATE'
                       )), false) AS can_update_sequences
                FROM pg_class cls
                JOIN pg_namespace ns ON ns.oid = cls.relnamespace
                WHERE ns.nspname = ? AND cls.relkind = 'S'
                """,
                (self.settings.database_schema,),
            ).fetchone()
            if (
                application_grants is None
                or not all(
                    application_grants[name]
                    for name in (
                        "can_select",
                        "can_insert",
                        "can_update",
                        "can_delete",
                    )
                )
                or any(
                    application_grants[name]
                    for name in (
                        "can_truncate",
                        "can_references",
                        "can_trigger",
                    )
                )
                or metadata_grants is None
                or not metadata_grants["can_select"]
                or any(
                    metadata_grants[name]
                    for name in (
                        "can_insert",
                        "can_update",
                        "can_delete",
                        "can_truncate",
                    )
                )
                or sequence_grants is None
                or not sequence_grants["can_use_sequences"]
                or not sequence_grants["can_select_sequences"]
                or sequence_grants["can_update_sequences"]
            ):
                raise StorageConfigurationError(
                    "The runtime PostgreSQL role has missing or excessive "
                    "application privileges."
                )

            existing = {
                str(row["table_name"])
                for row in connection.execute(
                    """
                    SELECT table_name
                    FROM information_schema.tables
                    WHERE table_schema = ?
                    """,
                    (self.settings.database_schema,),
                ).fetchall()
            }
            if not existing:
                raise StorageConfigurationError(
                    "The PostgreSQL schema is empty; run the explicit "
                    "hiresense-db-bootstrap command before application startup."
                )
            if existing:
                if "hiresense_schema_meta" not in existing:
                    raise StorageConfigurationError(
                        "The configured PostgreSQL schema is not an owned "
                        "HireSense schema. Choose a new empty schema; no "
                        "existing tables were changed."
                    )
                version = connection.execute(
                    "SELECT version FROM hiresense_schema_meta "
                    "WHERE singleton = 1"
                ).fetchone()
                expected = set(self._TABLES) | {"hiresense_schema_meta"}
                if (
                    version is None
                    or version["version"] != POSTGRES_SCHEMA_VERSION
                    or existing != expected
                ):
                    raise StorageConfigurationError(
                        "The PostgreSQL schema is incomplete or has an "
                        "unsupported version; no data migration was attempted."
                    )
                rls = {
                    str(row["relname"]): (
                        bool(row["relrowsecurity"]),
                        bool(row["relforcerowsecurity"]),
                    )
                    for row in connection.execute(
                        """
                        SELECT cls.relname, cls.relrowsecurity,
                               cls.relforcerowsecurity
                        FROM pg_class cls
                        JOIN pg_namespace ns ON ns.oid = cls.relnamespace
                        WHERE ns.nspname = ?
                          AND cls.relname = ANY(?)
                        """,
                        (self.settings.database_schema, list(self._TABLES)),
                    ).fetchall()
                }
                policy_rows = connection.execute(
                    """
                    SELECT tablename, policyname, permissive, cmd,
                           qual, with_check
                    FROM pg_policies
                    WHERE schemaname = ? AND tablename = ANY(?)
                    """,
                    (self.settings.database_schema, list(self._TABLES)),
                ).fetchall()
                if (
                    set(rls) != set(self._TABLES)
                    or not all(enabled and forced for enabled, forced in rls.values())
                    or not self._has_strict_workspace_policies(policy_rows)
                ):
                    raise StorageConfigurationError(
                        "PostgreSQL tenant row-level security is missing or "
                        "disabled; no application data was accessed."
                    )
