"""Upload validation, duplicate pre-flight and batch screening for the UI.

The Streamlit screen only collects files, confirms consent and renders state.
Everything else lives here: PDF validation, exact and probable duplicate
detection, per-file failure isolation, retry-failed behaviour and persistence.

AI work is delegated to :mod:`hiresense.services.screening_service`; this module
never builds prompts or scores resumes itself.
"""

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Callable, Iterable, Protocol

from hiresense.config import Settings, get_settings
from hiresense.errors import LLMError
from hiresense.normalization import normalize_email, normalize_phone
from hiresense.schemas.candidate import ScreeningResult
from hiresense.schemas.job import JDKeywords
from hiresense.schemas.records import JobRecord
from hiresense.services.contact_service import extract_email, extract_phone
from hiresense.services.llm_service import LLMProvider, build_provider
from hiresense.services.pdf_service import (
    EmptyPdfError,
    PdfError,
    PdfLimitError,
    read_pdf_bytes,
)
from hiresense.services.screening_service import screen_resume_bytes
from hiresense.store import HireSenseStore


class ScreeningValidationError(ValueError):
    """Raised when the selection cannot be screened as a batch."""


class ScreeningFileState(str, Enum):
    """Per-file state shown in the screening workspace."""

    QUEUED = "Queued"
    PROCESSING = "Processing"
    COMPLETED = "Completed"
    FAILED = "Failed"
    DUPLICATE = "Duplicate"


class UploadedFileLike(Protocol):
    """Minimal interface for a Streamlit ``UploadedFile``."""

    name: str

    def getvalue(self) -> bytes: ...


@dataclass(frozen=True, slots=True)
class ProbableDuplicate:
    """A candidate that may be the same person or resume."""

    name: str
    reason: str
    candidate_id: int | None = None
    in_batch: bool = False


@dataclass(slots=True)
class ScreeningFile:
    """One file selected for screening and its live state."""

    filename: str
    size_bytes: int
    data: bytes = field(default=b"", repr=False)
    sha256: str = ""
    state: ScreeningFileState = ScreeningFileState.QUEUED
    message: str = ""
    retryable: bool = False
    probable_duplicates: list[ProbableDuplicate] = field(default_factory=list)
    candidate_id: int | None = None
    screening_id: int | None = None
    result: ScreeningResult | None = None

    @property
    def is_pending(self) -> bool:
        return self.state is ScreeningFileState.QUEUED

    @property
    def is_failed(self) -> bool:
        return self.state is ScreeningFileState.FAILED


ProgressCallback = Callable[[list[ScreeningFile]], None]


def format_size(size_bytes: int) -> str:
    """Return a compact human-readable file size."""
    if size_bytes < 1024:
        return f"{size_bytes} B"
    if size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f} KB"
    return f"{size_bytes / (1024 * 1024):.1f} MB"


class ScreeningWorkspace:
    """Prepare uploads, run the existing screening engine and persist results."""

    def __init__(
        self, store: HireSenseStore, settings: Settings | None = None
    ) -> None:
        self._store = store
        self._settings = settings or get_settings()

    @property
    def settings(self) -> Settings:
        return self._settings

    @property
    def store(self) -> HireSenseStore:
        return self._store

    @staticmethod
    def job_keywords(job: JobRecord) -> JDKeywords:
        """Build the screening requirements from a stored job."""
        return JDKeywords(
            job_title=job.title,
            must_have_skills=list(job.must_have_skills),
            nice_to_have_skills=list(job.nice_to_have_skills),
            min_experience_years=job.min_experience_years,
        )

    # -------------------------------------------------------------- prepare
    def prepare(
        self,
        uploads: Iterable[UploadedFileLike],
        *,
        job_id: int | None = None,
    ) -> list[ScreeningFile]:
        """Validate the selection and detect duplicates before any LLM call.

        An exact PDF is skipped when it appears twice in this batch, or when
        it was already screened *for the selected job*. The same PDF may still
        be screened for a different job, because each job needs its own score.

        Individual validation problems produce a ``Failed`` row; only a
        selection over the configured batch limit raises, because no file can
        be processed in that case.
        """
        if job_id is not None and self._store.jobs.get(job_id) is None:
            raise PermissionError("The job is not in this workspace.")

        selected = list(uploads)
        limit = self._settings.max_batch_size
        if len(selected) > limit:
            raise ScreeningValidationError(
                f"You selected {len(selected)} files, but the batch limit is "
                f"{limit}. Remove {len(selected) - limit} file(s), or raise "
                "HIRESENSE_MAX_BATCH_SIZE if your Groq plan can handle more."
            )

        files: list[ScreeningFile] = []
        seen_hashes: dict[str, ScreeningFile] = {}
        batch_contacts: dict[tuple[str, str], str] = {}

        for upload in selected:
            filename = Path(
                str(getattr(upload, "name", "") or "resume.pdf")
            ).name
            try:
                data = self._read_bytes(upload)
            except Exception:  # noqa: BLE001 - one bad upload must not abort
                files.append(
                    ScreeningFile(
                        filename=filename,
                        size_bytes=0,
                        state=ScreeningFileState.FAILED,
                        message=(
                            "Could not read this file from the browser. "
                            "Remove it and select it again."
                        ),
                    )
                )
                continue

            item = ScreeningFile(filename=filename, size_bytes=len(data), data=data)
            files.append(item)

            if not filename.lower().endswith(".pdf"):
                self._fail(item, "Only PDF files are supported.")
                continue
            if not data:
                self._fail(item, "This file is empty.")
                continue
            if len(data) > self._settings.max_pdf_bytes:
                self._fail(
                    item,
                    f"This PDF is {format_size(len(data))}, above the "
                    f"{format_size(self._settings.max_pdf_bytes)} limit.",
                )
                continue
            if not data.lstrip()[:5].startswith(b"%PDF-"):
                self._fail(item, "This file does not look like a valid PDF.")
                continue

            sha256 = hashlib.sha256(data).hexdigest()
            item.sha256 = sha256

            earlier = seen_hashes.get(sha256)
            if earlier is not None:
                item.state = ScreeningFileState.DUPLICATE
                item.message = (
                    f"Identical to “{earlier.filename}” in this batch, so it "
                    "will not be sent to Groq again."
                )
                continue

            existing = self._store.files.find_by_sha(sha256)
            if existing and job_id is not None:
                screened_for_job = {
                    screening.resume_file_id
                    for screening in self._store.screenings.list_for_job(job_id)
                }
                already = next(
                    (
                        file_record
                        for file_record in existing
                        if file_record.id in screened_for_job
                    ),
                    None,
                )
                if already is not None:
                    candidate = self._store.candidates.get(already.candidate_id)
                    whose = (
                        f"“{candidate.name}”"
                        if candidate
                        else "an existing candidate"
                    )
                    item.state = ScreeningFileState.DUPLICATE
                    item.message = (
                        f"This exact PDF was already screened for this job "
                        f"for {whose} (resume #{already.id}). It will be "
                        "skipped."
                    )
                    continue

            try:
                text = read_pdf_bytes(
                    data,
                    filename=filename,
                    max_bytes=self._settings.max_pdf_bytes,
                    max_pages=self._settings.max_pdf_pages,
                )
            except EmptyPdfError:
                self._fail(
                    item,
                    "No readable text was found. This may be a scanned or "
                    "image-only PDF, which is not supported because HireSense "
                    "does not use OCR.",
                )
                continue
            except PdfLimitError as exc:
                self._fail(
                    item,
                    f"{exc}. Raise HIRESENSE_MAX_PDF_PAGES or split the PDF.",
                )
                continue
            except PdfError:
                self._fail(
                    item,
                    "This PDF could not be opened. It may be encrypted, "
                    "corrupt, or not a real PDF.",
                )
                continue

            item.probable_duplicates = self._probable_duplicates(
                text, batch_contacts
            )
            if item.probable_duplicates:
                item.message = (
                    "Possible duplicate of an existing candidate. Review the "
                    "match before screening."
                )
            seen_hashes[sha256] = item
            self._remember_contacts(batch_contacts, text, filename)

        return files

    @staticmethod
    def _read_bytes(upload: UploadedFileLike) -> bytes:
        getter = getattr(upload, "getvalue", None)
        if callable(getter):
            return bytes(getter())
        return bytes(upload.read())  # type: ignore[attr-defined]

    @staticmethod
    def _fail(item: ScreeningFile, message: str) -> None:
        item.state = ScreeningFileState.FAILED
        item.retryable = False
        item.message = message

    def _probable_duplicates(
        self, text: str, batch_contacts: dict[tuple[str, str], str]
    ) -> list[ProbableDuplicate]:
        email = normalize_email(extract_email(text))
        phone = normalize_phone(extract_phone(text))
        found: dict[int, list[str]] = {}
        batch_found: dict[str, list[str]] = {}

        for kind, value in (("email", email), ("phone", phone)):
            if not value:
                continue
            matches = (
                self._store.candidates.find_by_email(value)
                if kind == "email"
                else self._store.candidates.find_by_phone(value)
            )
            for candidate in matches:
                found.setdefault(candidate.id, []).append(
                    "Same email address"
                    if kind == "email"
                    else "Same phone number"
                )
            other = batch_contacts.get((kind, value))
            if other:
                batch_found.setdefault(other, []).append(
                    "Same email address" if kind == "email" else "Same phone number"
                )

        results: list[ProbableDuplicate] = []
        for candidate_id, reasons in sorted(found.items()):
            candidate = self._store.candidates.get(candidate_id)
            results.append(
                ProbableDuplicate(
                    name=candidate.name if candidate else f"Candidate #{candidate_id}",
                    reason=", ".join(dict.fromkeys(reasons)),
                    candidate_id=candidate_id,
                )
            )
        for filename, reasons in batch_found.items():
            results.append(
                ProbableDuplicate(
                    name=filename,
                    reason=", ".join(dict.fromkeys(reasons))
                    + " as another file in this batch",
                    in_batch=True,
                )
            )
        return results

    @staticmethod
    def _remember_contacts(
        contacts: dict[tuple[str, str], str], text: str, filename: str
    ) -> None:
        email = normalize_email(extract_email(text))
        phone = normalize_phone(extract_phone(text))
        if email:
            contacts.setdefault(("email", email), filename)
        if phone:
            contacts.setdefault(("phone", phone), filename)

    # --------------------------------------------------------------- screen
    def screen(
        self,
        files: list[ScreeningFile],
        job: JobRecord,
        *,
        provider: LLMProvider | None = None,
        api_key: str | None = None,
        on_update: ProgressCallback | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> list[ScreeningFile]:
        """Screen every queued file, isolating failures per file.

        A failure in one file never stops the rest of the batch. Successful
        results are persisted immediately through the store.
        """
        owned_job = self._store.jobs.get(getattr(job, "id", None))
        if owned_job is None:
            raise PermissionError("The job is not in this workspace.")

        jd = self.job_keywords(owned_job)
        llm = provider or build_provider(api_key, settings=self._settings)
        pending = [item for item in files if item.is_pending]

        for index, item in enumerate(pending):
            item.state = ScreeningFileState.PROCESSING
            item.message = "Extracting text and asking Groq for an assessment…"
            item.retryable = False
            if on_update is not None:
                on_update(files)

            try:
                result = screen_resume_bytes(
                    jd,
                    item.data,
                    item.filename,
                    provider=llm,
                    settings=self._settings,
                )
                stored = self._store.storage.store_bytes(
                    item.data, filename=item.filename
                )
                intake, screening = self._store.record_screening(
                    job_id=owned_job.id,
                    original_filename=item.filename,
                    result=result,
                    stored_resume=stored,
                )
                item.candidate_id = intake.candidate.id
                item.screening_id = screening.id
                item.result = result
                item.state = ScreeningFileState.COMPLETED
                item.message = (
                    f"Screened and saved for candidate #{intake.candidate.id}."
                )
                self._merge_persisted_duplicates(item, intake)
            except Exception as exc:  # noqa: BLE001 - keep the batch running
                item.state = ScreeningFileState.FAILED
                # Any provider failure can be retried by HR (for example after
                # fixing the key or a model setting). PDF problems cannot.
                item.retryable = isinstance(exc, LLMError)
                item.message = self._failure_message(item.filename, exc)

            if on_update is not None:
                on_update(files)
            if (
                index < len(pending) - 1
                and self._settings.request_delay_seconds > 0
            ):
                sleep(self._settings.request_delay_seconds)

        return files

    def retry_failed(
        self,
        files: list[ScreeningFile],
        job: JobRecord,
        *,
        provider: LLMProvider | None = None,
        api_key: str | None = None,
        on_update: ProgressCallback | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> int:
        """Re-queue only retryable failures and screen them again.

        Completed files and duplicates are never sent to the provider again.
        Returns the number of files retried.
        """
        retryable = [
            item for item in files if item.is_failed and item.retryable
        ]
        for item in retryable:
            item.state = ScreeningFileState.QUEUED
            item.message = "Queued for retry."
            item.retryable = False
        if not retryable:
            return 0
        self.screen(
            files,
            job,
            provider=provider,
            api_key=api_key,
            on_update=on_update,
            sleep=sleep,
        )
        return len(retryable)

    def _merge_persisted_duplicates(self, item: ScreeningFile, intake) -> None:
        """Add duplicate matches found after persistence, without repeats."""
        known = {
            duplicate.name.casefold()
            for duplicate in item.probable_duplicates
            if duplicate.candidate_id is not None
        }
        for match in intake.duplicates.matches:
            candidate = self._store.candidates.get(match.candidate_id)
            name = (
                candidate.name if candidate else f"Candidate #{match.candidate_id}"
            )
            if name.casefold() in known:
                continue
            item.probable_duplicates.append(
                ProbableDuplicate(
                    name=name,
                    reason=match.reason,
                    candidate_id=match.candidate_id,
                )
            )

    @staticmethod
    def _failure_message(filename: str, exc: BaseException) -> str:
        if isinstance(exc, EmptyPdfError):
            return (
                "No readable text was found. This may be a scanned PDF; "
                "HireSense does not use OCR."
            )
        if isinstance(exc, PdfLimitError):
            return f"{exc}"
        if isinstance(exc, PdfError):
            return (
                "This PDF could not be read. It may be encrypted or corrupt."
            )
        if isinstance(exc, LLMError):
            return str(exc)
        return (
            f"Something went wrong while processing “{filename}”. The other "
            "files were not affected."
        )

    # ------------------------------------------------------------- summary
    @staticmethod
    def counts(files: list[ScreeningFile]) -> dict[ScreeningFileState, int]:
        """Count files by state for the summary strip."""
        summary = {state: 0 for state in ScreeningFileState}
        for item in files:
            summary[item.state] += 1
        return summary

    @staticmethod
    def retryable_failures(files: list[ScreeningFile]) -> int:
        return sum(1 for item in files if item.is_failed and item.retryable)
