"""Repository layer over SQLite.

Every query is parameterised. Repositories are intentionally small and do not
delete stored PDF files; :class:`hiresense.store.HireSenseStore` coordinates
file cleanup so shared blobs are not removed while still referenced.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from pydantic import ValidationError

from hiresense.db import Database, utc_now
from hiresense.normalization import normalize_email, normalize_phone
from hiresense.schemas.candidate import EmploymentEntry, ScreeningResult
from hiresense.schemas.job import JDKeywords
from hiresense.schemas.records import (
    CandidateRecord,
    DuplicateDecision,
    DuplicateDecisionRecord,
    JobRecord,
    ResumeFileRecord,
    ReviewStatus,
    ScreeningRecord,
)


def _json_list(raw: str | None) -> list[str]:
    try:
        value = json.loads(raw or "[]")
    except (TypeError, json.JSONDecodeError):
        return []
    if not isinstance(value, list):
        return []
    return [str(item) for item in value]


def _join_matches(value: str) -> list[str]:
    return [part.strip() for part in value.split(",") if part.strip()]


def _employment_history(raw: str | None) -> list[EmploymentEntry]:
    """Parse stored employment history, ignoring malformed rows."""
    try:
        value = json.loads(raw or "[]")
    except (TypeError, json.JSONDecodeError):
        return []
    if not isinstance(value, list):
        return []
    entries: list[EmploymentEntry] = []
    for item in value:
        try:
            entries.append(EmploymentEntry.model_validate(item))
        except ValidationError:
            continue
    return entries


def _job(row: sqlite3.Row) -> JobRecord:
    return JobRecord(
        id=row["id"],
        title=row["title"],
        description=row["description"],
        must_have_skills=_json_list(row["must_have_skills"]),
        nice_to_have_skills=_json_list(row["nice_to_have_skills"]),
        min_experience_years=row["min_experience_years"],
        created_at=row["created_at"],
        location=row["location"],
        employment_type=row["employment_type"],
        archived_at=row["archived_at"],
    )


def _candidate(row: sqlite3.Row) -> CandidateRecord:
    return CandidateRecord(
        id=row["id"],
        name=row["name"],
        email=row["email"],
        phone=row["phone"],
        review_status=ReviewStatus(row["review_status"]),
        notes=row["notes"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _resume_file(row: sqlite3.Row) -> ResumeFileRecord:
    return ResumeFileRecord(
        id=row["id"],
        candidate_id=row["candidate_id"],
        original_filename=row["original_filename"],
        stored_path=row["stored_path"],
        sha256=row["sha256"],
        size_bytes=row["size_bytes"],
        page_count=row["page_count"],
        created_at=row["created_at"],
    )


def _screening(row: sqlite3.Row) -> ScreeningRecord:
    return ScreeningRecord(
        id=row["id"],
        job_id=row["job_id"],
        candidate_id=row["candidate_id"],
        resume_file_id=row["resume_file_id"],
        experience_years=row["experience_years"],
        keyword_score=row["keyword_score"],
        llm_score=row["llm_score"],
        final_score=row["final_score"],
        matched_must_have=_json_list(row["matched_must_have"]),
        matched_nice_to_have=_json_list(row["matched_nice_to_have"]),
        reason=row["reason"],
        employment_history=_employment_history(row["employment_history"]),
        employment_history_extracted=bool(
            row["employment_history_extracted"]
        ),
        created_at=row["created_at"],
    )


def _decision(row: sqlite3.Row) -> DuplicateDecisionRecord:
    return DuplicateDecisionRecord(
        id=row["id"],
        candidate_id=row["candidate_id"],
        matched_candidate_id=row["matched_candidate_id"],
        decision=DuplicateDecision(row["decision"]),
        created_at=row["created_at"],
    )


class JobRepository:
    """Create, read, list and delete jobs with their extracted requirements."""

    def __init__(self, db: Database) -> None:
        self._db = db
        self._workspace_id = db.workspace_id

    def create(
        self,
        jd: JDKeywords,
        description: str,
        *,
        location: str = "",
        employment_type: str = "",
    ) -> JobRecord:
        now = utc_now()
        with self._db.connection() as connection:
            cursor = connection.execute(
                """
                INSERT INTO jobs (
                    workspace_id, title, description, must_have_skills,
                    nice_to_have_skills, min_experience_years, created_at,
                    location, employment_type, archived_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)
                RETURNING id
                """,
                (
                    self._workspace_id,
                    jd.job_title,
                    description,
                    json.dumps(jd.must_have_skills, ensure_ascii=False),
                    json.dumps(jd.nice_to_have_skills, ensure_ascii=False),
                    jd.min_experience_years,
                    now,
                    location,
                    employment_type,
                ),
            )
            job_id = int(cursor.fetchone()["id"])
        record = self.get(job_id)
        if record is None:  # pragma: no cover - defensive
            raise RuntimeError("Job could not be read after insert")
        return record

    def get(self, job_id: int) -> JobRecord | None:
        with self._db.connection() as connection:
            row = connection.execute(
                "SELECT * FROM jobs WHERE id = ? AND workspace_id = ?",
                (job_id, self._workspace_id),
            ).fetchone()
        return _job(row) if row is not None else None

    def list(self, *, include_archived: bool = False) -> list[JobRecord]:
        query = "SELECT * FROM jobs WHERE workspace_id = ?"
        parameters: tuple[object, ...] = (self._workspace_id,)
        if not include_archived:
            query += " AND archived_at IS NULL"
        query += " ORDER BY id DESC"
        with self._db.connection() as connection:
            rows = connection.execute(query, parameters).fetchall()
        return [_job(row) for row in rows]

    def update(
        self,
        job_id: int,
        *,
        title: str,
        description: str,
        must_have_skills: list[str],
        nice_to_have_skills: list[str],
        min_experience_years: int,
        location: str,
        employment_type: str,
    ) -> JobRecord | None:
        with self._db.connection() as connection:
            connection.execute(
                """
                UPDATE jobs SET
                    title = ?, description = ?, must_have_skills = ?,
                    nice_to_have_skills = ?, min_experience_years = ?,
                    location = ?, employment_type = ?
                WHERE id = ? AND workspace_id = ?
                """,
                (
                    title,
                    description,
                    json.dumps(must_have_skills, ensure_ascii=False),
                    json.dumps(nice_to_have_skills, ensure_ascii=False),
                    min_experience_years,
                    location,
                    employment_type,
                    job_id,
                    self._workspace_id,
                ),
            )
        return self.get(job_id)

    def archive(self, job_id: int) -> JobRecord | None:
        with self._db.connection() as connection:
            connection.execute(
                "UPDATE jobs SET archived_at = ? WHERE id = ? "
                "AND workspace_id = ?",
                (utc_now(), job_id, self._workspace_id),
            )
        return self.get(job_id)

    def restore(self, job_id: int) -> JobRecord | None:
        with self._db.connection() as connection:
            connection.execute(
                "UPDATE jobs SET archived_at = NULL WHERE id = ? "
                "AND workspace_id = ?",
                (job_id, self._workspace_id),
            )
        return self.get(job_id)

    def active_count(self) -> int:
        with self._db.connection() as connection:
            return int(
                connection.execute(
                    "SELECT COUNT(*) AS record_count FROM jobs "
                    "WHERE workspace_id = ? AND archived_at IS NULL",
                    (self._workspace_id,),
                ).fetchone()["record_count"]
            )

    def delete(self, job_id: int) -> bool:
        with self._db.connection() as connection:
            cursor = connection.execute(
                "DELETE FROM jobs WHERE id = ? AND workspace_id = ?",
                (job_id, self._workspace_id),
            )
        return cursor.rowcount > 0

    def count(self) -> int:
        with self._db.connection() as connection:
            return int(
                connection.execute(
                    "SELECT COUNT(*) AS record_count FROM jobs WHERE workspace_id = ?",
                    (self._workspace_id,),
                ).fetchone()["record_count"]
            )


class CandidateRepository:
    """Persist candidate records, review status and notes."""

    def __init__(self, db: Database) -> None:
        self._db = db
        self._workspace_id = db.workspace_id

    def create(self, name: str, email: str = "", phone: str = "") -> CandidateRecord:
        now = utc_now()
        with self._db.connection() as connection:
            cursor = connection.execute(
                """
                INSERT INTO candidates (
                    workspace_id, name, email, phone, review_status, notes,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, '', ?, ?)
                RETURNING id
                """,
                (
                    self._workspace_id,
                    name.strip(),
                    normalize_email(email),
                    normalize_phone(phone),
                    ReviewStatus.NEEDS_REVIEW.value,
                    now,
                    now,
                ),
            )
            candidate_id = int(cursor.fetchone()["id"])
        record = self.get(candidate_id)
        if record is None:  # pragma: no cover - defensive
            raise RuntimeError("Candidate could not be read after insert")
        return record

    def get(self, candidate_id: int) -> CandidateRecord | None:
        with self._db.connection() as connection:
            row = connection.execute(
                "SELECT * FROM candidates WHERE id = ? AND workspace_id = ?",
                (candidate_id, self._workspace_id),
            ).fetchone()
        return _candidate(row) if row is not None else None

    def list(self) -> list[CandidateRecord]:
        with self._db.connection() as connection:
            rows = connection.execute(
                "SELECT * FROM candidates WHERE workspace_id = ? "
                "ORDER BY id DESC",
                (self._workspace_id,),
            ).fetchall()
        return [_candidate(row) for row in rows]

    def find_by_email(self, email: str) -> list[CandidateRecord]:
        normalized = normalize_email(email)
        if not normalized:
            return []
        with self._db.connection() as connection:
            rows = connection.execute(
                "SELECT * FROM candidates WHERE email = ? "
                "AND workspace_id = ? ORDER BY id",
                (normalized, self._workspace_id),
            ).fetchall()
        return [_candidate(row) for row in rows]

    def find_by_phone(self, phone: str) -> list[CandidateRecord]:
        normalized = normalize_phone(phone)
        if not normalized:
            return []
        with self._db.connection() as connection:
            rows = connection.execute(
                "SELECT * FROM candidates WHERE phone = ? "
                "AND workspace_id = ? ORDER BY id",
                (normalized, self._workspace_id),
            ).fetchall()
        return [_candidate(row) for row in rows]

    def update_review(
        self,
        candidate_id: int,
        status: ReviewStatus,
        notes: str | None = None,
    ) -> CandidateRecord | None:
        assignments = ["review_status = ?", "updated_at = ?"]
        values: list[object] = [status.value, utc_now()]
        if notes is not None:
            assignments.append("notes = ?")
            values.append(notes)
        values.append(candidate_id)
        with self._db.connection() as connection:
            connection.execute(
                f"UPDATE candidates SET {', '.join(assignments)} "
                "WHERE id = ? AND workspace_id = ?",
                values + [self._workspace_id],
            )
        return self.get(candidate_id)

    def update_notes(
        self, candidate_id: int, notes: str
    ) -> CandidateRecord | None:
        with self._db.connection() as connection:
            connection.execute(
                "UPDATE candidates SET notes = ?, updated_at = ? "
                "WHERE id = ? AND workspace_id = ?",
                (notes, utc_now(), candidate_id, self._workspace_id),
            )
        return self.get(candidate_id)

    def delete(self, candidate_id: int) -> bool:
        with self._db.connection() as connection:
            cursor = connection.execute(
                "DELETE FROM candidates WHERE id = ? AND workspace_id = ?",
                (candidate_id, self._workspace_id),
            )
        return cursor.rowcount > 0

    def count(self) -> int:
        with self._db.connection() as connection:
            return int(
                connection.execute(
                    "SELECT COUNT(*) AS record_count FROM candidates WHERE workspace_id = ?",
                    (self._workspace_id,),
                ).fetchone()["record_count"]
            )


class ResumeFileRepository:
    """Metadata for uploaded PDFs and their content fingerprints."""

    def __init__(self, db: Database) -> None:
        self._db = db
        self._workspace_id = db.workspace_id

    def create_or_get(
        self,
        candidate_id: int,
        *,
        original_filename: str,
        stored_path: str,
        sha256: str,
        size_bytes: int,
        page_count: int | None = None,
    ) -> ResumeFileRecord:
        existing = self.find_candidate_file(candidate_id, sha256)
        if existing is not None:
            return existing

        with self._db.connection() as connection:
            cursor = connection.execute(
                """
                INSERT INTO resume_files (
                    workspace_id, candidate_id, original_filename,
                    stored_path, sha256,
                    size_bytes, page_count, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                RETURNING id
                """,
                (
                    self._workspace_id,
                    candidate_id,
                    original_filename,
                    stored_path,
                    sha256,
                    size_bytes,
                    page_count,
                    utc_now(),
                ),
            )
            file_id = int(cursor.fetchone()["id"])
        record = self.get(file_id)
        if record is None:  # pragma: no cover - defensive
            raise RuntimeError("Resume file could not be read after insert")
        return record

    def get(self, file_id: int) -> ResumeFileRecord | None:
        with self._db.connection() as connection:
            row = connection.execute(
                "SELECT * FROM resume_files WHERE id = ? AND workspace_id = ?",
                (file_id, self._workspace_id),
            ).fetchone()
        return _resume_file(row) if row is not None else None

    def find_candidate_file(
        self, candidate_id: int, sha256: str
    ) -> ResumeFileRecord | None:
        with self._db.connection() as connection:
            row = connection.execute(
                """
                SELECT * FROM resume_files
                WHERE candidate_id = ? AND sha256 = ? AND workspace_id = ?
                """,
                (candidate_id, sha256, self._workspace_id),
            ).fetchone()
        return _resume_file(row) if row is not None else None

    def find_by_sha(self, sha256: str) -> list[ResumeFileRecord]:
        with self._db.connection() as connection:
            rows = connection.execute(
                "SELECT * FROM resume_files WHERE sha256 = ? "
                "AND workspace_id = ? ORDER BY id",
                (sha256, self._workspace_id),
            ).fetchall()
        return [_resume_file(row) for row in rows]

    def list_for_candidate(self, candidate_id: int) -> list[ResumeFileRecord]:
        with self._db.connection() as connection:
            rows = connection.execute(
                """
                SELECT * FROM resume_files
                WHERE candidate_id = ? AND workspace_id = ? ORDER BY id
                """,
                (candidate_id, self._workspace_id),
            ).fetchall()
        return [_resume_file(row) for row in rows]

    def stored_paths_for_candidate(self, candidate_id: int) -> list[str]:
        with self._db.connection() as connection:
            rows = connection.execute(
                """
                SELECT DISTINCT stored_path FROM resume_files
                WHERE candidate_id = ? AND workspace_id = ?
                """,
                (candidate_id, self._workspace_id),
            ).fetchall()
        return [str(row["stored_path"]) for row in rows]

    def count_by_stored_path(self, stored_path: str) -> int:
        with self._db.connection() as connection:
            return int(
                connection.execute(
                    "SELECT COUNT(*) AS record_count FROM resume_files WHERE stored_path = ? "
                    "AND workspace_id = ?",
                    (stored_path, self._workspace_id),
                ).fetchone()["record_count"]
            )

    def all_stored_paths(self) -> list[str]:
        with self._db.connection() as connection:
            rows = connection.execute(
                "SELECT DISTINCT stored_path FROM resume_files "
                "WHERE workspace_id = ?",
                (self._workspace_id,),
            ).fetchall()
        return [str(row["stored_path"]) for row in rows]

    def delete(self, file_id: int) -> bool:
        with self._db.connection() as connection:
            cursor = connection.execute(
                "DELETE FROM resume_files WHERE id = ? AND workspace_id = ?",
                (file_id, self._workspace_id),
            )
        return cursor.rowcount > 0


class ScreeningRepository:
    """Persist score components and reviewable screening results."""

    def __init__(self, db: Database) -> None:
        self._db = db
        self._workspace_id = db.workspace_id

    def save(
        self,
        *,
        job_id: int,
        candidate_id: int,
        resume_file_id: int,
        result: ScreeningResult,
    ) -> ScreeningRecord:
        with self._db.connection() as connection:
            connection.execute(
                """
                INSERT INTO screening_results (
                    workspace_id, job_id, candidate_id, resume_file_id,
                    experience_years,
                    keyword_score, llm_score, final_score, matched_must_have,
                    matched_nice_to_have, reason, employment_history,
                    employment_history_extracted, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(workspace_id, job_id, resume_file_id) DO UPDATE SET
                    candidate_id = excluded.candidate_id,
                    experience_years = excluded.experience_years,
                    keyword_score = excluded.keyword_score,
                    llm_score = excluded.llm_score,
                    final_score = excluded.final_score,
                    matched_must_have = excluded.matched_must_have,
                    matched_nice_to_have = excluded.matched_nice_to_have,
                    reason = excluded.reason,
                    employment_history = excluded.employment_history,
                    employment_history_extracted =
                        excluded.employment_history_extracted,
                    created_at = excluded.created_at
                """,
                (
                    self._workspace_id,
                    job_id,
                    candidate_id,
                    resume_file_id,
                    result.experience_years,
                    result.keyword_score,
                    result.llm_score,
                    result.final_score,
                    json.dumps(
                        _join_matches(result.matched_must_have),
                        ensure_ascii=False,
                    ),
                    json.dumps(
                        _join_matches(result.matched_nice_to_have),
                        ensure_ascii=False,
                    ),
                    result.reason,
                    json.dumps(
                        [
                            entry.model_dump()
                            for entry in result.employment_history
                        ],
                        ensure_ascii=False,
                    ),
                    True,
                    utc_now(),
                ),
            )
            row = connection.execute(
                """
                SELECT * FROM screening_results
                WHERE job_id = ? AND resume_file_id = ?
                  AND workspace_id = ?
                """,
                (job_id, resume_file_id, self._workspace_id),
            ).fetchone()
        if row is None:  # pragma: no cover - defensive
            raise RuntimeError("Screening result could not be read after save")
        return _screening(row)

    def get(self, screening_id: int) -> ScreeningRecord | None:
        with self._db.connection() as connection:
            row = connection.execute(
                "SELECT * FROM screening_results "
                "WHERE id = ? AND workspace_id = ?",
                (screening_id, self._workspace_id),
            ).fetchone()
        return _screening(row) if row is not None else None

    def list_for_job(self, job_id: int) -> list[ScreeningRecord]:
        with self._db.connection() as connection:
            rows = connection.execute(
                """
                SELECT * FROM screening_results
                WHERE job_id = ? AND workspace_id = ?
                ORDER BY final_score DESC, id
                """,
                (job_id, self._workspace_id),
            ).fetchall()
        return [_screening(row) for row in rows]

    def list_for_candidate(self, candidate_id: int) -> list[ScreeningRecord]:
        with self._db.connection() as connection:
            rows = connection.execute(
                """
                SELECT * FROM screening_results
                WHERE candidate_id = ? AND workspace_id = ? ORDER BY id DESC
                """,
                (candidate_id, self._workspace_id),
            ).fetchall()
        return [_screening(row) for row in rows]

    def count(self) -> int:
        with self._db.connection() as connection:
            return int(
                connection.execute(
                    "SELECT COUNT(*) AS record_count FROM screening_results"
                    " WHERE workspace_id = ?",
                    (self._workspace_id,),
                ).fetchone()["record_count"]
            )


class DuplicateDecisionRepository:
    """Store HR decisions to link or ignore a probable duplicate pair."""

    def __init__(self, db: Database) -> None:
        self._db = db
        self._workspace_id = db.workspace_id

    def record(
        self,
        candidate_id: int,
        matched_candidate_id: int,
        decision: DuplicateDecision,
    ) -> DuplicateDecisionRecord:
        if candidate_id == matched_candidate_id:
            raise ValueError("A candidate cannot be a duplicate of itself")
        with self._db.connection() as connection:
            connection.execute(
                """
                INSERT INTO duplicate_decisions (
                    workspace_id, candidate_id, matched_candidate_id,
                    decision, created_at
                ) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(
                    workspace_id, candidate_id, matched_candidate_id
                ) DO UPDATE SET
                    decision = excluded.decision,
                    created_at = excluded.created_at
                """,
                (
                    self._workspace_id,
                    candidate_id,
                    matched_candidate_id,
                    decision.value,
                    utc_now(),
                ),
            )
            row = connection.execute(
                """
                SELECT * FROM duplicate_decisions
                WHERE candidate_id = ? AND matched_candidate_id = ?
                  AND workspace_id = ?
                """,
                (candidate_id, matched_candidate_id, self._workspace_id),
            ).fetchone()
        if row is None:  # pragma: no cover - defensive
            raise RuntimeError("Duplicate decision could not be saved")
        return _decision(row)

    def list_for_candidate(self, candidate_id: int) -> list[DuplicateDecisionRecord]:
        with self._db.connection() as connection:
            rows = connection.execute(
                """
                SELECT * FROM duplicate_decisions
                WHERE (candidate_id = ? OR matched_candidate_id = ?)
                  AND workspace_id = ?
                ORDER BY id
                """,
                (candidate_id, candidate_id, self._workspace_id),
            ).fetchall()
        return [_decision(row) for row in rows]

    def decided_candidate_ids(self, candidate_id: int) -> set[int]:
        """Return ids already decided in either direction for this candidate."""
        with self._db.connection() as connection:
            rows = connection.execute(
                """
                SELECT matched_candidate_id AS other
                FROM duplicate_decisions
                WHERE candidate_id = ? AND workspace_id = ?
                UNION
                SELECT candidate_id AS other
                FROM duplicate_decisions
                WHERE matched_candidate_id = ? AND workspace_id = ?
                """,
                (
                    candidate_id,
                    self._workspace_id,
                    candidate_id,
                    self._workspace_id,
                ),
            ).fetchall()
        return {int(row["other"]) for row in rows}
