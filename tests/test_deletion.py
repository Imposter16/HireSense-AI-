"""Deletion tests: candidate, job and full local data cleanup."""

from __future__ import annotations

from pathlib import Path

import pytest

from hiresense.schemas.candidate import ResumeInfo
from hiresense.schemas.job import JDKeywords
from hiresense.services.scoring_service import keyword_score
from hiresense.services.screening_service import build_result
from hiresense.store import HireSenseStore
from pdf_factory import make_text_pdf


def make_store(tmp_path: Path) -> HireSenseStore:
    return HireSenseStore(tmp_path / "data", workspace_id="a" * 64)


def write_pdf(tmp_path: Path, name: str, text: str) -> Path:
    path = tmp_path / name
    path.write_bytes(make_text_pdf(text))
    return path


def make_jd() -> JDKeywords:
    return JDKeywords(
        job_title="Developer",
        must_have_skills=["Java"],
        nice_to_have_skills=[],
        min_experience_years=0,
    )


def add_candidate(
    store: HireSenseStore,
    tmp_path: Path,
    pdf_name: str = "a.pdf",
    text: str = "Java developer with professional experience",
):
    pdf = write_pdf(tmp_path, pdf_name, text)
    return store.add_candidate_from_pdf(
        name="Jane Doe",
        email=f"{Path(pdf_name).stem}@example.com",
        phone="9876543210",
        pdf_path=pdf,
    )


def add_screening(store: HireSenseStore, intake, pdf: Path) -> None:
    jd = make_jd()
    job = store.jobs.create(jd, "description")
    info = ResumeInfo(
        candidate_name="Jane Doe",
        email="",
        phone="",
        total_experience_years=2.0,
        fit_score=70,
        fit_reason="Relevant.",
        employment_history=[],
    )
    result = build_result(pdf, info, "Java developer", jd, keyword_score(jd, "Java"))
    store.screenings.save(
        job_id=job.id,
        candidate_id=intake.candidate.id,
        resume_file_id=intake.file.id,
        result=result,
    )


def test_delete_candidate_requires_confirmation(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    intake = add_candidate(store, tmp_path)

    with pytest.raises(ValueError, match="confirm=True"):
        store.delete_candidate(intake.candidate.id)


def test_delete_job_requires_confirmation(tmp_path: Path) -> None:
    store = make_store(tmp_path)

    with pytest.raises(ValueError, match="confirm=True"):
        store.delete_job(1)


def test_clear_local_data_requires_confirmation(tmp_path: Path) -> None:
    store = make_store(tmp_path)

    with pytest.raises(ValueError, match="confirm=True"):
        store.clear_local_data()


def test_delete_candidate_removes_rows_and_unreferenced_file(
    tmp_path: Path,
) -> None:
    store = make_store(tmp_path)
    intake = add_candidate(store, tmp_path)
    pdf = tmp_path / "a.pdf"
    add_screening(store, intake, pdf)
    stored_file = store.data_dir / intake.file.stored_path
    assert stored_file.is_file()

    deleted = store.delete_candidate(intake.candidate.id, confirm=True)

    assert deleted is True
    assert store.candidates.get(intake.candidate.id) is None
    assert store.files.list_for_candidate(intake.candidate.id) == []
    assert store.screenings.list_for_candidate(intake.candidate.id) == []
    assert not stored_file.exists()
    assert list((store.data_dir / "uploads").iterdir()) == []


def test_shared_pdf_blob_survives_deleting_one_candidate(
    tmp_path: Path,
) -> None:
    store = make_store(tmp_path)
    first = add_candidate(store, tmp_path, "a.pdf")
    second = add_candidate(store, tmp_path, "b.pdf")
    assert first.file.stored_path == second.file.stored_path
    stored_file = store.data_dir / first.file.stored_path

    store.delete_candidate(first.candidate.id, confirm=True)

    assert stored_file.is_file()
    assert store.candidates.get(second.candidate.id) is not None
    assert len(store.files.list_for_candidate(second.candidate.id)) == 1

    store.delete_candidate(second.candidate.id, confirm=True)

    assert not stored_file.exists()


def test_delete_job_keeps_candidates_and_files(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    intake = add_candidate(store, tmp_path)
    pdf = tmp_path / "a.pdf"
    add_screening(store, intake, pdf)
    job_id = store.jobs.list()[0].id
    stored_file = store.data_dir / intake.file.stored_path

    deleted = store.delete_job(job_id, confirm=True)

    assert deleted is True
    assert store.jobs.get(job_id) is None
    assert store.screenings.list_for_job(job_id) == []
    assert store.candidates.get(intake.candidate.id) is not None
    assert stored_file.is_file()


def test_clear_local_data_removes_rows_and_uploads(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    first = add_candidate(store, tmp_path, "a.pdf")
    second = add_candidate(
        store, tmp_path, "b.pdf", text="Python developer with experience"
    )
    add_screening(store, first, tmp_path / "a.pdf")
    store.jobs.create(make_jd(), "second description")

    removed = store.clear_local_data(confirm=True)

    assert removed == 2
    assert store.candidates.count() == 0
    assert store.jobs.count() == 0
    assert store.screenings.count() == 0
    assert store.files.all_stored_paths() == []
    assert list((store.data_dir / "uploads").iterdir()) == []

    # The schema remains usable after a clear.
    job = store.jobs.create(make_jd(), "after clear")
    assert store.jobs.get(job.id) is not None
    assert second.candidate.id != first.candidate.id


def test_delete_missing_candidate_returns_false(tmp_path: Path) -> None:
    store = make_store(tmp_path)

    assert store.delete_candidate(999, confirm=True) is False
