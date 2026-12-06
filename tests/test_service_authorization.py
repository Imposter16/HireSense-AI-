"""Service-boundary ownership checks using synthetic records only."""

from __future__ import annotations

from pathlib import Path

import pytest

from hiresense import auth
from hiresense.schemas.candidate import ScreeningResult
from hiresense.schemas.job import JDKeywords
from hiresense.schemas.records import DuplicateDecision, JobRecord
from hiresense.services.ranking_service import RankingService
from hiresense.services.screening_workspace import (
    ScreeningFile,
    ScreeningWorkspace,
)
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


def _job(store: HireSenseStore, title: str) -> JobRecord:
    return store.jobs.create(
        JDKeywords(
            job_title=title,
            must_have_skills=["Python"],
            nice_to_have_skills=[],
            min_experience_years=0,
        ),
        "Fictional test description.",
    )


def _result() -> ScreeningResult:
    return ScreeningResult(
        file="synthetic.pdf",
        name="Fictional Candidate",
        email="fictional@example.invalid",
        phone="5550100",
        experience_years=1,
        keyword_score=70,
        llm_score=70,
        final_score=70,
        matched_must_have="Python",
        matched_nice_to_have="",
        reason="Synthetic result.",
    )


def test_screening_rejects_foreign_job_before_reading_upload_or_building_provider(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store_a = _store("service-user-a", tmp_path / "shared-root")
    store_b = _store("service-user-b", tmp_path / "shared-root")
    foreign_job = _job(store_a, "Foreign synthetic role")

    class UnreadableUpload:
        name = "synthetic.pdf"

        def getvalue(self) -> bytes:
            pytest.fail("foreign job must be rejected before upload access")

    workspace = ScreeningWorkspace(store_b)
    with pytest.raises(PermissionError, match="job"):
        workspace.prepare([UnreadableUpload()], job_id=foreign_job.id)

    item = ScreeningFile(
        filename="synthetic.pdf",
        size_bytes=20,
        data=b"%PDF-1.4 synthetic bytes",
    )

    def provider_must_not_be_built(*args, **kwargs):
        pytest.fail("foreign job must be rejected before provider setup")

    monkeypatch.setattr(
        "hiresense.services.screening_workspace.build_provider",
        provider_must_not_be_built,
    )
    with pytest.raises(PermissionError, match="job"):
        workspace.screen([item], foreign_job)

    assert store_b.candidates.count() == 0
    assert store_b.screenings.count() == 0
    assert store_b.storage.count() == 0


def test_record_screening_rejects_foreign_job_before_storage_or_row_writes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store_a = _store("record-user-a", tmp_path / "shared-root")
    store_b = _store("record-user-b", tmp_path / "shared-root")
    foreign_job = _job(store_a, "Foreign synthetic role")
    source = tmp_path / "synthetic.pdf"
    source.write_bytes(b"%PDF-1.4 synthetic test bytes")

    monkeypatch.setattr(
        store_b.storage,
        "store",
        lambda *args, **kwargs: pytest.fail(
            "foreign job must be rejected before file storage"
        ),
    )
    with pytest.raises(PermissionError, match="job"):
        store_b.record_screening(
            job_id=foreign_job.id,
            original_filename="synthetic.pdf",
            result=_result(),
            pdf_path=source,
        )

    assert store_b.candidates.count() == 0
    assert store_b.files.all_stored_paths() == []
    assert store_b.screenings.count() == 0


def test_record_screening_rejects_foreign_stored_file_before_candidate_write(
    tmp_path: Path,
) -> None:
    root = tmp_path / "shared-root"
    store_a = _store("stored-user-a", root)
    store_b = _store("stored-user-b", root)
    own_job = _job(store_b, "Own synthetic role")
    foreign_stored = store_a.storage.store_bytes(
        b"%PDF-1.4 synthetic bytes", filename="synthetic.pdf"
    )

    with pytest.raises(PermissionError, match="resume file"):
        store_b.record_screening(
            job_id=own_job.id,
            original_filename="synthetic.pdf",
            result=_result(),
            stored_resume=foreign_stored,
        )

    assert store_b.candidates.count() == 0
    assert store_b.files.all_stored_paths() == []
    assert store_b.screenings.count() == 0


def test_duplicate_operations_reject_foreign_candidate_objects_and_ids(
    tmp_path: Path,
) -> None:
    store_a = _store("duplicate-user-a", tmp_path / "shared-root")
    store_b = _store("duplicate-user-b", tmp_path / "shared-root")
    candidate = store_a.candidates.create(
        "Fictional Candidate", "fictional@example.invalid", "5550100"
    )

    with pytest.raises(PermissionError, match="candidate"):
        store_b.duplicates.report(candidate)
    with pytest.raises(PermissionError, match="Both candidates"):
        store_b.decide_duplicate(
            candidate.id, candidate.id + 1, DuplicateDecision.IGNORED
        )


def test_resume_download_requires_workspace_owned_file_record(
    tmp_path: Path,
) -> None:
    root = tmp_path / "shared-root"
    store_a = _store("download-user-a", root)
    store_b = _store("download-user-b", root)
    intake = store_a.add_candidate_from_pdf(
        name="Fictional Candidate",
        email="fictional@example.invalid",
        phone="5550100",
        pdf_path=_write_synthetic_pdf(tmp_path),
        page_count=1,
    )

    ranking = RankingService.from_store(store_b)
    with pytest.raises(PermissionError, match="resume file"):
        ranking.read_resume_bytes(intake.file)


def _write_synthetic_pdf(tmp_path: Path) -> Path:
    path = tmp_path / "download-synthetic.pdf"
    path.write_bytes(b"%PDF-1.4 synthetic bytes")
    return path
