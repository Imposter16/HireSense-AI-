"""Job management logic tests, independent of Streamlit."""

from __future__ import annotations

from pathlib import Path

import pytest

from hiresense.schemas.candidate import ScreeningResult
from hiresense.services.job_service import (
    MAX_JD_BYTES,
    JobService,
    JobValidationError,
    parse_skills,
)
from hiresense.store import HireSenseStore
from pdf_factory import make_text_pdf


def make_store(tmp_path: Path) -> HireSenseStore:
    return HireSenseStore(tmp_path / "data", workspace_id="a" * 64)


def make_service(store: HireSenseStore) -> JobService:
    return JobService(store.database, store.jobs)


class FakeUpload:
    def __init__(self, data: bytes, name: str = "jd.txt") -> None:
        self._data = data
        self.name = name

    def read(self) -> bytes:
        return self._data


def create_basic_job(service: JobService):
    return service.create_job(
        title="Backend Engineer",
        description="Build APIs with Java and SQL.",
        must_have_skills="Java, SQL",
        nice_to_have_skills="Docker",
        min_experience_years=2,
        location="Pune",
        employment_type="Full-time",
    )


def test_parse_skills_trims_and_dedupes_case_insensitively() -> None:
    assert parse_skills(" Java, java; SQL\nREST API ,, ") == [
        "Java",
        "SQL",
        "REST API",
    ]


def test_create_job_normalizes_and_persists(tmp_path: Path) -> None:
    service = make_service(make_store(tmp_path))

    job = service.create_job(
        title="  Backend Engineer  ",
        description="  Build APIs. ",
        must_have_skills="Java, java; SQL",
        nice_to_have_skills="Docker, Docker",
        min_experience_years=None,
        location=" Pune ",
        employment_type="Full-time",
    )

    assert job.title == "Backend Engineer"
    assert job.description == "Build APIs."
    assert job.must_have_skills == ["Java", "SQL"]
    assert job.nice_to_have_skills == ["Docker"]
    assert job.min_experience_years == 0
    assert job.location == "Pune"
    assert job.employment_type == "Full-time"
    assert job.archived_at is None


def test_update_job_changes_fields(tmp_path: Path) -> None:
    service = make_service(make_store(tmp_path))
    job = create_basic_job(service)

    updated = service.update_job(
        job.id,
        title="Senior Backend Engineer",
        description="Lead API development.",
        must_have_skills="Go, PostgreSQL",
        nice_to_have_skills="Kubernetes",
        min_experience_years=5,
        location="Remote",
        employment_type="Contract",
    )

    assert updated.title == "Senior Backend Engineer"
    assert updated.must_have_skills == ["Go", "PostgreSQL"]
    assert updated.min_experience_years == 5
    assert updated.location == "Remote"
    assert updated.employment_type == "Contract"


def test_archive_hides_job_and_restore_brings_it_back(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    service = make_service(store)
    job = create_basic_job(service)

    assert service.archive_job(job.id) is True

    assert service.list_jobs() == []
    archived = service.list_jobs(include_archived=True)
    assert len(archived) == 1
    assert archived[0].job.is_archived is True
    assert store.jobs.active_count() == 0

    assert service.restore_job(job.id) is True
    assert len(service.list_jobs()) == 1
    assert store.jobs.active_count() == 1


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"title": ""}, "job title"),
        ({"description": "   "}, "job description"),
        ({"employment_type": "Freelance"}, "employment type"),
        ({"min_experience_years": -1}, "negative"),
    ],
)
def test_invalid_jobs_are_rejected(
    tmp_path: Path, overrides: dict, message: str
) -> None:
    service = make_service(make_store(tmp_path))
    values = {
        "title": "Engineer",
        "description": "Description",
        "must_have_skills": "",
        "nice_to_have_skills": "",
        "min_experience_years": 0,
        "location": "",
        "employment_type": "",
    }
    values.update(overrides)

    with pytest.raises(JobValidationError, match=message):
        service.create_job(**values)


def test_resume_count_per_job(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    service = make_service(store)
    job = create_basic_job(service)
    pdf = tmp_path / "resume.pdf"
    pdf.write_bytes(make_text_pdf("Java SQL professional experience"))
    intake = store.add_candidate_from_pdf(
        name="Jane",
        email="jane@example.com",
        phone="9876543210",
        pdf_path=pdf,
    )
    other_job = service.create_job(
        title="Other",
        description="Other description",
        must_have_skills="Python",
        nice_to_have_skills="",
    )
    result = ScreeningResult(
        file="resume.pdf",
        name="Jane",
        phone="",
        email="",
        experience_years=2,
        keyword_score=80,
        llm_score=70,
        final_score=77,
        matched_must_have="Java",
        matched_nice_to_have="",
        reason="Relevant.",
    )
    store.screenings.save(
        job_id=job.id,
        candidate_id=intake.candidate.id,
        resume_file_id=intake.file.id,
        result=result,
    )

    summaries = {item.job.id: item.resume_count for item in service.list_jobs()}
    assert summaries[job.id] == 1
    assert summaries[other_job.id] == 0


def test_txt_upload_is_read_and_validated() -> None:
    service = JobService

    assert service.read_txt_upload(FakeUpload(b"Hire a backend engineer")) == (
        "Hire a backend engineer"
    )

    with pytest.raises(JobValidationError, match=".txt"):
        service.read_txt_upload(FakeUpload(b"data", name="jd.docx"))
    with pytest.raises(JobValidationError, match="empty"):
        service.read_txt_upload(FakeUpload(b"   "))
    with pytest.raises(JobValidationError, match="larger"):
        service.read_txt_upload(FakeUpload(b"x" * (MAX_JD_BYTES + 1)))
