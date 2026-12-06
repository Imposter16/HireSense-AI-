"""Workspace-scoped SQLite development and managed PostgreSQL persistence."""

from __future__ import annotations

import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from hiresense.config import (
    ManagedStorageConfig,
    StorageConfigurationError,
)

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
        settings: ManagedStorageConfig,
        workspace_id: str,
    ) -> None:
        if (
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
        try:
            import psycopg
            from psycopg.rows import dict_row

            return psycopg.connect(
                self.settings.database_url,
                sslmode=self.settings.database_sslmode,
                row_factory=dict_row,
            )
        except Exception:  # noqa: BLE001 - never echo a DSN or credential
            raise StorageConfigurationError(
                "Managed PostgreSQL is unavailable. Check the private "
                "connection settings and network access."
            ) from None

    @contextmanager
    def connection(self) -> Iterator[_PostgresConnection]:
        from psycopg import sql

        raw = self._connect()
        try:
            raw.execute(
                sql.SQL("SET search_path TO {}, pg_catalog").format(
                    sql.Identifier(self.settings.database_schema)
                )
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

    def initialize(self) -> None:
        """Create a fresh dedicated schema or validate the known schema."""
        from psycopg import sql

        raw = self._connect()
        try:
            raw.execute(
                sql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(
                    sql.Identifier(self.settings.database_schema)
                )
            )
            raw.commit()
        except Exception:  # noqa: BLE001 - suppress DSN-bearing errors
            raw.rollback()
            raise StorageConfigurationError(
                "The managed PostgreSQL schema could not be prepared."
            ) from None
        finally:
            raw.close()

        with self.connection() as connection:
            role = connection.execute(
                """
                SELECT rolsuper, rolbypassrls
                FROM pg_roles WHERE rolname = current_user
                """
            ).fetchone()
            if (
                role is None
                or role["rolsuper"]
                or role["rolbypassrls"]
            ):
                raise StorageConfigurationError(
                    "Use a dedicated non-superuser PostgreSQL role without "
                    "BYPASSRLS for the application."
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
                return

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
                            ('Needs Review', 'Shortlisted', 'Rejected',
                             'On Hold')),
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
                        REFERENCES candidates(workspace_id, id)
                        ON DELETE CASCADE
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
                        REFERENCES candidates(workspace_id, id)
                        ON DELETE CASCADE,
                    FOREIGN KEY (workspace_id, resume_file_id)
                        REFERENCES resume_files(workspace_id, id)
                        ON DELETE CASCADE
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
                        REFERENCES candidates(workspace_id, id)
                        ON DELETE CASCADE,
                    FOREIGN KEY (workspace_id, matched_candidate_id)
                        REFERENCES candidates(workspace_id, id)
                        ON DELETE CASCADE
                )
                """
            )
            for name, table, columns in (
                ("idx_jobs_workspace", "jobs", "workspace_id, id"),
                (
                    "idx_candidates_email",
                    "candidates",
                    "workspace_id, email",
                ),
                (
                    "idx_candidates_phone",
                    "candidates",
                    "workspace_id, phone",
                ),
                (
                    "idx_resume_files_sha",
                    "resume_files",
                    "workspace_id, sha256",
                ),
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
                (
                    "idx_duplicates_workspace",
                    "duplicate_decisions",
                    "workspace_id, id",
                ),
            ):
                connection.execute(
                    f"CREATE INDEX {name} ON {table} ({columns})"
                )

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
