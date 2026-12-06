"""Tests for candidate ranking and profile reads. Synthetic data only."""

from __future__ import annotations

from pathlib import Path

import pytest

from hiresense.schemas.candidate import EmploymentEntry, ScreeningResult
from hiresense.schemas.job import JDKeywords
from hiresense.schemas.records import ReviewStatus
from hiresense.services.ranking_service import (
    ComparisonError,
    HistoryState,
    RankingService,
)
from hiresense.store import HireSenseStore
from pdf_factory import make_text_pdf

TEXT = (
    "Jane Doe jane@example.com +91 98765 43210 Java SQL Docker "
    "professional experience building backend services."
)


def make_store(tmp_path: Path) -> HireSenseStore:
    return HireSenseStore(tmp_path / "data", workspace_id="a" * 64)


def make_job(
    store: HireSenseStore,
    *,
    title: str = "Backend Engineer",
    must: tuple[str, ...] = ("Java", "SQL"),
    nice: tuple[str, ...] = ("Docker",),
):
    return store.jobs.create(
        JDKeywords(
            job_title=title,
            must_have_skills=list(must),
            nice_to_have_skills=list(nice),
            min_experience_years=1,
        ),
        "Build backend services.",
    )


def add_candidate(
    store: HireSenseStore,
    tmp_path: Path,
    *,
    name: str,
    filename: str,
    email: str = "",
    phone: str = "",
):
    pdf = tmp_path / filename
    pdf.write_bytes(make_text_pdf(TEXT + f" {name}"))
    return store.add_candidate_from_pdf(
        name=name,
        email=email,
        phone=phone,
        pdf_path=pdf,
    )


def add_screening(
    store: HireSenseStore,
    intake,
    job,
    *,
    experience: float = 2.0,
    keyword: float = 85.0,
    llm: int = 70,
    final: float = 80.5,
    must: str = "Java",
    nice: str = "Docker",
    reason: str = "Relevant backend experience.",
    history: list[EmploymentEntry] | None = None,
    extracted: bool = True,
):
    result = ScreeningResult(
        file=intake.file.original_filename,
        name=intake.candidate.name,
        phone=intake.candidate.phone,
        email=intake.candidate.email,
        experience_years=experience,
        keyword_score=keyword,
        llm_score=llm,
        final_score=final,
        matched_must_have=must,
        matched_nice_to_have=nice,
        reason=reason,
        employment_history=history or [],
    )
    record = store.screenings.save(
        job_id=job.id,
        candidate_id=intake.candidate.id,
        resume_file_id=intake.file.id,
        result=result,
    )
    if not extracted:
        # Simulate a result written before employment history was extracted.
        with store.database.connection() as connection:
            connection.execute(
                """
                UPDATE screening_results
                SET employment_history_extracted = 0
                WHERE id = ?
                """,
                (record.id,),
            )
        record = store.screenings.get(record.id)
    assert record is not None
    return record


@pytest.fixture
def setup(tmp_path: Path):
    store = make_store(tmp_path)
    job = make_job(store, must=("Java", "SQL", "Go"))
    intake = add_candidate(
        store,
        tmp_path,
        name="Alice Candidate",
        filename="alice.pdf",
        email="alice@example.com",
        phone="9876543210",
    )
    add_screening(
        store, intake, job, must="Java", nice="Docker", final=80.5
    )
    return store, job, intake


def test_rankings_return_candidate_with_score_components(setup) -> None:
    store, job, intake = setup

    rows = RankingService.from_store(store).rankings(job.id)

    assert len(rows) == 1
    row = rows[0]
    assert row.candidate.id == intake.candidate.id
    assert row.candidate.email == "alice@example.com"
    assert row.candidate.phone == "9876543210"
    assert row.candidate.review_status is ReviewStatus.NEEDS_REVIEW
    assert row.screening.final_score == pytest.approx(80.5)
    assert row.screening.keyword_score == pytest.approx(85.0)
    assert row.screening.llm_score == 70
    assert row.job.id == job.id
    assert row.resume_file.id == intake.file.id
    assert row.matched_must_have == ["Java"]
    assert row.missing_must_have == ["SQL", "Go"]
    assert row.matched_nice_to_have == ["Docker"]


def test_rankings_are_never_auto_rejected(setup) -> None:
    store, job, _ = setup

    RankingService.from_store(store).rankings(job.id)

    assert (
        store.candidates.get(store.candidates.list()[0].id).review_status
        is ReviewStatus.NEEDS_REVIEW
    )


def test_profile_retrieves_the_screening_for_the_selected_job(
    tmp_path: Path,
) -> None:
    store = make_store(tmp_path)
    job_a = make_job(store, title="Backend Engineer")
    job_b = make_job(store, title="Data Engineer")
    intake = add_candidate(
        store,
        tmp_path,
        name="Alice Candidate",
        filename="alice.pdf",
        email="alice@example.com",
    )
    add_screening(store, intake, job_a, final=61.0, reason="Role A")
    add_screening(store, intake, job_b, final=92.0, reason="Role B")
    service = RankingService.from_store(store)

    profile = service.profile(intake.candidate.id, job_b.id)

    assert profile is not None
    assert profile.job.id == job_b.id
    assert profile.screening.reason == "Role B"
    assert profile.screening.final_score == pytest.approx(92.0)
    assert service.profile(intake.candidate.id, 9999) is None
    assert service.profile(9999, job_a.id) is None


def test_status_update_persists_without_changing_ai_scores(setup) -> None:
    store, job, intake = setup
    service = RankingService.from_store(store)
    before = service.profile(intake.candidate.id, job.id)
    assert before is not None

    updated = service.update_status(
        intake.candidate.id, ReviewStatus.SHORTLISTED
    )

    assert updated is not None
    assert updated.review_status is ReviewStatus.SHORTLISTED
    after = service.profile(intake.candidate.id, job.id)
    assert after is not None
    assert after.candidate.review_status is ReviewStatus.SHORTLISTED
    assert after.screening.model_dump() == before.screening.model_dump()
    row = service.rankings(job.id)[0]
    assert row.candidate.review_status is ReviewStatus.SHORTLISTED
    assert row.screening.final_score == pytest.approx(80.5)


def test_status_update_accepts_a_plain_string(setup) -> None:
    store, job, intake = setup
    service = RankingService.from_store(store)

    updated = service.update_status(intake.candidate.id, "On Hold")

    assert updated is not None
    assert updated.review_status is ReviewStatus.ON_HOLD


def test_notes_update_persists_and_leaves_scores_alone(setup) -> None:
    store, job, intake = setup
    service = RankingService.from_store(store)
    before = service.profile(intake.candidate.id, job.id)
    assert before is not None

    updated = service.update_notes(intake.candidate.id, "Strong SQL, call Monday")

    assert updated is not None and updated.notes == "Strong SQL, call Monday"
    after = service.profile(intake.candidate.id, job.id)
    assert after is not None
    assert after.candidate.notes == "Strong SQL, call Monday"
    assert after.screening.model_dump() == before.screening.model_dump()


def test_filters_cover_search_status_and_score_range(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    job = make_job(store)
    alice = add_candidate(
        store, tmp_path, name="Alice", filename="a.pdf", email="alice@example.com"
    )
    bob = add_candidate(
        store, tmp_path, name="Bob", filename="b.pdf", email="bob@example.com"
    )
    carol = add_candidate(
        store,
        tmp_path,
        name="Carol",
        filename="c.pdf",
        email="carol@example.com",
    )
    add_screening(store, alice, job, final=90.0, experience=5.0)
    add_screening(store, bob, job, final=50.0, experience=1.0)
    add_screening(store, carol, job, final=70.0, experience=3.0)
    store.candidates.update_review(alice.candidate.id, ReviewStatus.SHORTLISTED)
    store.candidates.update_review(carol.candidate.id, ReviewStatus.REJECTED)
    service = RankingService.from_store(store)
    rows = service.rankings(job.id)

    assert [
        row.candidate.name
        for row in service.filter_rankings(rows, search="ali")
    ] == ["Alice"]
    assert [
        row.candidate.name
        for row in service.filter_rankings(rows, search="BOB@example")
    ] == ["Bob"]
    assert [
        row.candidate.name
        for row in service.filter_rankings(
            rows, statuses=[ReviewStatus.SHORTLISTED]
        )
    ] == ["Alice"]
    assert [
        row.candidate.name
        for row in service.filter_rankings(rows, min_score=60, max_score=80)
    ] == ["Carol"]
    assert len(service.filter_rankings(rows)) == 3


def test_sorting_by_score_name_and_experience(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    job = make_job(store)
    entries = (
        ("Alice", "a.pdf", 90.0, 5.0),
        ("Bob", "b.pdf", 50.0, 1.0),
        ("Carol", "c.pdf", 70.0, 3.0),
    )
    for name, filename, score, experience in entries:
        intake = add_candidate(
            store, tmp_path, name=name, filename=filename
        )
        add_screening(
            store, intake, job, final=score, experience=experience
        )
    service = RankingService.from_store(store)
    rows = service.rankings(job.id)

    by_score = service.sort_rankings(rows, sort_by="Final score", descending=True)
    assert [row.candidate.name for row in by_score] == ["Alice", "Carol", "Bob"]

    by_name = service.sort_rankings(
        rows, sort_by="Candidate name", descending=False
    )
    assert [row.candidate.name for row in by_name] == ["Alice", "Bob", "Carol"]

    by_experience = service.sort_rankings(
        rows, sort_by="Experience", descending=False
    )
    assert [row.candidate.name for row in by_experience] == [
        "Bob",
        "Carol",
        "Alice",
    ]


def test_history_state_distinguishes_not_captured_from_not_found(
    tmp_path: Path,
) -> None:
    store = make_store(tmp_path)
    old_job = make_job(store, title="Old screening job")
    new_job = make_job(store, title="New screening job")
    intake = add_candidate(
        store, tmp_path, name="Alice Candidate", filename="alice.pdf"
    )
    add_screening(store, intake, old_job, extracted=False)
    add_screening(store, intake, new_job, extracted=True)
    service = RankingService.from_store(store)

    old_profile = service.profile(intake.candidate.id, old_job.id)
    new_profile = service.profile(intake.candidate.id, new_job.id)

    assert old_profile is not None and new_profile is not None
    assert old_profile.history_state is HistoryState.NOT_CAPTURED
    assert old_profile.employment_history == []
    assert "not captured" in old_profile.experience.explanation.lower()
    assert new_profile.history_state is HistoryState.CAPTURED
    assert new_profile.employment_history == []
    assert "no employment history was found" in (
        new_profile.experience.explanation.lower()
    )


def test_employment_history_and_evidence_roundtrip(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    job = make_job(store)
    intake = add_candidate(
        store, tmp_path, name="Alice Candidate", filename="alice.pdf"
    )
    entry = EmploymentEntry(
        title="Backend Engineer",
        company="Example Corp",
        period="2022 - Present",
        evidence="Backend Engineer at Example Corp (2022 - Present)",
    )
    add_screening(store, intake, job, history=[entry])

    profile = RankingService.from_store(store).profile(
        intake.candidate.id, job.id
    )

    assert profile is not None
    assert profile.history_state is HistoryState.CAPTURED
    assert len(profile.employment_history) == 1
    assert profile.employment_history[0].evidence == entry.evidence
    assert profile.experience.uncertainty == "Lower"


def test_comparison_requires_two_or_three_candidates_from_the_job(
    tmp_path: Path,
) -> None:
    store = make_store(tmp_path)
    job = make_job(store)
    ids = []
    for index, name in enumerate(("Alice", "Bob", "Carol", "Dave")):
        intake = add_candidate(
            store,
            tmp_path,
            name=name,
            filename=f"{name.lower()}.pdf",
            email=f"{name.lower()}@example.com",
        )
        add_screening(store, intake, job)
        ids.append(intake.candidate.id)
    service = RankingService.from_store(store)
    rows = service.rankings(job.id)

    chosen = service.comparison_rows(rows, [ids[2], ids[0], ids[2]])

    assert [row.candidate.id for row in chosen] == [ids[2], ids[0]]
    with pytest.raises(ComparisonError, match="2 or 3"):
        service.comparison_rows(rows, [ids[0]])
    with pytest.raises(ComparisonError, match="2 or 3"):
        service.comparison_rows(rows, ids)
    with pytest.raises(ComparisonError, match="not part"):
        service.comparison_rows(rows, [ids[0], 9999])


def test_name_fallback_and_pdf_availability(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    job = make_job(store)
    fallback = add_candidate(
        store, tmp_path, name="fallback_cv", filename="fallback_cv.pdf"
    )
    named = add_candidate(
        store,
        tmp_path,
        name="Alice Candidate",
        filename="named.pdf",
        email="alice@example.com",
    )
    add_screening(store, fallback, job)
    add_screening(store, named, job)
    service = RankingService.from_store(store)

    fallback_profile = service.profile(fallback.candidate.id, job.id)
    named_profile = service.profile(named.candidate.id, job.id)

    assert fallback_profile is not None and named_profile is not None
    assert fallback_profile.name_is_fallback is True
    assert named_profile.name_is_fallback is False
    assert fallback_profile.pdf_available is True

    store.storage.remove(fallback.file.stored_path)
    stored = service.profile(fallback.candidate.id, job.id)
    assert stored is not None
    assert stored.pdf_available is False
