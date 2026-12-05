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
