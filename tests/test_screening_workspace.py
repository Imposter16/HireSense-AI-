"""Tests for the upload/screening workspace. No network or real resumes."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from pypdf import PdfWriter

from hiresense.config import Settings
from hiresense.errors import LLMConnectionError
from hiresense.schemas.job import JDKeywords
from hiresense.services.screening_workspace import (
    ScreeningFileState,
    ScreeningValidationError,
    ScreeningWorkspace,
)
from hiresense.store import HireSenseStore
from llm_fakes import VALID_RESUME_JSON, FakeProvider
from pdf_factory import make_text_pdf

BODY = (
    "Jane Doe jane@example.com +91 98765 43210 Java SQL Docker "
    "professional experience building backend services."
)


class Upload:
    """Minimal stand-in for a Streamlit ``UploadedFile``."""

    def __init__(self, name: str, data: bytes) -> None:
        self.name = name
        self._data = data

    def getvalue(self) -> bytes:
        return self._data


def make_settings(**overrides) -> Settings:
    values = {
        "max_batch_size": 10,
        "request_delay_seconds": 0.0,
        "max_retries": 0,
        "max_pdf_bytes": 10 * 1024 * 1024,
    }
    values.update(overrides)
    return replace(Settings(), **values)


def make_jd() -> JDKeywords:
    return JDKeywords(
        job_title="Backend Engineer",
        must_have_skills=["Java", "SQL"],
        nice_to_have_skills=["Docker"],
        min_experience_years=1,
    )


def make_workspace(
    tmp_path: Path, settings: Settings | None = None
) -> tuple[ScreeningWorkspace, HireSenseStore]:
    store = HireSenseStore(tmp_path / "data", workspace_id="a" * 64)
    return ScreeningWorkspace(store, settings or make_settings()), store


def make_job(store: HireSenseStore):
    return store.jobs.create(make_jd(), "Build backend services.")


def blank_pdf() -> bytes:
    from io import BytesIO

    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def test_validation_failures_are_isolated_per_file(tmp_path: Path) -> None:
    workspace, _ = make_workspace(
        tmp_path, make_settings(max_pdf_bytes=2048)
    )
    uploads = [
        Upload("good.pdf", make_text_pdf(BODY)),
        Upload("notes.txt", b"not a pdf"),
        Upload("empty.pdf", b""),
        Upload("huge.pdf", b"%PDF-1.4" + b"0" * 3000),
    ]

    files = workspace.prepare(uploads)

    assert files[0].state is ScreeningFileState.QUEUED
    assert files[1].state is ScreeningFileState.FAILED
    assert "Only PDF" in files[1].message
    assert files[2].state is ScreeningFileState.FAILED
    assert "empty" in files[2].message.lower()
    assert files[3].state is ScreeningFileState.FAILED
    assert "limit" in files[3].message
    assert all(not item.retryable for item in files[1:])


def test_batch_limit_is_checked_before_reading(tmp_path: Path) -> None:
    workspace, _ = make_workspace(
        tmp_path, make_settings(max_batch_size=2)
    )
    uploads = [
        Upload(f"resume_{index}.pdf", make_text_pdf(BODY))
        for index in range(3)
    ]

    with pytest.raises(ScreeningValidationError, match="batch limit"):
        workspace.prepare(uploads)


def test_non_pdf_bytes_are_rejected(tmp_path: Path) -> None:
    workspace, _ = make_workspace(tmp_path)

    files = workspace.prepare([Upload("resume.pdf", b"simple text")])

    assert files[0].state is ScreeningFileState.FAILED
    assert "valid PDF" in files[0].message


def test_exact_duplicate_in_batch_is_skipped_before_llm(
    tmp_path: Path,
) -> None:
    workspace, store = make_workspace(tmp_path)
    job = make_job(store)
    data = make_text_pdf(BODY)
    files = workspace.prepare(
        [Upload("first.pdf", data), Upload("copy.pdf", data)]
    )

    assert files[0].state is ScreeningFileState.QUEUED
    assert files[1].state is ScreeningFileState.DUPLICATE
    assert "first.pdf" in files[1].message

    provider = FakeProvider([VALID_RESUME_JSON])
    workspace.screen(files, job, provider=provider, sleep=lambda _: None)

    assert files[0].state is ScreeningFileState.COMPLETED
    assert files[1].state is ScreeningFileState.DUPLICATE
    assert len(provider.calls) == 1
    assert store.screenings.count() == 1


def test_already_uploaded_pdf_is_skipped_on_a_later_batch(
    tmp_path: Path,
) -> None:
    workspace, store = make_workspace(tmp_path)
    job = make_job(store)
    data = make_text_pdf(BODY)

    first = workspace.prepare([Upload("resume.pdf", data)], job_id=job.id)
    workspace.screen(
        first, job, provider=FakeProvider([VALID_RESUME_JSON]), sleep=lambda _: None
    )
    assert first[0].state is ScreeningFileState.COMPLETED

    again = workspace.prepare([Upload("resume.pdf", data)], job_id=job.id)

    assert again[0].state is ScreeningFileState.DUPLICATE
    assert "already screened for this job" in again[0].message
    assert store.screenings.count() == 1


def test_same_pdf_can_be_screened_for_a_different_job(
    tmp_path: Path,
) -> None:
    workspace, store = make_workspace(tmp_path)
    job_a = make_job(store)
    job_b = store.jobs.create(
        JDKeywords(
            job_title="Data Engineer",
            must_have_skills=["SQL"],
            nice_to_have_skills=[],
            min_experience_years=0,
        ),
        "Build data pipelines.",
    )
    data = make_text_pdf(BODY)

    first = workspace.prepare([Upload("resume.pdf", data)], job_id=job_a.id)
    workspace.screen(
        first, job_a, provider=FakeProvider([VALID_RESUME_JSON]), sleep=lambda _: None
    )

    second = workspace.prepare([Upload("resume.pdf", data)], job_id=job_b.id)
    assert second[0].state is ScreeningFileState.QUEUED
    workspace.screen(
        second,
        job_b,
        provider=FakeProvider([VALID_RESUME_JSON]),
        sleep=lambda _: None,
    )

    assert second[0].state is ScreeningFileState.COMPLETED
    assert len(store.screenings.list_for_job(job_a.id)) == 1
    assert len(store.screenings.list_for_job(job_b.id)) == 1


def test_corrupt_empty_and_unreadable_pdfs_do_not_stop_the_batch(
    tmp_path: Path,
) -> None:
    workspace, store = make_workspace(tmp_path)
    job = make_job(store)
    uploads = [
        Upload("good.pdf", make_text_pdf(BODY)),
        Upload("broken.pdf", b"%PDF-1.4 this is not a real pdf"),
        Upload("blank.pdf", blank_pdf()),
    ]

    files = workspace.prepare(uploads)
    provider = FakeProvider([VALID_RESUME_JSON])
    workspace.screen(files, job, provider=provider, sleep=lambda _: None)

    assert files[0].state is ScreeningFileState.COMPLETED
    assert files[1].state is ScreeningFileState.FAILED
    assert "could not be opened" in files[1].message
    assert files[2].state is ScreeningFileState.FAILED
    assert "OCR" in files[2].message
    assert len(provider.calls) == 1
    assert store.screenings.count() == 1


def test_llm_failure_leaves_other_files_completed_and_retry_only_failed(
    tmp_path: Path,
) -> None:
    workspace, store = make_workspace(tmp_path)
    job = make_job(store)
    first_text = make_text_pdf(BODY)
    second_text = make_text_pdf(BODY + " Additional unique text for file two.")
    files = workspace.prepare(
        [
            Upload("one.pdf", first_text),
            Upload("two.pdf", second_text),
        ]
    )

    provider = FakeProvider(
        [
            LLMConnectionError("offline", retryable=True),
            VALID_RESUME_JSON,
        ]
    )
    workspace.screen(files, job, provider=provider, sleep=lambda _: None)

    assert files[0].state is ScreeningFileState.FAILED
    assert files[0].retryable is True
    assert files[1].state is ScreeningFileState.COMPLETED
    assert len(provider.calls) == 2
    assert store.screenings.count() == 1

    retry_provider = FakeProvider([VALID_RESUME_JSON])
    retried = workspace.retry_failed(
        files, job, provider=retry_provider, sleep=lambda _: None
    )

    assert retried == 1
    assert len(retry_provider.calls) == 1
    assert files[0].state is ScreeningFileState.COMPLETED
    assert files[1].state is ScreeningFileState.COMPLETED
    assert store.screenings.count() == 2


def test_non_retryable_failures_are_not_retried(tmp_path: Path) -> None:
    workspace, store = make_workspace(tmp_path)
    job = make_job(store)
    files = workspace.prepare(
        [Upload("broken.pdf", b"%PDF-1.4 this is not a real pdf")]
    )

    retried = workspace.retry_failed(files, job, provider=FakeProvider([]))

    assert retried == 0
    assert files[0].state is ScreeningFileState.FAILED


def test_probable_duplicate_is_flagged_for_review(tmp_path: Path) -> None:
    workspace, store = make_workspace(tmp_path)
    existing = store.candidates.create(
        "Jane Doe", "jane@example.com", "9876543210"
    )

    files = workspace.prepare([Upload("jane.pdf", make_text_pdf(BODY))])

    assert files[0].state is ScreeningFileState.QUEUED
    assert files[0].probable_duplicates
    assert files[0].probable_duplicates[0].candidate_id == existing.id
    assert "Same email address" in files[0].probable_duplicates[0].reason


def test_successful_result_is_persisted_with_scores(tmp_path: Path) -> None:
    workspace, store = make_workspace(tmp_path)
    job = make_job(store)
    data = make_text_pdf(BODY)
    files = workspace.prepare([Upload("jane.pdf", data)])

    workspace.screen(
        files, job, provider=FakeProvider([VALID_RESUME_JSON]), sleep=lambda _: None
    )

    completed = files[0]
    assert completed.state is ScreeningFileState.COMPLETED
    assert completed.candidate_id is not None
    assert completed.screening_id is not None
    assert completed.result is not None
    assert completed.result.final_score > 0

    saved = store.screenings.list_for_job(job.id)
    assert len(saved) == 1
    assert saved[0].final_score == completed.result.final_score
    assert saved[0].llm_score == 70
    file_record = store.files.get(saved[0].resume_file_id)
    assert file_record is not None
    assert (store.data_dir / file_record.stored_path).is_file()
