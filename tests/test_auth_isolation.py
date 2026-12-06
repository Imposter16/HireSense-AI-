"""OIDC identity and tenant isolation tests using synthetic local data."""

from __future__ import annotations

import hashlib
import io
from pathlib import Path
import sys
import types

import pytest

from hiresense import auth, config
from hiresense.config import ManagedStorageConfig, StorageConfigurationError
from hiresense.db import PostgresDatabase
from hiresense.schemas.candidate import ScreeningResult
from hiresense.schemas.job import JDKeywords
from hiresense.services.export_service import rankings_csv_text
from hiresense.services.ranking_service import RankingService
from hiresense.services.storage_service import S3ResumeStorage, StorageError
from hiresense.store import HireSenseStore
from pdf_factory import make_text_pdf


def verified_identity(subject: str, email: str = "demo@gmail.com"):
    identity = auth._identity_from_claims(
        {
            "iss": "https://accounts.google.com",
            "sub": subject,
            "email": email,
            "email_verified": True,
        },
        logged_in=True,
    )
    assert identity is not None
    return identity


def test_google_identity_uses_verified_issuer_and_subject_only() -> None:
    first = verified_identity("google-subject-1", "one@gmail.com")
    changed_email = verified_identity("google-subject-1", "different@gmail.com")
    second = verified_identity("google-subject-2")

    assert first.identity_key == changed_email.identity_key
    assert first.identity_key != second.identity_key
    assert first.identity_key == hashlib.sha256(
        f"{auth.GOOGLE_CANONICAL_ISSUER}\0google-subject-1".encode()
    ).hexdigest()


def test_streamlit_google_gmail_claims_are_accepted_without_hd(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class AuthenticatedUser(dict):
        is_logged_in = True

    module = types.ModuleType("streamlit")
    module.user = AuthenticatedUser(
        {
            "iss": "accounts.google.com",
            "sub": "gmail-subject",
            "email": "fictional@gmail.com",
            "email_verified": True,
        }
    )
    module.secrets = {
        "auth": {
            "client_id": "synthetic-client-id",
            "client_secret": "synthetic-client-secret",
            "redirect_uri": "https://app.invalid/oauth2callback",
            "cookie_secret": "synthetic-cookie-secret",
            "server_metadata_url": (
                "https://accounts.google.com/.well-known/openid-configuration"
            ),
        }
    }
    monkeypatch.setitem(sys.modules, "streamlit", module)

    identity = auth.current_identity()

    assert identity is not None
    assert identity.issuer == auth.GOOGLE_CANONICAL_ISSUER
    assert identity.subject == "gmail-subject"
    assert auth.oidc_configuration_ready()


def test_google_auth_configuration_requires_standard_oidc_keys(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = types.ModuleType("streamlit")
    module.secrets = {"auth": {"client_id": "synthetic-client-id"}}
    monkeypatch.setitem(sys.modules, "streamlit", module)

    assert not auth.oidc_configuration_ready()


@pytest.mark.parametrize(
    "claims,logged_in",
    [
        ({"iss": "https://accounts.google.com", "sub": "u", "email_verified": False}, True),
        ({"iss": "https://example.com", "sub": "u", "email_verified": True}, True),
        ({"iss": "https://accounts.google.com", "sub": "", "email_verified": True}, True),
        ({"iss": "https://accounts.google.com", "email_verified": True}, True),
        ({"iss": "https://accounts.google.com", "sub": "u", "email_verified": True}, False),
        ({"iss": "https://accounts.google.com", "sub": "u", "email_verified": "true"}, True),
    ],
)
def test_invalid_or_unauthenticated_claims_are_denied(claims, logged_in) -> None:
    assert auth._identity_from_claims(claims, logged_in=logged_in) is None


def test_session_state_is_cleared_when_identity_changes() -> None:
    state = {
        "_hiresense_identity_key": "user-a",
        "candidate_view": 42,
        "screening_files": ["synthetic-pdf-bytes"],
        "screening_api_key": "synthetic-api-key",
    }

    auth.bind_session_identity(state, "user-b")

    assert state == {"_hiresense_identity_key": "user-b"}


def test_managed_storage_is_the_default_and_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("HIRESENSE_STORAGE_MODE", raising=False)
    monkeypatch.delenv("HIRESENSE_LOCAL_DEV", raising=False)
    monkeypatch.setenv("HIRESENSE_MANAGED_HR_ENABLED", "true")
    monkeypatch.setattr(
        config,
        "managed_storage_config",
        lambda: (_ for _ in ()).throw(
            StorageConfigurationError("Managed storage is not configured.")
        ),
    )
    assert config.storage_mode() == "managed"

    with pytest.raises(StorageConfigurationError, match="not configured"):
        HireSenseStore.for_identity(verified_identity("managed-user"), data_root=tmp_path)

    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("mode", ["sqlite-dev", "sqlite-test"])
def test_hosted_sqlite_modes_are_rejected_at_store_boundary(
    mode: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("HIRESENSE_LOCAL_DEV", raising=False)
    monkeypatch.setenv("HIRESENSE_STORAGE_MODE", mode)
    identity = verified_identity(f"hosted-{mode}")

    with pytest.raises(StorageConfigurationError, match="hosted"):
        HireSenseStore.for_identity(identity, data_root=tmp_path / "identity")
    with pytest.raises(StorageConfigurationError, match="hosted"):
        HireSenseStore(
            data_dir=tmp_path / "direct",
            workspace_id="a" * 64,
        )

    assert list(tmp_path.iterdir()) == []


def test_managed_hr_workflows_are_disabled_without_explicit_opt_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HIRESENSE_STORAGE_MODE", "managed")
    monkeypatch.delenv("HIRESENSE_MANAGED_HR_ENABLED", raising=False)
    monkeypatch.setattr(
        config,
        "managed_storage_config",
        lambda: pytest.fail("managed providers must not be initialized"),
    )

    assert not config.managed_hr_workflows_enabled()
    with pytest.raises(StorageConfigurationError, match="disabled"):
        HireSenseStore.for_identity(
            verified_identity("managed-demo-user"), data_root=tmp_path
        )
    assert list(tmp_path.iterdir()) == []


def test_local_sqlite_mode_needs_no_managed_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from hiresense.db import Database
    from hiresense.services.storage_service import ResumeStorage

    monkeypatch.setenv("HIRESENSE_STORAGE_MODE", "sqlite-dev")
    monkeypatch.setenv("HIRESENSE_LOCAL_DEV", "1")
    monkeypatch.setenv("HIRESENSE_DATA_DIR", str(tmp_path / "local-data"))
    monkeypatch.delenv("HIRESENSE_MANAGED_HR_ENABLED", raising=False)
    monkeypatch.setattr(
        config,
        "managed_storage_config",
        lambda: pytest.fail("local development must not require managed config"),
    )

    store = HireSenseStore.for_identity(
        verified_identity("local-dev-user")
    )

    assert isinstance(store.database, Database)
    assert isinstance(store.storage, ResumeStorage)
    assert store.database_path == store.data_dir / "hiresense.db"
    assert store.data_dir.is_relative_to(tmp_path / "local-data")


@pytest.mark.parametrize(
    ("provided_settings", "message"),
    [
        ({}, "Managed storage is not configured"),
        (
            {
                "HIRESENSE_DATABASE_URL": "postgresql://db.invalid",
                "HIRESENSE_S3_ENDPOINT_URL": "https://objects.invalid",
                "HIRESENSE_S3_BUCKET": "synthetic-bucket",
                "HIRESENSE_S3_REGION": "synthetic-region",
                "HIRESENSE_S3_ACCESS_KEY_ID": "synthetic-access",
                "HIRESENSE_S3_SECRET_ACCESS_KEY": "synthetic-secret",
            },
            "database name",
        ),
        (
            {
                "HIRESENSE_DATABASE_URL": (
                    "postgresql://test:test@db.invalid/hiresense"
                ),
                "HIRESENSE_S3_ENDPOINT_URL": (
                    "https://objects.invalid:not-a-port"
                ),
                "HIRESENSE_S3_BUCKET": "synthetic-bucket",
                "HIRESENSE_S3_REGION": "synthetic-region",
                "HIRESENSE_S3_ACCESS_KEY_ID": "synthetic-access",
                "HIRESENSE_S3_SECRET_ACCESS_KEY": "synthetic-secret",
            },
            "Managed storage URLs are invalid",
        ),
    ],
)
def test_enabled_managed_hr_rejects_missing_or_malformed_config(
    provided_settings: dict[str, str],
    message: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = types.ModuleType("streamlit")
    module.secrets = {}
    monkeypatch.setitem(sys.modules, "streamlit", module)
    monkeypatch.delenv("HIRESENSE_LOCAL_DEV", raising=False)
    monkeypatch.setenv("HIRESENSE_STORAGE_MODE", "managed")
    monkeypatch.setenv("HIRESENSE_MANAGED_HR_ENABLED", "true")
    for name in (
        "HIRESENSE_DATABASE_URL",
        "HIRESENSE_DATABASE_SSLMODE",
        "HIRESENSE_DATABASE_SCHEMA",
        "HIRESENSE_S3_ENDPOINT_URL",
        "HIRESENSE_S3_BUCKET",
        "HIRESENSE_S3_REGION",
        "HIRESENSE_S3_ACCESS_KEY_ID",
        "HIRESENSE_S3_SECRET_ACCESS_KEY",
        "HIRESENSE_S3_SESSION_TOKEN",
    ):
        monkeypatch.delenv(name, raising=False)
    for name, value in provided_settings.items():
        monkeypatch.setenv(name, value)

    with pytest.raises(StorageConfigurationError, match=message):
        HireSenseStore.for_identity(
            verified_identity("managed-invalid-config"),
            data_root=tmp_path / "must-not-be-created",
        )

    assert list(tmp_path.iterdir()) == []


def test_managed_store_keeps_postgres_and_s3_backends(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from hiresense import store as store_module

    identity = verified_identity("managed-store-user")
    settings = ManagedStorageConfig(
        database_url="postgresql://test:test@db.invalid/hiresense",
        database_sslmode="verify-full",
        database_schema="hiresense",
        s3_endpoint_url="https://objects.invalid",
        s3_bucket="private-test-bucket",
        s3_region="test-region",
        s3_access_key_id="synthetic-access-key",
        s3_secret_access_key="synthetic-secret",
    )

    class FakeDatabase:
        def __init__(self, _settings, workspace_id):
            self.workspace_id = workspace_id
            self.initialized = False

        def initialize(self):
            self.initialized = True

    class FakeStorage:
        def __init__(self, _settings, workspace_id):
            self.workspace_id = workspace_id
            self.initialized = False

        def ensure(self):
            self.initialized = True

    monkeypatch.setenv("HIRESENSE_STORAGE_MODE", "managed")
    monkeypatch.setenv("HIRESENSE_MANAGED_HR_ENABLED", "true")
    monkeypatch.setattr(config, "managed_storage_config", lambda: settings)
    monkeypatch.setattr(store_module, "PostgresDatabase", FakeDatabase)
    monkeypatch.setattr(store_module, "S3ResumeStorage", FakeStorage)

    store = HireSenseStore.for_identity(identity, data_root=tmp_path)

    assert store.data_dir is None
    assert isinstance(store.database, FakeDatabase)
    assert isinstance(store.storage, FakeStorage)
    assert store.database.initialized
    assert store.storage.initialized
    assert list(tmp_path.iterdir()) == []


def test_postgres_schema_validation_rejects_permissive_tenant_policies() -> None:
    strict = (
        "(workspace_id = "
        "current_setting('hiresense.workspace_id'::text, true))"
    )
    permissive = (
        "(true OR workspace_id = "
        "current_setting('hiresense.workspace_id'::text, true))"
    )

    assert PostgresDatabase._is_strict_workspace_policy(strict)
    assert not PostgresDatabase._is_strict_workspace_policy(permissive)
    assert not PostgresDatabase._is_strict_workspace_policy(None)
    policy_rows = [
        {
            "tablename": table,
            "policyname": "hiresense_workspace_isolation",
            "permissive": "PERMISSIVE",
            "cmd": "ALL",
            "qual": strict,
            "with_check": strict,
        }
        for table in PostgresDatabase._TABLES
    ]
    assert PostgresDatabase._has_strict_workspace_policies(policy_rows)
    assert not PostgresDatabase._has_strict_workspace_policies(
        [*policy_rows, {**policy_rows[0], "policyname": "allow_all"}]
    )


def test_unauthenticated_cli_is_disabled_in_managed_mode(
    monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    from hiresense import cli

    monkeypatch.setattr(cli, "storage_mode", lambda: "managed")
    monkeypatch.setattr(
        cli,
        "get_settings",
        lambda: pytest.fail("managed CLI must not initialize a provider"),
    )

    assert cli.main(["--test-connection"]) == 1
    assert "Google-authenticated Streamlit workspace" in capsys.readouterr().out


def test_unowned_sqlite_database_is_left_unchanged(
    tmp_path: Path,
) -> None:
    import sqlite3

    from hiresense.db import Database

    path = tmp_path / "legacy.sqlite"
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE legacy_data (value TEXT)")
        connection.execute("INSERT INTO legacy_data VALUES ('preserve-me')")
        connection.execute("PRAGMA user_version = 3")

    with pytest.raises(StorageConfigurationError, match="owner"):
        Database(path, "a" * 64).initialize()

    with sqlite3.connect(path) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 3
        assert connection.execute(
            "SELECT value FROM legacy_data"
        ).fetchone()[0] == "preserve-me"


def test_two_oidc_workspaces_isolate_crud_files_duplicates_and_csv(
    tmp_path: Path,
) -> None:
    identity_a = verified_identity("tenant-a")
    identity_b = verified_identity("tenant-b")
    root = tmp_path / "managed-test-root"
    store_a = HireSenseStore.for_identity(identity_a, data_root=root)
    store_b = HireSenseStore.for_identity(identity_b, data_root=root)

    job = store_a.jobs.create(
        JDKeywords(
            job_title="Synthetic Engineer",
            must_have_skills=["Python"],
            nice_to_have_skills=[],
            min_experience_years=0,
        ),
        "Wholly fictional test job.",
    )
    pdf = make_text_pdf(
        "Fictional Candidate fictional@example.invalid Python synthetic "
        "resume content for an isolated test."
    )
    pdf_path = tmp_path / "synthetic.pdf"
    pdf_path.write_bytes(pdf)
    intake = store_a.add_candidate_from_pdf(
        name="Fictional Candidate",
        email="fictional@example.invalid",
        phone="5550000000",
        pdf_path=pdf_path,
    )
    candidate = intake.candidate
    result = ScreeningResult(
        file="synthetic.pdf",
        name=candidate.name,
        phone=candidate.phone,
        email=candidate.email,
        experience_years=2,
        keyword_score=80,
        llm_score=75,
        final_score=78.5,
        matched_must_have="Python",
        matched_nice_to_have="",
        reason="Synthetic test result.",
    )
    store_a.screenings.save(
        job_id=job.id,
        candidate_id=intake.candidate.id,
        resume_file_id=intake.file.id,
        result=result,
    )

    assert store_a.jobs.get(job.id) == job
    assert store_a.jobs.update(
        job.id,
        title="Updated Synthetic Engineer",
        description="Updated fictional description.",
        must_have_skills=["Python"],
        nice_to_have_skills=[],
        min_experience_years=1,
        location="Test",
        employment_type="Full-time",
    ) is not None
    assert store_a.candidates.get(candidate.id) is not None
    own_updated = store_a.candidates.update_notes(
        candidate.id, "Synthetic note."
    )
    assert own_updated is not None
    assert own_updated.notes == "Synthetic note."
    assert store_a.files.get(intake.file.id) is not None
    assert store_a.files.find_by_sha(intake.file.sha256)
    assert store_a.storage.read_bytes(intake.file.stored_path) == pdf
    assert store_a.screenings.count() == 1
    assert store_a.duplicates.report(
        intake.candidate, sha256=intake.file.sha256
    ).matches == []

    assert store_b.jobs.list() == []
    assert store_b.jobs.get(job.id) is None
    assert store_b.jobs.update(
        job.id,
        title="Unauthorized edit",
        description="Must not persist.",
        must_have_skills=[],
        nice_to_have_skills=[],
        min_experience_years=0,
        location="",
        employment_type="",
    ) is None
    assert store_b.jobs.archive(job.id) is None
    assert not store_b.jobs.delete(job.id)
    assert store_b.candidates.list() == []
    assert store_b.candidates.get(candidate.id) is None
    assert store_b.candidates.find_by_email(candidate.email) == []
    assert store_b.candidates.update_notes(candidate.id, "unauthorized") is None
    assert not store_b.candidates.delete(candidate.id)
    assert store_b.files.get(intake.file.id) is None
    assert store_b.files.find_by_sha(intake.file.sha256) == []
    assert store_b.screenings.list_for_job(job.id) == []
    assert store_b.screenings.count() == 0
    with pytest.raises(PermissionError):
        store_b.duplicates.report(
            intake.candidate, sha256=intake.file.sha256
        )
    with pytest.raises(PermissionError):
        RankingService.from_store(store_b).read_resume_bytes(intake.file)

    assert "Fictional Candidate" not in rankings_csv_text(
        RankingService.from_store(store_b).rankings(job.id), store=store_b
    )
    own_rows = RankingService.from_store(store_a).rankings(job.id)
    assert len(own_rows) == 1
    assert "fictional@example.invalid" in rankings_csv_text(
        own_rows, store=store_a
    )
    assert store_a.candidates.get(candidate.id) is not None
    assert store_a.files.get(intake.file.id) is not None

    assert store_b.jobs.create(
        JDKeywords(
            job_title="Tenant B Synthetic",
            must_have_skills=[],
            nice_to_have_skills=[],
            min_experience_years=0,
        ),
        "Only for tenant B.",
    ).id > 0
    assert len(store_a.jobs.list()) == 1
    assert len(store_b.jobs.list()) == 1
    assert store_a.delete_candidate(candidate.id, confirm=True)
    assert store_a.candidates.get(candidate.id) is None
    assert store_a.files.get(intake.file.id) is None
    assert store_a.delete_job(job.id, confirm=True)
    assert store_a.jobs.get(job.id) is None
    assert len(store_b.jobs.list()) == 1


class FakeS3:
    def __init__(self) -> None:
        self.calls = []
        self.objects = {}

    def head_bucket(self, **kwargs) -> None:
        self.calls.append(("head_bucket", kwargs))

    def put_object(self, **kwargs) -> None:
        self.calls.append(("put_object", kwargs))
        self.objects[kwargs["Key"]] = kwargs["Body"]

    def head_object(self, **kwargs) -> None:
        self.calls.append(("head_object", kwargs))
        if kwargs["Key"] not in self.objects:
            raise FileNotFoundError

    def get_object(self, **kwargs):
        self.calls.append(("get_object", kwargs))
        return {"Body": io.BytesIO(self.objects[kwargs["Key"]])}

    def get_paginator(self, operation):
        assert operation == "list_objects_v2"
        client = self

        class Paginator:
            def paginate(self, *, Bucket, Prefix):
                keys = [key for key in client.objects if key.startswith(Prefix)]
                yield {"Contents": [{"Key": key} for key in keys]}

        return Paginator()

    def delete_object(self, **kwargs) -> None:
        self.calls.append(("delete_object", kwargs))
        self.objects.pop(kwargs["Key"], None)

    def delete_objects(self, **kwargs) -> None:
        for item in kwargs["Delete"]["Objects"]:
            self.objects.pop(item["Key"], None)


def test_s3_storage_uses_private_workspace_prefix_and_denies_cross_tenant() -> None:
    settings = ManagedStorageConfig(
        database_url="postgresql://test:test@db.invalid/hiresense",
        database_sslmode="verify-full",
        database_schema="hiresense",
        s3_endpoint_url="https://objects.invalid",
        s3_bucket="private-test-bucket",
        s3_region="test-region",
        s3_access_key_id="synthetic-access-key",
        s3_secret_access_key="synthetic-secret",
    )
    client = FakeS3()
    identity_a = verified_identity("s3-tenant-a")
    identity_b = verified_identity("s3-tenant-b")
    storage_a = S3ResumeStorage(settings, identity_a.identity_key, client=client)
    storage_b = S3ResumeStorage(settings, identity_b.identity_key, client=client)
    content = b"%PDF-1.4 synthetic bytes"
    storage_a.ensure()
    storage_b.ensure()

    stored = storage_a.store_bytes(content, filename="synthetic.pdf")

    assert stored.relative_path.startswith(storage_a.prefix)
    put_call = next(kwargs for name, kwargs in client.calls if name == "put_object")
    assert put_call["Key"] == stored.relative_path
    assert put_call["ServerSideEncryption"] == "AES256"
    assert "ACL" not in put_call
    assert storage_a.read_bytes(stored.relative_path) == content
    assert storage_a.count() == 1
    with pytest.raises(StorageError, match="does not expose filesystem paths"):
        storage_a.resolve(stored.relative_path)

    before = len(client.calls)
    with pytest.raises(StorageError, match="outside this workspace"):
        storage_b.read_bytes(stored.relative_path)
    with pytest.raises(StorageError, match="outside this workspace"):
        storage_b.remove(stored.relative_path)
    assert len(client.calls) == before
    assert storage_b.count() == 0
    stored_b = storage_b.store_bytes(
        b"%PDF-1.4 synthetic tenant B",
        filename="other-synthetic.pdf",
    )
    assert storage_a.clear() == 1
    assert storage_b.read_bytes(stored_b.relative_path) == (
        b"%PDF-1.4 synthetic tenant B"
    )

