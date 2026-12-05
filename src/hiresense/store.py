"""Facade for the local-first data store.

Coordinates the SQLite database, content-addressed PDF storage, repositories
and duplicate reports. All data lives under one configurable local directory
(``HIRESENSE_DATA_DIR``, default ``<repo>/data``); nothing is served publicly.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from hiresense import config
from hiresense.db import Database
from hiresense.repositories import (
    CandidateRepository,
    DuplicateDecisionRepository,
    JobRepository,
    ResumeFileRepository,
    ScreeningRepository,
)
from hiresense.schemas.candidate import ScreeningResult
from hiresense.schemas.records import (
    CandidateIntake,
    DuplicateDecision,
    DuplicateDecisionRecord,
    ScreeningRecord,
)
from hiresense.services.duplicate_service import DuplicateService
from hiresense.services.pdf_service import count_pages
from hiresense.services.storage_service import ResumeStorage


class HireSenseStore:
    """Small single-user store for jobs, candidates, files and results."""

    def __init__(self, data_dir: str | Path | None = None) -> None:
        self.data_dir = (
            Path(data_dir).resolve()
            if data_dir is not None
            else config.data_dir().resolve()
        )
        self.database = Database(self.data_dir / "hiresense.db")
        self.database.initialize()
        self.storage = ResumeStorage(self.data_dir)
        self.storage.ensure()

        self.jobs = JobRepository(self.database)
        self.candidates = CandidateRepository(self.database)
        self.files = ResumeFileRepository(self.database)
        self.screenings = ScreeningRepository(self.database)
        self.decisions = DuplicateDecisionRepository(self.database)
        self.duplicates = DuplicateService(
            self.files, self.candidates, self.decisions
        )

    @property
    def database_path(self) -> Path:
        return self.data_dir / "hiresense.db"

    def add_candidate_from_pdf(
        self,
        *,
        name: str,
        email: str,
        phone: str,
        pdf_path: str | Path,
        page_count: int | None = None,
    ) -> CandidateIntake:
        """Store a PDF, create the candidate and report probable duplicates.

        Identical PDF bytes are stored once. A new candidate record is still
        created so HR can explicitly link or ignore the duplicate.
        """
        stored = self.storage.store(pdf_path)
        candidate = self.candidates.create(name=name, email=email, phone=phone)
        file_record = self.files.create_or_get(
            candidate.id,
            original_filename=Path(pdf_path).name,
            stored_path=stored.relative_path,
            sha256=stored.sha256,
            size_bytes=stored.size_bytes,
            page_count=(
                page_count if page_count is not None else count_pages(pdf_path)
            ),
        )
        report = self.duplicates.report(candidate, sha256=stored.sha256)
        return CandidateIntake(
            candidate=candidate,
            file=file_record,
            duplicates=report,
        )

    def record_screening(
        self,
        *,
        job_id: int,
        pdf_path: str | Path,
        original_filename: str,
        result: ScreeningResult,
        page_count: int | None = None,
    ) -> tuple[CandidateIntake, ScreeningRecord]:
        """Persist one successfully screened resume and its score.

        The PDF is stored once by content, the candidate is created from the
        screening result, probable duplicates are reported for HR review and
        the result is saved for the job. This is the single persistence path
        used by the Streamlit screening workspace.
        """
        stored = self.storage.store(pdf_path)
        candidate = self.candidates.create(
            name=result.name, email=result.email, phone=result.phone
        )
        safe_name = Path(original_filename).name or Path(pdf_path).name
        file_record = self.files.create_or_get(
            candidate.id,
            original_filename=safe_name,
            stored_path=stored.relative_path,
            sha256=stored.sha256,
            size_bytes=stored.size_bytes,
            page_count=(
                page_count if page_count is not None else count_pages(pdf_path)
            ),
        )
        report = self.duplicates.report(candidate, sha256=stored.sha256)
        screening = self.screenings.save(
            job_id=job_id,
            candidate_id=candidate.id,
            resume_file_id=file_record.id,
            result=result,
        )
        return (
            CandidateIntake(
                candidate=candidate,
                file=file_record,
                duplicates=report,
            ),
            screening,
        )

    def decide_duplicate(
        self,
        candidate_id: int,
        matched_candidate_id: int,
        decision: DuplicateDecision,
    ) -> DuplicateDecisionRecord:
        """Record HR's explicit link/ignore decision for a duplicate pair."""
        return self.decisions.record(
            candidate_id, matched_candidate_id, decision
        )

    def delete_candidate(self, candidate_id: int, *, confirm: bool = False) -> bool:
        """Delete a candidate and its data, keeping shared PDF blobs.

        Requires ``confirm=True`` because the action is irreversible.
        """
        self._require_confirmation(confirm, "delete this candidate")
        stored_paths = self.files.stored_paths_for_candidate(candidate_id)
        deleted = self.candidates.delete(candidate_id)
        if deleted:
            for stored_path in stored_paths:
                if self.files.count_by_stored_path(stored_path) == 0:
                    self.storage.remove(stored_path)
        return deleted

    def delete_job(self, job_id: int, *, confirm: bool = False) -> bool:
        """Delete a job and its screening results; candidates are kept."""
        self._require_confirmation(confirm, "delete this job")
        return self.jobs.delete(job_id)

    def clear_local_data(self, *, confirm: bool = False) -> int:
        """Delete all rows and stored uploads. Returns files removed.

        Requires ``confirm=True``. The schema is kept so the app can keep
        running with an empty database.
        """
        self._require_confirmation(confirm, "clear all local data")
        with self.database.connection() as connection:
            for table in (
                "duplicate_decisions",
                "screening_results",
                "resume_files",
                "candidates",
                "jobs",
            ):
                connection.execute(f"DELETE FROM {table}")
            try:
                connection.execute("DELETE FROM sqlite_sequence")
            except sqlite3.OperationalError:
                pass
        return self.storage.clear()

    @staticmethod
    def _require_confirmation(confirm: bool, action: str) -> None:
        if not confirm:
            raise ValueError(
                f"Refusing to {action} without confirmation. Pass confirm=True."
            )
