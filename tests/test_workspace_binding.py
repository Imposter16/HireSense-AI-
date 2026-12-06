"""Regression tests for explicit workspace binding.

These tests prove a store or local file backend cannot silently adopt the
workspace of whatever directory it is pointed at, and that correctly bound
stores keep their existing upload and read behaviour.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from hiresense import auth
from hiresense.config import StorageConfigurationError
from hiresense.db import Database
from hiresense.schemas.job import JDKeywords
from hiresense.services.storage_service import ResumeStorage
from hiresense.store import HireSenseStore
from pdf_factory import make_text_pdf


def verified_identity(subject: str) -> auth.WorkspaceIdentity:
    identity = auth._identity_from_claims(
        {
            "iss": "https://accounts.google.com",
            "sub": subject,
            "email": f"{subject}@example.invalid",
            "email_verified": True,
        },
        logged_in=True,
    )
    assert identity is not None
    return identity


def test_direct_store_construction_requires_workspace_id(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="workspace identity"):
        HireSenseStore()

    with pytest.raises(ValueError, match="workspace identity"):
        HireSenseStore(tmp_path / "data")

    with pytest.raises(ValueError, match="workspace identity"):
        HireSenseStore(tmp_path / "data", workspace_id="   ")


def test_explicit_workspace_id_binds_store_database_and_storage(
    tmp_path: Path,
) -> None:
    store = HireSenseStore(tmp_path / "data", workspace_id="b" * 64)

    assert store.workspace_id == "b" * 64
    assert store.database.workspace_id == "b" * 64
    assert store.storage.workspace_id == "b" * 64
    assert store.storage.data_dir == (tmp_path / "data").resolve()
    assert store.database_path is not None and store.database_path.is_file()


def test_for_identity_derives_workspace_from_identity(tmp_path: Path) -> None:
    identity = verified_identity("binding-identity-user")
    store = HireSenseStore.for_identity(identity, data_root=tmp_path / "root")

    assert store.workspace_id == identity.identity_key
    assert store.database.workspace_id == identity.identity_key
    assert store.storage.workspace_id == identity.identity_key
    assert store.data_dir is not None
    assert store.data_dir.name == identity.identity_key
    assert store.data_dir.is_relative_to((tmp_path / "root").resolve())


def test_two_identities_sharing_a_data_root_get_separate_workspaces(
    tmp_path: Path,
) -> None:
    root = tmp_path / "shared-root"
    store_a = HireSenseStore.for_identity(
        verified_identity("shared-root-a"), data_root=root
    )
    store_b = HireSenseStore.for_identity(
        verified_identity("shared-root-b"), data_root=root
    )

    assert store_a.workspace_id != store_b.workspace_id
    assert store_a.data_dir != store_b.data_dir
    assert store_a.storage.workspace_id != store_b.storage.workspace_id

    job = store_a.jobs.create(
        JDKeywords(
            job_title="Synthetic isolation job",
            must_have_skills=[],
            nice_to_have_skills=[],
            min_experience_years=0,
        ),
        "Fictional job used to prove workspace separation.",
    )
    assert store_b.jobs.get(job.id) is None
    assert store_b.jobs.list() == []


def test_direct_store_cannot_reuse_a_data_dir_for_another_workspace(
    tmp_path: Path,
) -> None:
    data_dir = tmp_path / "data"
    HireSenseStore(data_dir, workspace_id="a" * 64)

    with pytest.raises(StorageConfigurationError, match="owner"):
        HireSenseStore(data_dir, workspace_id="c" * 64)


def test_resume_storage_requires_workspace_id(tmp_path: Path) -> None:
    with pytest.raises(StorageConfigurationError, match="workspace"):
        ResumeStorage(tmp_path)

    with pytest.raises(StorageConfigurationError, match="workspace"):
        ResumeStorage(tmp_path, workspace_id="")

    with pytest.raises(StorageConfigurationError, match="workspace"):
        ResumeStorage(tmp_path, workspace_id="  ")


def test_store_rejects_local_storage_for_a_different_workspace(
    tmp_path: Path,
) -> None:
    database = Database(tmp_path / "db" / "hiresense.db", "a" * 64)
    database.initialize()
    foreign_storage = ResumeStorage(
        tmp_path / "foreign-uploads", workspace_id="b" * 64
    )

    with pytest.raises(StorageConfigurationError, match="file store"):
        HireSenseStore(
            tmp_path / "db",
            workspace_id="a" * 64,
            database=database,
            storage=foreign_storage,
        )


def test_local_upload_and_read_still_work(tmp_path: Path) -> None:
    store = HireSenseStore(tmp_path / "data", workspace_id="d" * 64)
    pdf = make_text_pdf(
        "Fictional Candidate fictional@example.invalid Python synthetic "
        "resume content for the workspace binding regression test."
    )
    pdf_path = tmp_path / "synthetic-resume.pdf"
    pdf_path.write_bytes(pdf)

    intake = store.add_candidate_from_pdf(
        name="Fictional Candidate",
        email="fictional@example.invalid",
        phone="5550000000",
        pdf_path=pdf_path,
    )

    assert intake.file.stored_path.startswith("uploads/")
    assert store.storage.read_bytes(intake.file.stored_path) == pdf
    assert store.files.get(intake.file.id) is not None
    assert store.storage.exists(intake.file.stored_path)
    assert (store.data_dir / "uploads").is_dir()
