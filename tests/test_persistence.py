"""SQLite persistence tests using synthetic data only."""

from __future__ import annotations

from pathlib import Path

import pytest

from hiresense.db import SCHEMA_VERSION
from hiresense.schemas.candidate import ResumeInfo
from hiresense.schemas.job import JDKeywords
from hiresense.schemas.records import ReviewStatus
from hiresense.services.pdf_service import count_pages
from hiresense.services.scoring_service import keyword_score
from hiresense.services.screening_service import build_result
from hiresense.services.storage_service import StorageError
from hiresense.store import HireSenseStore
from pdf_factory import make_text_pdf

TEXT = (
    "Jane Doe jane@example.com +91 98765 43210 Java SQL Docker "
    "professional experience building backend services."
)


def make_jd() -> JDKeywords:
    return JDKeywords(
        job_title="Junior Full Stack Developer",
        must_have_skills=["Java", "SQL"],
        nice_to_have_skills=["Docker"],
        min_experience_years=1,
    )


def write_pdf(tmp_path: Path, name: str = "resume.pdf") -> Path:
    path = tmp_path / name
    path.write_bytes(make_text_pdf(TEXT))
    return path


def make_store(tmp_path: Path) -> HireSenseStore:
    return HireSenseStore(tmp_path / "data", workspace_id="a" * 64)


def make_result(jd: JDKeywords, pdf: Path, text: str = TEXT):
    info = ResumeInfo(
        candidate_name="Jane Doe",
        email="jane@example.com",
        phone="9876543210",
        total_experience_years=2.0,
        fit_score=70,
        fit_reason="Relevant backend experience.",
        employment_history=[],
    )
    return build_result(pdf, info, text, jd, keyword_score(jd, text))


def test_job_roundtrip(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    jd = make_jd()

    job = store.jobs.create(jd, description="Full job description")

    assert job.id > 0
    assert job.title == "Junior Full Stack Developer"
    assert job.description == "Full job description"
    assert job.must_have_skills == ["Java", "SQL"]
    assert job.nice_to_have_skills == ["Docker"]
    assert job.min_experience_years == 1
    assert store.jobs.get(job.id) == job
    assert len(store.jobs.list()) == 1


def test_candidate_review_status_and_notes(tmp_path: Path) -> None:
    store = make_store(tmp_path)

    candidate = store.candidates.create(
        "Jane Doe", "Jane@Example.com ", "+91 98765 43210"
    )

    assert candidate.email == "jane@example.com"
    assert candidate.phone == "9876543210"
    assert candidate.review_status is ReviewStatus.NEEDS_REVIEW

    updated = store.candidates.update_review(
        candidate.id, ReviewStatus.SHORTLISTED, notes="Strong SQL skills"
    )
    assert updated is not None
    assert updated.review_status is ReviewStatus.SHORTLISTED
    assert updated.notes == "Strong SQL skills"

    noted = store.candidates.update_notes(candidate.id, "Call on Monday")
    assert noted is not None
    assert noted.notes == "Call on Monday"


def test_intake_stores_pdf_metadata_and_screening(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    pdf = write_pdf(tmp_path)

    intake = store.add_candidate_from_pdf(
        name="Jane Doe",
        email="jane@example.com",
        phone="9876543210",
        pdf_path=pdf,
    )

    assert intake.file.original_filename == "resume.pdf"
    assert intake.file.page_count == 1
    assert intake.file.page_count == count_pages(pdf)
    assert intake.file.size_bytes == pdf.stat().st_size
    assert intake.file.sha256 == store.storage.sha256_file(pdf)
    assert not Path(intake.file.stored_path).is_absolute()
    assert (store.data_dir / intake.file.stored_path).is_file()

    jd = make_jd()
    result = make_result(jd, pdf)
    saved = store.screenings.save(
        job_id=store.jobs.create(jd, "description").id,
        candidate_id=intake.candidate.id,
        resume_file_id=intake.file.id,
        result=result,
    )

    assert saved.final_score == result.final_score
    assert saved.keyword_score == result.keyword_score
    assert saved.llm_score == 70
    assert saved.matched_must_have == ["Java", "SQL"]
    assert saved.matched_nice_to_have == ["Docker"]
    assert store.screenings.list_for_candidate(intake.candidate.id) == [saved]


def test_screening_is_upserted_per_job_and_file(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    pdf = write_pdf(tmp_path)
    intake = store.add_candidate_from_pdf(
        name="Jane", email="jane@example.com", phone="", pdf_path=pdf
    )
    jd = make_jd()
    job = store.jobs.create(jd, "description")
    first = store.screenings.save(
        job_id=job.id,
        candidate_id=intake.candidate.id,
        resume_file_id=intake.file.id,
        result=make_result(jd, pdf),
    )

    second = store.screenings.save(
        job_id=job.id,
        candidate_id=intake.candidate.id,
        resume_file_id=intake.file.id,
        result=make_result(jd, pdf).model_copy(
            update={"final_score": 99.0, "llm_score": 88}
        ),
    )

    assert second.id == first.id
    assert second.final_score == 99.0
    assert second.llm_score == 88
    assert store.screenings.count() == 1


def test_schema_initialization_is_idempotent(tmp_path: Path) -> None:
    store = make_store(tmp_path)

    store.database.initialize()

    assert store.database.schema_version() == SCHEMA_VERSION
    assert store.jobs.count() == 0


def test_quoted_values_are_parameterized(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    name = "Robert'); DROP TABLE candidates;--"
    description = "Description with 'quotes' and \"double quotes\""

    candidate = store.candidates.create(name, "", "")
    job = store.jobs.create(make_jd(), description)

    assert store.candidates.get(candidate.id) is not None
    assert store.jobs.get(job.id) is not None
    assert store.candidates.count() == 1
    assert store.jobs.count() == 1


def test_stored_paths_cannot_escape_the_data_directory(tmp_path: Path) -> None:
    store = make_store(tmp_path)

    with pytest.raises(StorageError):
        store.storage.resolve("../outside.pdf")


def test_data_directory_is_configurable(
    tmp_path: Path, monkeypatch
) -> None:
    custom = tmp_path / "custom-data"
    monkeypatch.setenv("HIRESENSE_DATA_DIR", str(custom))

    store = HireSenseStore(workspace_id="a" * 64)

    assert store.data_dir == custom.resolve()
    assert store.database_path.is_file()
    assert store.storage.uploads_dir.is_dir()
