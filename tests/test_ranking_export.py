"""Tests for the candidate CSV export. Synthetic data only."""

from __future__ import annotations

import csv
from pathlib import Path

import pytest

from hiresense.schemas.candidate import EmploymentEntry, ScreeningResult
from hiresense.schemas.job import JDKeywords
from hiresense.schemas.records import (
    CandidateRecord,
    JobRecord,
    ResumeFileRecord,
    ReviewStatus,
    ScreeningRecord,
)
from hiresense.services.export_service import (
    RANKING_CSV_FIELDS,
    export_rankings_csv,
    rankings_csv_text,
)
from hiresense.services.ranking_service import CandidateRanking, RankingService
from hiresense.store import HireSenseStore

NOW = "2026-12-05T10:00:00+00:00"


def make_ranking(
    *,
    candidate_id: int = 1,
    name: str = "Jane Doe",
    email: str = "jane@example.com",
    phone: str = "9876543210",
    status: ReviewStatus = ReviewStatus.NEEDS_REVIEW,
    experience: float = 3.0,
    keyword: float = 75.0,
    llm: int = 80,
    final: float = 76.5,
    matched: list[str] | None = None,
    missing: list[str] | None = None,
    reason: str = "Relevant backend experience.",
) -> CandidateRanking:
    candidate = CandidateRecord(
        id=candidate_id,
        name=name,
        email=email,
        phone=phone,
        review_status=status,
        notes="Private HR note, not exported.",
        created_at=NOW,
        updated_at=NOW,
    )
    job = JobRecord(
        id=1,
        title="Backend Engineer",
        description="Build backend services.",
        must_have_skills=["Java", "SQL", "Go"],
        nice_to_have_skills=["Docker"],
        min_experience_years=1,
        created_at=NOW,
    )
    resume_file = ResumeFileRecord(
        id=candidate_id,
        candidate_id=candidate_id,
        original_filename="jane.pdf",
        stored_path=f"uploads/{candidate_id}.pdf",
        sha256="abc123",
        size_bytes=1000,
        page_count=1,
        created_at=NOW,
    )
    screening = ScreeningRecord(
        id=candidate_id,
        job_id=job.id,
        candidate_id=candidate_id,
        resume_file_id=resume_file.id,
        experience_years=experience,
        keyword_score=keyword,
        llm_score=llm,
        final_score=final,
        matched_must_have=list(matched or ["Java"]),
        matched_nice_to_have=["Docker"],
        reason=reason,
        employment_history=[
            EmploymentEntry(
                title="Backend Engineer",
                company="Example Corp",
                period="2022 - Present",
                evidence="Backend Engineer at Example Corp",
            )
        ],
        employment_history_extracted=True,
        created_at=NOW,
    )
    return CandidateRanking(
        candidate=candidate,
        screening=screening,
        job=job,
        resume_file=resume_file,
        matched_must_have=list(matched or ["Java"]),
        missing_must_have=list(missing or ["SQL", "Go"]),
        matched_nice_to_have=["Docker"],
    )


def make_store_and_ranking(
    tmp_path: Path, row: CandidateRanking
) -> tuple[HireSenseStore, CandidateRanking]:
    store = HireSenseStore(
        tmp_path / "workspace",
        workspace_id="c" * 64,
    )
    job = store.jobs.create(
        JDKeywords(
            job_title=row.job.title,
            must_have_skills=row.job.must_have_skills,
            nice_to_have_skills=row.job.nice_to_have_skills,
            min_experience_years=row.job.min_experience_years,
        ),
        row.job.description,
    )
    candidate = store.candidates.create(
        row.candidate.name, row.candidate.email, row.candidate.phone
    )
    store.candidates.update_review(
        candidate.id,
        row.candidate.review_status,
        notes=row.candidate.notes,
    )
    resume_file = store.files.create_or_get(
        candidate.id,
        original_filename=row.resume_file.original_filename,
        stored_path=f"uploads/{'d' * 64}.pdf",
        sha256="d" * 64,
        size_bytes=row.resume_file.size_bytes,
        page_count=row.resume_file.page_count,
    )
    result = ScreeningResult(
        file=row.resume_file.original_filename,
        name=row.candidate.name,
        phone=row.candidate.phone,
        email=row.candidate.email,
        experience_years=row.screening.experience_years,
        keyword_score=row.screening.keyword_score,
        llm_score=row.screening.llm_score,
        final_score=row.screening.final_score,
        matched_must_have=", ".join(row.screening.matched_must_have),
        matched_nice_to_have=", ".join(
            row.screening.matched_nice_to_have
        ),
        reason=row.screening.reason,
        employment_history=row.screening.employment_history,
    )
    store.screenings.save(
        job_id=job.id,
        candidate_id=candidate.id,
        resume_file_id=resume_file.id,
        result=result,
    )
    return store, RankingService.from_store(store).rankings(job.id)[0]


def test_ranking_csv_has_expected_columns_and_values(tmp_path: Path) -> None:
    output = tmp_path / "candidates.csv"
    store, row = make_store_and_ranking(tmp_path, make_ranking())

    export_rankings_csv([row], output, store=store)

    with output.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        rows = list(reader)

    assert reader.fieldnames == list(RANKING_CSV_FIELDS)
    assert list(rows[0]) == list(RANKING_CSV_FIELDS)
    assert rows[0]["candidate_name"] == "Jane Doe"
    assert rows[0]["email"] == "jane@example.com"
    assert rows[0]["phone"] == "9876543210"
    assert rows[0]["experience_years"] == "3.0"
    assert rows[0]["keyword_score"] == "75.0"
    assert rows[0]["llm_score"] == "80"
    assert rows[0]["final_score"] == "76.5"
    assert rows[0]["matched_skills"] == "Java"
    assert rows[0]["missing_skills"] == "SQL, Go"
    assert rows[0]["review_status"] == "Needs Review"
    assert rows[0]["explanation"] == "Relevant backend experience."


def test_csv_excludes_notes_and_resume_internals(tmp_path: Path) -> None:
    store, row = make_store_and_ranking(tmp_path, make_ranking())
    text = rankings_csv_text([row], store=store)

    assert "Private HR note" not in text
    assert "uploads/" not in text
    assert "abc123" not in text
    assert "Backend Engineer at Example Corp" not in text


def test_ranking_csv_is_utf8_without_a_bom(tmp_path: Path) -> None:
    output = tmp_path / "candidates.csv"
    store, row = make_store_and_ranking(
        tmp_path,
        make_ranking(
            name="José Núñez",
            reason="Experiencia sólida — buen ajuste al puesto.",
        ),
    )

    export_rankings_csv([row], output, store=store)

    raw = output.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf")
    decoded = raw.decode("utf-8")
    assert "José Núñez" in decoded
    assert "Experiencia sólida — buen ajuste al puesto." in decoded


def test_special_characters_do_not_corrupt_the_csv(tmp_path: Path) -> None:
    output = tmp_path / "candidates.csv"
    reason = 'Strong "SQL" skills,\nand Docker experience.'
    store, row = make_store_and_ranking(
        tmp_path,
        make_ranking(
            name='Doe, Jane "JJ"',
            reason=reason,
            matched=["Java", "REST API, v2"],
            missing=["Go"],
        ),
    )

    export_rankings_csv([row], output, store=store)

    with output.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))

    assert len(rows) == 1
    assert rows[0]["candidate_name"] == 'Doe, Jane "JJ"'
    assert rows[0]["explanation"] == reason
    assert rows[0]["matched_skills"] == "Java, REST API, v2"


def test_empty_export_writes_only_the_header(tmp_path: Path) -> None:
    output = tmp_path / "candidates.csv"
    store, _ = make_store_and_ranking(tmp_path, make_ranking())

    export_rankings_csv([], output, store=store)

    rows = list(csv.reader(output.open(encoding="utf-8", newline="")))
    assert rows == [list(RANKING_CSV_FIELDS)]


def test_export_replaces_an_existing_file_atomically(tmp_path: Path) -> None:
    output = tmp_path / "candidates.csv"
    output.write_text("stale", encoding="utf-8")
    store, row = make_store_and_ranking(tmp_path, make_ranking())

    export_rankings_csv([row], output, store=store)

    assert output.read_text(encoding="utf-8").startswith("candidate_name,")
    assert not output.with_name(output.name + ".tmp").exists()


def test_cross_workspace_rows_are_denied_before_csv_file_creation(
    tmp_path: Path,
) -> None:
    _, owner_row = make_store_and_ranking(
        tmp_path / "owner", make_ranking()
    )
    other_store = HireSenseStore(
        tmp_path / "other" / "workspace",
        workspace_id="e" * 64,
    )
    output = tmp_path / "cross-tenant.csv"

    with pytest.raises(PermissionError, match="workspace"):
        export_rankings_csv([owner_row], output, store=other_store)

    assert not output.exists()
