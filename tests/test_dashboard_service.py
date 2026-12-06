"""Dashboard queries, including empty-state behavior."""

from __future__ import annotations

from pathlib import Path

from hiresense.schemas.candidate import ScreeningResult
from hiresense.schemas.job import JDKeywords
from hiresense.schemas.records import ReviewStatus
from hiresense.services.dashboard_service import DashboardService
from hiresense.store import HireSenseStore
from pdf_factory import make_text_pdf

PDF_TEXT_ONE = "Java SQL Docker professional backend experience resume text"
PDF_TEXT_TWO = "Python APIs professional backend experience resume text two"


def make_store(tmp_path: Path) -> HireSenseStore:
    return HireSenseStore(tmp_path / "data", workspace_id="a" * 64)


def make_jd(title: str = "Backend Engineer") -> JDKeywords:
    return JDKeywords(
        job_title=title,
        must_have_skills=["Java"],
        nice_to_have_skills=[],
        min_experience_years=1,
    )


def add_candidate(store: HireSenseStore, tmp_path: Path, name: str, text: str):
    pdf = tmp_path / name
    pdf.write_bytes(make_text_pdf(text))
    return store.add_candidate_from_pdf(
        name=name.replace(".pdf", "").title(),
        email=f"{name}@example.com",
        phone="9876543210",
        pdf_path=pdf,
    )


def save_screening(
    store: HireSenseStore, job_id: int, intake, score: float, file_name: str
) -> None:
    store.screenings.save(
        job_id=job_id,
        candidate_id=intake.candidate.id,
        resume_file_id=intake.file.id,
        result=ScreeningResult(
            file=file_name,
            name=intake.candidate.name,
            phone="",
            email="",
            experience_years=2,
            keyword_score=80,
            llm_score=int(score),
            final_score=score,
            matched_must_have="Java",
            matched_nice_to_have="",
            reason="Relevant.",
        ),
    )


def test_empty_dashboard_has_zero_metrics(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    service = DashboardService(store.database, store.jobs)

    data = service.load()

    assert data.is_empty is True
    assert data.metrics.resumes_screened == 0
    assert data.metrics.active_jobs == 0
    assert data.metrics.shortlisted == 0
    assert data.metrics.awaiting_review == 0
    assert data.recent_activity == []
    assert data.recent_jobs == []


def test_dashboard_reflects_sqlite_records(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    job = store.jobs.create(make_jd(), "Backend role")
    archived_job = store.jobs.create(make_jd("Old role"), "Archived role")
    store.jobs.archive(archived_job.id)

    first = add_candidate(store, tmp_path, "jane.pdf", PDF_TEXT_ONE)
    second = add_candidate(store, tmp_path, "john.pdf", PDF_TEXT_TWO)
    third = store.candidates.create(
        "Rejected Person", "rejected@example.com", "9123456780"
    )

    store.candidates.update_review(
        first.candidate.id, ReviewStatus.SHORTLISTED
    )
    store.candidates.update_review(third.id, ReviewStatus.REJECTED)
    save_screening(store, job.id, first, 88.5, "jane.pdf")
    save_screening(store, job.id, second, 72.0, "john.pdf")

    data = DashboardService(store.database, store.jobs).load()

    assert data.is_empty is False
    assert data.metrics.resumes_screened == 2
    assert data.metrics.active_jobs == 1
    assert data.metrics.shortlisted == 1
    assert data.metrics.awaiting_review == 1
    assert len(data.recent_activity) == 2
    assert {item.job_title for item in data.recent_activity} == {
        "Backend Engineer"
    }
    assert [item.job.id for item in data.recent_jobs] == [job.id]
    assert data.recent_jobs[0].resume_count == 2


def test_recent_activity_is_limited_and_newest_first(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    job = store.jobs.create(make_jd(), "Role")
    for index in range(8):
        intake = add_candidate(
            store,
            tmp_path,
            f"person{index}.pdf",
            f"Java SQL resume number {index} with professional experience",
        )
        save_screening(store, job.id, intake, float(index), f"person{index}.pdf")

    activity = DashboardService(
        store.database, store.jobs
    ).recent_activity(limit=3)

    assert len(activity) == 3
    assert [item.final_score for item in activity] == [7.0, 6.0, 5.0]
