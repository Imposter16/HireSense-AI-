"""Workspace-scoped persistence facade for the HireSense application."""

from __future__ import annotations

import os
from pathlib import Path

from hiresense import config
from hiresense.auth import WorkspaceIdentity
from hiresense.config import StorageConfigurationError
from hiresense.db import Database, PostgresDatabase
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
from hiresense.services.storage_service import (
    ResumeStorage,
    S3ResumeStorage,
    StorageError,
    StoredResume,
)


class HireSenseStore:
    """Repositories and private object storage bound to one OIDC workspace."""

    def __init__(
        self,
        data_dir: str | Path | None = None,
        *,
        workspace_id: str | None = None,
        database: Database | PostgresDatabase | None = None,
        storage: ResumeStorage | S3ResumeStorage | None = None,
    ) -> None:
        mode = config.storage_mode()
        if (
            mode == "managed"
            and not config.managed_hr_workflows_enabled()
        ):
            raise StorageConfigurationError(
                "Managed HR workflows are disabled. The authenticated "
                "read-only synthetic demo is active until "
                "HIRESENSE_MANAGED_HR_ENABLED=true is explicitly configured."
            )
        if (database is None) != (storage is None):
            raise ValueError(
                "Provide both a database and private storage backend."
            )
        if (
            mode == "managed"
            and database is not None
            and (
                not isinstance(database, PostgresDatabase)
                or not isinstance(storage, S3ResumeStorage)
            )
        ):
            raise StorageConfigurationError(
                "Managed mode requires PostgreSQL and private S3-compatible "
                "storage; local backends are not allowed."
            )
        if not isinstance(workspace_id, str) or not workspace_id.strip():
            raise ValueError(
                "A workspace identity is required. Pass an explicit "
                "workspace_id, or use HireSenseStore.for_identity() to bind "
                "the store to an authenticated Google identity."
            )
        workspace_id = workspace_id.strip()
        if database is None:
            if mode not in {"sqlite-test", "sqlite-dev"}:
                raise StorageConfigurationError(
                    "The managed application store must be created with "
                    "HireSenseStore.for_identity(). SQLite is available only "
                    "in explicit isolated development/test mode."
                )
            local_root = data_dir or os.getenv(
                "HIRESENSE_DATA_DIR", ""
            ).strip()
            if not local_root:
                raise StorageConfigurationError(
                    "SQLite development storage requires an explicit "
                    "HIRESENSE_DATA_DIR isolated data directory."
                )
            self.data_dir = Path(local_root).expanduser().resolve()
            database = Database(
                self.data_dir / "hiresense.db",
                workspace_id=workspace_id,
            )
            storage = ResumeStorage(
                self.data_dir, workspace_id=workspace_id
            )
        else:
            self.data_dir = (
                Path(data_dir).expanduser().resolve()
                if data_dir is not None
                else None
            )
            database_workspace = getattr(database, "workspace_id", None)
            if (
                not isinstance(database_workspace, str)
                or database_workspace != workspace_id
            ):
                raise StorageConfigurationError(
                    "The database does not belong to the requested workspace."
                )
            storage_workspace = getattr(storage, "workspace_id", None)
            if (
                not isinstance(storage_workspace, str)
                or storage_workspace != workspace_id
            ):
                raise StorageConfigurationError(
                    "The private file store does not belong to the requested "
                    "workspace."
                )
        self.workspace_id = workspace_id
        self.database = database
        self.storage = storage
        self.database.initialize()
        self.storage.ensure()

        self.jobs = JobRepository(self.database)
        self.candidates = CandidateRepository(self.database)
        self.files = ResumeFileRepository(self.database)
        self.screenings = ScreeningRepository(self.database)
        self.decisions = DuplicateDecisionRepository(self.database)
        self.duplicates = DuplicateService(
            self.files, self.candidates, self.decisions
        )

    @classmethod
    def for_identity(
        cls,
        identity: WorkspaceIdentity,
        *,
        data_root: str | Path | None = None,
    ) -> "HireSenseStore":
        """Create a store whose SQL and object keys are bound to OIDC identity."""
        if not isinstance(identity, WorkspaceIdentity):
            raise TypeError("A verified Google OIDC identity is required.")
        workspace_id = identity.identity_key
        if len(workspace_id) != 64 or any(
            char not in "0123456789abcdef" for char in workspace_id
        ):
            raise StorageConfigurationError("Invalid workspace identity.")

        mode = config.storage_mode()
        if mode == "managed":
            if not config.managed_hr_workflows_enabled():
                raise StorageConfigurationError(
                    "Managed HR workflows are disabled. The authenticated "
                    "read-only synthetic demo is active until "
                    "HIRESENSE_MANAGED_HR_ENABLED=true is explicitly configured."
                )
            settings = config.managed_storage_config()
            return cls(
                workspace_id=workspace_id,
                database=PostgresDatabase(settings, workspace_id),
                storage=S3ResumeStorage(settings, workspace_id),
            )
        if mode not in {"sqlite-dev", "sqlite-test"}:
            raise StorageConfigurationError(
                "HIRESENSE_STORAGE_MODE must be 'managed', 'sqlite-dev', or "
                "'sqlite-test'."
            )

        raw_root = data_root or os.getenv("HIRESENSE_DATA_DIR", "").strip()
        if not raw_root:
            raise StorageConfigurationError(
                "SQLite development mode requires HIRESENSE_DATA_DIR to name "
                "an isolated data directory."
            )
        root = Path(raw_root).expanduser().resolve()
        workspaces_dir = root / "workspaces"
        if workspaces_dir.is_symlink():
            raise StorageConfigurationError(
                "The local workspace root is not a trusted directory."
            )
        workspaces_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            os.chmod(workspaces_dir, 0o700)
        except OSError:
            pass
        workspace_dir = workspaces_dir / workspace_id
        if workspace_dir.is_symlink():
            raise StorageConfigurationError(
                "The local workspace path is not a trusted directory."
            )
        workspace_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            os.chmod(workspace_dir, 0o700)
        except OSError:
            pass
        if not workspace_dir.resolve().is_relative_to(workspaces_dir.resolve()):
            raise StorageConfigurationError(
                "The local workspace escaped the configured data directory."
            )
        return cls(workspace_dir, workspace_id=workspace_id)

    @property
    def database_path(self) -> Path | None:
        return (
            self.data_dir / "hiresense.db"
            if self.data_dir is not None
            else None
        )

    @property
    def database_description(self) -> str:
        return (
            "Isolated SQLite database (explicit local development only)"
            if self.data_dir is not None
            else "Managed PostgreSQL with workspace row-level security"
        )

    @property
    def storage_description(self) -> str:
        return (
            str(self.data_dir)
            if self.data_dir is not None
            else "Private S3-compatible object storage, workspace-scoped keys"
        )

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
        original_filename: str,
        result: ScreeningResult,
        pdf_path: str | Path | None = None,
        stored_resume: StoredResume | None = None,
        page_count: int | None = None,
    ) -> tuple[CandidateIntake, ScreeningRecord]:
        """Persist one successfully screened resume and its score.

        The PDF is stored once by content, the candidate is created from the
        screening result, probable duplicates are reported for HR review and
        the result is saved for the job. This is the single persistence path
        used by the Streamlit screening workspace.
        """
        if self.jobs.get(job_id) is None:
            raise PermissionError("The job is not in this workspace.")

        if stored_resume is not None:
            stored = stored_resume
            try:
                resume_is_owned = self.storage.exists(stored.relative_path)
            except StorageError:
                resume_is_owned = False
            if not resume_is_owned:
                raise PermissionError(
                    "The resume file is not in this workspace."
                )
        elif pdf_path is not None:
            stored = self.storage.store(pdf_path)
        else:
            raise ValueError(
                "Provide the uploaded file or its workspace-scoped stored object."
            )
        candidate = self.candidates.create(
            name=result.name, email=result.email, phone=result.phone
        )
        safe_name = Path(original_filename).name or (
            Path(pdf_path).name if pdf_path is not None else "resume.pdf"
        )
        file_record = self.files.create_or_get(
            candidate.id,
            original_filename=safe_name,
            stored_path=stored.relative_path,
            sha256=stored.sha256,
            size_bytes=stored.size_bytes,
            page_count=(
                page_count
                if page_count is not None
                else (
                    count_pages(pdf_path)
                    if pdf_path is not None
                    else None
                )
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
        if (
            self.candidates.get(candidate_id) is None
            or self.candidates.get(matched_candidate_id) is None
        ):
            raise PermissionError(
                "Both candidates must belong to this workspace."
            )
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

    def clear_workspace_data(self, *, confirm: bool = False) -> int:
        """Delete this workspace's rows and uploads; return files removed.

        Requires ``confirm=True``. The schema is kept so the app can keep
        running with an empty workspace.
        """
        self._require_confirmation(confirm, "clear all workspace data")
        with self.database.connection() as connection:
            for table in (
                "duplicate_decisions",
                "screening_results",
                "resume_files",
                "candidates",
                "jobs",
            ):
                connection.execute(
                    f"DELETE FROM {table} WHERE workspace_id = ?",
                    (self.database.workspace_id,),
                )
        return self.storage.clear()

    def clear_local_data(self, *, confirm: bool = False) -> int:
        """Backward-compatible alias for :meth:`clear_workspace_data`."""
        return self.clear_workspace_data(confirm=confirm)

    @staticmethod
    def _require_confirmation(confirm: bool, action: str) -> None:
        if not confirm:
            raise ValueError(
                f"Refusing to {action} without confirmation. Pass confirm=True."
            )
