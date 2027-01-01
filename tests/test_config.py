"""Tests for settings parsing and session-safe key resolution."""

from __future__ import annotations

import pytest

import hiresense.config as config
from hiresense.errors import ConfigurationError, LLMConfigError

OPTIONAL_ENV = (
    "HIRESENSE_MAX_BATCH_SIZE",
    "HIRESENSE_MAX_PDF_BYTES",
    "HIRESENSE_MAX_PDF_PAGES",
    "HIRESENSE_MAX_RESUME_CHARS",
    "HIRESENSE_REQUEST_DELAY_SECONDS",
    "HIRESENSE_MAX_RETRIES",
    "HIRESENSE_BACKOFF_BASE_SECONDS",
    "HIRESENSE_BACKOFF_MAX_SECONDS",
    "HIRESENSE_RETRY_AFTER_MAX_SECONDS",
    "HIRESENSE_REQUEST_TIMEOUT_SECONDS",
)


@pytest.fixture
def clean_env(monkeypatch):
    monkeypatch.setattr(config, "load_environment", lambda: None)
    monkeypatch.setattr(config, "_streamlit_secret", lambda name: None)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("GROQ_MODEL", raising=False)
    for name in OPTIONAL_ENV:
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


def test_defaults(clean_env) -> None:
    settings = config.get_settings()

    assert settings.model == "openai/gpt-oss-120b"
    assert settings.max_batch_size == 25
    assert settings.max_retries == 3
    assert settings.request_delay_seconds == 1.0
    assert settings.max_pdf_bytes == 10 * 1024 * 1024


def test_unknown_runtime_defaults_to_hosted_managed(monkeypatch) -> None:
    monkeypatch.delenv("HIRESENSE_LOCAL_DEV", raising=False)
    monkeypatch.delenv("HIRESENSE_STORAGE_MODE", raising=False)

    assert config.runtime_profile() == "hosted"
    assert config.storage_mode() == "managed"


@pytest.mark.parametrize("mode", ["sqlite-dev", "sqlite-test"])
def test_hosted_runtime_rejects_sqlite_modes(mode: str, monkeypatch) -> None:
    monkeypatch.delenv("HIRESENSE_LOCAL_DEV", raising=False)
    monkeypatch.setenv("HIRESENSE_STORAGE_MODE", mode)

    with pytest.raises(config.StorageConfigurationError, match="hosted"):
        config.storage_mode()


def test_local_runtime_allows_explicit_sqlite_dev(monkeypatch) -> None:
    monkeypatch.setenv("HIRESENSE_LOCAL_DEV", "1")
    monkeypatch.setenv("HIRESENSE_STORAGE_MODE", "sqlite-dev")

    assert config.runtime_profile() == "local-dev"
    assert config.storage_mode() == "sqlite-dev"


def test_unknown_storage_mode_fails_closed(monkeypatch) -> None:
    monkeypatch.delenv("HIRESENSE_LOCAL_DEV", raising=False)
    monkeypatch.setenv("HIRESENSE_STORAGE_MODE", "sqlite-ish")

    with pytest.raises(config.StorageConfigurationError, match="storage mode"):
        config.storage_mode()


def test_environment_overrides(clean_env) -> None:
    clean_env.setenv("GROQ_MODEL", "openai/gpt-oss-20b")
    clean_env.setenv("HIRESENSE_MAX_BATCH_SIZE", "7")
    clean_env.setenv("HIRESENSE_MAX_RETRIES", "1")
    clean_env.setenv("HIRESENSE_REQUEST_DELAY_SECONDS", "0")

    settings = config.get_settings()

    assert settings.model == "openai/gpt-oss-20b"
    assert settings.max_batch_size == 7
    assert settings.max_retries == 1
    assert settings.request_delay_seconds == 0.0


def test_invalid_number_is_rejected(clean_env) -> None:
    clean_env.setenv("HIRESENSE_MAX_BATCH_SIZE", "lots")

    with pytest.raises(ConfigurationError, match="whole number"):
        config.get_settings()


def test_explicit_key_wins_and_is_returned_verbatim(clean_env) -> None:
    clean_env.setenv("GROQ_API_KEY", "env-key")

    assert config.resolve_api_key("session-key") == "session-key"


def test_environment_key_is_used(clean_env) -> None:
    clean_env.setenv("GROQ_API_KEY", "env-key")

    assert config.resolve_api_key() == "env-key"


def test_streamlit_secret_is_used_as_fallback(clean_env) -> None:
    clean_env.setattr(config, "_streamlit_secret", lambda name: "secret-key")

    assert config.resolve_api_key() == "secret-key"


@pytest.mark.parametrize("explicit", [None, "", "  ", config.PLACEHOLDER_API_KEY])
def test_hosted_requires_personal_key_even_if_server_key_exists(
    clean_env, explicit
) -> None:
    clean_env.delenv("HIRESENSE_LOCAL_DEV", raising=False)
    clean_env.setenv("HIRESENSE_STORAGE_MODE", "managed")
    clean_env.setenv("GROQ_API_KEY", "server-key")
    clean_env.setattr(config, "_streamlit_secret", lambda name: "secret-key")

    with pytest.raises(LLMConfigError, match="your own key"):
        config.resolve_api_key(explicit)

    assert config.resolve_api_key("session-key") == "session-key"


def test_placeholder_counts_as_missing(clean_env) -> None:
    clean_env.setenv("GROQ_API_KEY", config.PLACEHOLDER_API_KEY)

    with pytest.raises(LLMConfigError) as excinfo:
        config.resolve_api_key()

    assert "console.groq.com/keys" in str(excinfo.value)


def test_missing_key_message_is_beginner_friendly(clean_env) -> None:
    with pytest.raises(LLMConfigError) as excinfo:
        config.resolve_api_key()

    message = str(excinfo.value)
    assert "No Groq API key" in message
    assert ".env" in message
    assert "gsk_" not in message


def test_streamlit_secrets_module_is_supported(monkeypatch) -> None:
    import sys
    import types

    module = types.ModuleType("streamlit")
    module.secrets = {"GROQ_API_KEY": "from-streamlit-secrets"}
    monkeypatch.setitem(sys.modules, "streamlit", module)
    monkeypatch.setattr(config, "load_environment", lambda: None)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)

    assert config.resolve_api_key() == "from-streamlit-secrets"


def test_explicit_key_is_not_written_to_the_environment(clean_env) -> None:
    clean_env.setenv("GROQ_API_KEY", "env-key")

    config.resolve_api_key("session-only-key")

    import os

    assert os.environ["GROQ_API_KEY"] == "env-key"


def _stub_streamlit_secrets(monkeypatch) -> None:
    import sys
    import types

    module = types.ModuleType("streamlit")
    module.secrets = {}
    monkeypatch.setitem(sys.modules, "streamlit", module)


def _clear_storage_environment(monkeypatch) -> None:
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


def test_managed_storage_requires_every_backend_setting(
    monkeypatch,
) -> None:
    _stub_streamlit_secrets(monkeypatch)
    _clear_storage_environment(monkeypatch)

    with pytest.raises(config.StorageConfigurationError) as excinfo:
        config.managed_storage_config()

    assert "HIRESENSE_DATABASE_URL" in str(excinfo.value)
    assert "HIRESENSE_S3_ENDPOINT_URL" in str(excinfo.value)


def test_managed_storage_requires_tls_and_https_endpoint(
    monkeypatch,
) -> None:
    _stub_streamlit_secrets(monkeypatch)
    _clear_storage_environment(monkeypatch)
    monkeypatch.setenv(
        "HIRESENSE_DATABASE_URL",
        "postgresql://test:test@db.invalid/hiresense?sslmode=disable",
    )
    monkeypatch.setenv("HIRESENSE_S3_ENDPOINT_URL", "http://objects.invalid")
    monkeypatch.setenv("HIRESENSE_S3_BUCKET", "synthetic-bucket")
    monkeypatch.setenv("HIRESENSE_S3_REGION", "synthetic-region")
    monkeypatch.setenv("HIRESENSE_S3_ACCESS_KEY_ID", "synthetic-access")
    monkeypatch.setenv("HIRESENSE_S3_SECRET_ACCESS_KEY", "synthetic-secret")

    with pytest.raises(config.StorageConfigurationError, match="TLS is required"):
        config.managed_storage_config()

    monkeypatch.setenv(
        "HIRESENSE_DATABASE_URL", "postgresql://test:test@db.invalid/hiresense"
    )
    with pytest.raises(config.StorageConfigurationError, match="HTTPS endpoint"):
        config.managed_storage_config()


def test_managed_storage_repr_redacts_connection_and_object_credentials(
    monkeypatch,
) -> None:
    _stub_streamlit_secrets(monkeypatch)
    _clear_storage_environment(monkeypatch)
    monkeypatch.setenv(
        "HIRESENSE_DATABASE_URL",
        "postgresql://synthetic-user:synthetic-db-secret@db.invalid/hiresense",
    )
    monkeypatch.setenv("HIRESENSE_S3_ENDPOINT_URL", "https://objects.invalid")
    monkeypatch.setenv("HIRESENSE_S3_BUCKET", "synthetic-bucket")
    monkeypatch.setenv("HIRESENSE_S3_REGION", "synthetic-region")
    monkeypatch.setenv("HIRESENSE_S3_ACCESS_KEY_ID", "synthetic-access")
    monkeypatch.setenv("HIRESENSE_S3_SECRET_ACCESS_KEY", "synthetic-s3-secret")

    settings = config.managed_storage_config()

    assert "synthetic-db-secret" not in repr(settings)
    assert "synthetic-s3-secret" not in repr(settings)


def test_managed_storage_reads_streamlit_storage_section(
    monkeypatch,
) -> None:
    import sys
    import types

    _clear_storage_environment(monkeypatch)
    module = types.ModuleType("streamlit")
    module.secrets = {
        "storage": {
            "database_url": "postgresql://test:test@db.invalid/hiresense",
            "s3_endpoint_url": "https://objects.invalid",
            "s3_bucket": "synthetic-bucket",
            "s3_region": "synthetic-region",
            "s3_access_key_id": "synthetic-access",
            "s3_secret_access_key": "synthetic-secret",
        }
    }
    monkeypatch.setitem(sys.modules, "streamlit", module)

    settings = config.managed_storage_config()

    assert settings.database_sslmode == "verify-full"
    assert settings.database_schema == "hiresense"
    assert settings.s3_bucket == "synthetic-bucket"


def test_managed_hr_enablement_requires_explicit_true(monkeypatch) -> None:
    import sys
    import types

    module = types.ModuleType("streamlit")
    module.secrets = {"storage": {"managed_hr_enabled": True}}
    monkeypatch.setitem(sys.modules, "streamlit", module)
    monkeypatch.delenv("HIRESENSE_MANAGED_HR_ENABLED", raising=False)

    assert config.managed_hr_workflows_enabled()

    monkeypatch.setenv("HIRESENSE_MANAGED_HR_ENABLED", "false")
    assert not config.managed_hr_workflows_enabled()
    monkeypatch.setenv("HIRESENSE_MANAGED_HR_ENABLED", "yes")
    assert not config.managed_hr_workflows_enabled()
