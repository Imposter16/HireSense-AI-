"""Workspace-scoped screening CSV export tests using synthetic records."""

from __future__ import annotations

import csv
from pathlib import Path

import pytest

from hiresense import auth
from hiresense.schemas.candidate import ScreeningResult
from hiresense.schemas.job import JDKeywords
from hiresense.services.export_service import CSV_FIELDS, export_results_csv
from hiresense.store import HireSenseStore


def _store(subject: str, root: Path) -> HireSenseStore:
    identity = auth._identity_from_claims(
        {
            "iss": auth.GOOGLE_CANONICAL_ISSUER,
            "sub": subject,
            "email_verified": True,
        },
        logged_in=True,
    )
    assert identity is not None
    return HireSenseStore.for_identity(identity, data_root=root)


def _persisted_screening(
    store: HireSenseStore,
) -> tuple[int, ScreeningResult]:
    job = store.jobs.create(
        JDKeywords(
            job_title="Fictional Test Role",
            must_have_skills=["Python", "SQL"],
            nice_to_have_skills=["Docker"],
            min_experience_years=1,
        ),
        "Synthetic job description.",
    )
    result = ScreeningResult(
        file="synthetic-resume.pdf",
        name="Fictional Candidate",
        phone="5550100",
        email="fictional@example.invalid",
        experience_years=2,
        keyword_score=85,
        llm_score=70,
        final_score=80.5,
        matched_must_have="Python, SQL",
        matched_nice_to_have="Docker",
        reason="Synthetic screening result.",
    )
    stored = store.storage.store_bytes(
        b"%PDF-1.4 synthetic bytes",
        filename=result.file,
    )
    _, screening = store.record_screening(
        job_id=job.id,
        original_filename=result.file,
        result=result,
        stored_resume=stored,
        page_count=1,
    )
    return screening.id, result


def test_empty_results_write_header_only(tmp_path: Path) -> None:
    store = _store("empty-export-user", tmp_path / "data")
    output = tmp_path / "empty.csv"

    export_results_csv([], output, store=store)

    with output.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.reader(handle))
    assert rows == [list(CSV_FIELDS)]


def test_workspace_export_reloads_canonical_screening_rows(
    tmp_path: Path,
) -> None:
    store = _store("export-owner", tmp_path / "data")
    screening_id, _ = _persisted_screening(store)
    output = tmp_path / "results.csv"

    export_results_csv([screening_id], output, store=store)

    with output.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        rows = list(reader)
    assert reader.fieldnames == list(CSV_FIELDS)
    assert len(rows) == 1
    assert rows[0]["name"] == "Fictional Candidate"
    assert rows[0]["email"] == "fictional@example.invalid"
    assert rows[0]["final_score"] == "80.5"


def test_user_b_cannot_export_user_a_transient_result_ids(
    tmp_path: Path,
) -> None:
    root = tmp_path / "shared-root"
    user_a = _store("export-user-a", root)
    user_b = _store("export-user-b", root)
    screening_id, _ = _persisted_screening(user_a)
    output = tmp_path / "user-b.csv"

    with pytest.raises(PermissionError, match="workspace"):
        export_results_csv([screening_id], output, store=user_b)

    assert not output.exists()

    user_a_output = tmp_path / "user-a.csv"
    export_results_csv([screening_id], user_a_output, store=user_a)
    assert "fictional@example.invalid" in user_a_output.read_text(
        encoding="utf-8"
    )


def test_unowned_raw_result_objects_are_rejected_before_csv_creation(
    tmp_path: Path,
) -> None:
    store = _store("raw-export-user", tmp_path / "data")
    output = tmp_path / "raw.csv"
    raw_result = ScreeningResult(
        file="synthetic.pdf",
        name="Fictional Candidate",
        phone="5550100",
        email="fictional@example.invalid",
        experience_years=1,
        keyword_score=70,
        llm_score=70,
        final_score=70,
        matched_must_have="Python",
        matched_nice_to_have="",
        reason="Synthetic.",
    )

    with pytest.raises(PermissionError, match="screening ID"):
        export_results_csv([raw_result], output, store=store)  # type: ignore[list-item]

    assert not output.exists()
