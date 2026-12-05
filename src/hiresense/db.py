"""Small SQLite layer with forward-only schema migrations.

The app is single-user and local: one database file, short-lived connections,
parameterised queries and no ORM. Schema changes are applied in order using
``PRAGMA user_version``, which is enough for a small desktop app.
"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

SCHEMA_VERSION = 3

_MIGRATION_V1 = """
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    must_have_skills TEXT NOT NULL,
    nice_to_have_skills TEXT NOT NULL,
    min_experience_years INTEGER NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS candidates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    email TEXT NOT NULL DEFAULT '',
    phone TEXT NOT NULL DEFAULT '',
    review_status TEXT NOT NULL DEFAULT 'Needs Review'
        CHECK (review_status IN
               ('Needs Review', 'Shortlisted', 'Rejected', 'On Hold')),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS resume_files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    candidate_id INTEGER NOT NULL
        REFERENCES candidates(id) ON DELETE CASCADE,
    original_filename TEXT NOT NULL,
    stored_path TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    page_count INTEGER,
    created_at TEXT NOT NULL,
    UNIQUE (candidate_id, sha256)
);

CREATE TABLE IF NOT EXISTS screening_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    candidate_id INTEGER NOT NULL
        REFERENCES candidates(id) ON DELETE CASCADE,
    resume_file_id INTEGER NOT NULL
        REFERENCES resume_files(id) ON DELETE CASCADE,
    experience_years REAL NOT NULL,
    keyword_score REAL NOT NULL,
    llm_score INTEGER NOT NULL,
    final_score REAL NOT NULL,
    matched_must_have TEXT NOT NULL,
    matched_nice_to_have TEXT NOT NULL,
    reason TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (job_id, resume_file_id)
);

CREATE TABLE IF NOT EXISTS duplicate_decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    candidate_id INTEGER NOT NULL
        REFERENCES candidates(id) ON DELETE CASCADE,
    matched_candidate_id INTEGER NOT NULL
        REFERENCES candidates(id) ON DELETE CASCADE,
    decision TEXT NOT NULL CHECK (decision IN ('linked', 'ignored')),
    created_at TEXT NOT NULL,
    UNIQUE (candidate_id, matched_candidate_id)
);

CREATE INDEX IF NOT EXISTS idx_candidates_email ON candidates(email);
CREATE INDEX IF NOT EXISTS idx_candidates_phone ON candidates(phone);
CREATE INDEX IF NOT EXISTS idx_resume_files_sha ON resume_files(sha256);
CREATE INDEX IF NOT EXISTS idx_screenings_job ON screening_results(job_id);
CREATE INDEX IF NOT EXISTS idx_screenings_candidate
    ON screening_results(candidate_id);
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

MIGRATIONS: tuple[str, ...] = (_MIGRATION_V1, _MIGRATION_V2, _MIGRATION_V3)


def utc_now() -> str:
    """Return a stable UTC ISO-8601 timestamp for stored rows."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Database:
    """Owns the SQLite file, connections and migrations."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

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
            connection.execute("PRAGMA journal_mode = WAL")
            current = int(
                connection.execute("PRAGMA user_version").fetchone()[0]
            )
            if current > len(MIGRATIONS):
                raise RuntimeError(
                    "This database was created by a newer HireSense version. "
                    "Update the app instead of downgrading."
                )
            for version, script in enumerate(
                MIGRATIONS[current:], start=current + 1
            ):
                connection.executescript(script)
                connection.execute(f"PRAGMA user_version = {version}")
            connection.commit()

    def schema_version(self) -> int:
        """Return the stored schema version."""
        with self.connection() as connection:
            return int(
                connection.execute("PRAGMA user_version").fetchone()[0]
            )
