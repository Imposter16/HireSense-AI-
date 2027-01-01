"""Configuration, limits and BYOK credential resolution.

Runtime limits can be overridden through environment variables. A local
``.env`` file is loaded only in explicitly marked local SQLite development
mode; managed credentials come from protected environment variables or
Streamlit secrets. No secret is read at import time.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from dotenv import load_dotenv

from hiresense.errors import (
    MISSING_KEY_MESSAGE,
    ConfigurationError,
    LLMConfigError,
)

# src/hiresense/config.py -> repository root
PROJECT_ROOT = Path(__file__).resolve().parents[2]

ENV_FILE = PROJECT_ROOT / ".env"
RESUME_DIR = PROJECT_ROOT / "resumes"
JD_FILE = PROJECT_ROOT / "jd.txt"
RESULTS_CSV = PROJECT_ROOT / "results.csv"

DEFAULT_MODEL = "openai/gpt-oss-120b"
MAX_RESUME_CHARS = 12_000
MIN_RESUME_CHARS = 50
TOP_N = 5

PLACEHOLDER_API_KEY = "your_own_groq_api_key"


@dataclass(frozen=True, slots=True)
class Settings:
    """Runtime limits, all configurable through ``HIRESENSE_*`` variables."""

    model: str = DEFAULT_MODEL
    max_batch_size: int = 25
    max_pdf_bytes: int = 10 * 1024 * 1024
    max_pdf_pages: int = 10
    max_resume_chars: int = MAX_RESUME_CHARS
    request_delay_seconds: float = 1.0
    max_retries: int = 3
    backoff_base_seconds: float = 1.0
    backoff_max_seconds: float = 20.0
    retry_after_max_seconds: float = 60.0
    request_timeout_seconds: float = 60.0


@dataclass(frozen=True, slots=True)
class PostgresConfig:
    """PostgreSQL connection settings with a redacted representation."""

    database_url: str
    database_sslmode: str
    database_schema: str

    def __repr__(self) -> str:
        return "PostgresConfig(<secrets redacted>)"


@dataclass(frozen=True, slots=True)
class ManagedStorageConfig(PostgresConfig):
    """Provider-neutral PostgreSQL and private S3-compatible settings."""

    s3_endpoint_url: str
    s3_bucket: str
    s3_region: str
    s3_access_key_id: str
    s3_secret_access_key: str
    s3_session_token: str | None = None

    def __repr__(self) -> str:
        return "ManagedStorageConfig(<secrets redacted>)"


class StorageConfigurationError(RuntimeError):
    """Raised when a safe storage backend is not configured."""


LOCAL_RUNTIME_MARKER = "HIRESENSE_LOCAL_DEV"
_STORAGE_MODES = frozenset({"managed", "sqlite-dev", "sqlite-test"})


def runtime_profile() -> str:
    """Classify an explicitly marked local launcher; default to hosted."""
    return (
        "local-dev"
        if os.getenv(LOCAL_RUNTIME_MARKER, "").strip() == "1"
        else "hosted"
    )


def storage_mode() -> str:
    """Validate storage mode, defaulting to hosted managed mode."""
    mode = os.getenv("HIRESENSE_STORAGE_MODE", "").strip().lower() or "managed"
    if mode not in _STORAGE_MODES:
        raise StorageConfigurationError(
            "Invalid storage mode: HIRESENSE_STORAGE_MODE must be "
            "'managed', 'sqlite-dev', or "
            "'sqlite-test'."
        )
    if mode in {"sqlite-dev", "sqlite-test"} and runtime_profile() != "local-dev":
        raise StorageConfigurationError(
            "SQLite storage modes are not permitted in the hosted runtime. "
            "Use managed storage, or run run-local.ps1 for the explicit "
            "HIRESENSE_LOCAL_DEV=1 local marker."
        )
    return mode


def managed_hr_workflows_enabled() -> bool:
    """Require an explicit server-side opt-in before opening managed HR data."""
    setting = os.getenv("HIRESENSE_MANAGED_HR_ENABLED")
    if setting is not None:
        return setting.strip().lower() == "true"
    try:
        import streamlit as st

        section = st.secrets.get("storage")
        setting = section.get("managed_hr_enabled") if section is not None else None
    except Exception:  # noqa: BLE001 - missing settings keep managed HR disabled
        return False
    return setting is True or (
        isinstance(setting, str) and setting.strip().lower() == "true"
    )


def _storage_value(env_name: str, secret_name: str) -> str | None:
    value = os.getenv(env_name, "").strip()
    if value:
        return value
    try:
        import streamlit as st

        section = st.secrets.get("storage")
        value = section.get(secret_name) if section is not None else None
    except Exception:  # noqa: BLE001 - missing secrets fail closed
        return None
    return value.strip() if isinstance(value, str) and value.strip() else None


def _postgres_config(
    database_url: str | None,
    url_variable: str,
) -> PostgresConfig:
    if not database_url:
        raise StorageConfigurationError(
            f"{url_variable} is required for PostgreSQL configuration."
        )
    configured_sslmode = _storage_value(
        "HIRESENSE_DATABASE_SSLMODE", "database_sslmode"
    )
    schema = (
        _storage_value("HIRESENSE_DATABASE_SCHEMA", "database_schema")
        or "hiresense"
    )
    try:
        parsed_database = urlsplit(database_url)
        query_sslmode = parse_qs(parsed_database.query).get("sslmode", [])
        sslmode = (
            configured_sslmode
            or (query_sslmode[-1] if query_sslmode else "verify-full")
        ).lower()
        database_port = parsed_database.port
    except ValueError as exc:
        raise StorageConfigurationError(
            "PostgreSQL connection URL is invalid."
        ) from exc

    if parsed_database.scheme not in {"postgres", "postgresql"}:
        raise StorageConfigurationError(
            f"{url_variable} must use PostgreSQL."
        )
    if not parsed_database.hostname:
        raise StorageConfigurationError(
            f"{url_variable} must include a PostgreSQL host."
        )
    if not parsed_database.path.strip("/"):
        raise StorageConfigurationError(
            f"{url_variable} must include a database name."
        )
    if database_port is not None and not 1 <= database_port <= 65535:
        raise StorageConfigurationError(
            "PostgreSQL connection URL contains an invalid port."
        )
    if sslmode not in {"require", "verify-ca", "verify-full"}:
        raise StorageConfigurationError(
            "PostgreSQL TLS is required; use sslmode=require or stronger."
        )
    if (
        not schema
        or not schema[0].isalpha()
        or not schema.replace("_", "").isalnum()
        or len(schema) > 63
        or schema.lower() in {"public", "information_schema"}
        or schema.lower().startswith("pg_")
    ):
        raise StorageConfigurationError(
            "HIRESENSE_DATABASE_SCHEMA must be a dedicated, non-system "
            "PostgreSQL schema identifier."
        )

    return PostgresConfig(
        database_url=database_url,
        database_sslmode=sslmode,
        database_schema=schema,
    )


def bootstrap_database_config() -> PostgresConfig:
    """Read the privileged one-off bootstrap DSN; never fall back to runtime."""
    value = _storage_value(
        "HIRESENSE_DATABASE_BOOTSTRAP_URL", "bootstrap_database_url"
    )
    return _postgres_config(value, "HIRESENSE_DATABASE_BOOTSTRAP_URL")


def runtime_database_config() -> PostgresConfig:
    """Read the restricted application DSN without requiring object storage."""
    value = _storage_value("HIRESENSE_DATABASE_URL", "database_url")
    return _postgres_config(value, "HIRESENSE_DATABASE_URL")


def database_runtime_role() -> str:
    """Return the pre-created restricted role name used by the app."""
    role = _storage_value(
        "HIRESENSE_DATABASE_RUNTIME_ROLE", "database_runtime_role"
    )
    if (
        not role
        or len(role) > 63
        or not role[0].isalpha()
        or not role.replace("_", "").isalnum()
    ):
        raise StorageConfigurationError(
            "HIRESENSE_DATABASE_RUNTIME_ROLE must name a pre-created "
            "PostgreSQL runtime role."
        )
    return role


def managed_storage_config() -> ManagedStorageConfig:
    """Load managed backend settings without reading ``.env`` or logging them."""
    database_url = _storage_value("HIRESENSE_DATABASE_URL", "database_url")
    endpoint = _storage_value("HIRESENSE_S3_ENDPOINT_URL", "s3_endpoint_url")
    bucket = _storage_value("HIRESENSE_S3_BUCKET", "s3_bucket")
    region = _storage_value("HIRESENSE_S3_REGION", "s3_region")
    access_key = _storage_value(
        "HIRESENSE_S3_ACCESS_KEY_ID", "s3_access_key_id"
    )
    secret_key = _storage_value(
        "HIRESENSE_S3_SECRET_ACCESS_KEY", "s3_secret_access_key"
    )
    session_token = _storage_value(
        "HIRESENSE_S3_SESSION_TOKEN", "s3_session_token"
    )

    missing = [
        key
        for key, value in (
            ("HIRESENSE_DATABASE_URL", database_url),
            ("HIRESENSE_S3_ENDPOINT_URL", endpoint),
            ("HIRESENSE_S3_BUCKET", bucket),
            ("HIRESENSE_S3_REGION", region),
            ("HIRESENSE_S3_ACCESS_KEY_ID", access_key),
            ("HIRESENSE_S3_SECRET_ACCESS_KEY", secret_key),
        )
        if not value
    ]
    if missing:
        raise StorageConfigurationError(
            "Managed storage is not configured. Set: " + ", ".join(missing)
        )

    postgres = _postgres_config(database_url, "HIRESENSE_DATABASE_URL")
    try:
        parsed_endpoint = urlsplit(endpoint or "")
        endpoint_port = parsed_endpoint.port
    except ValueError as exc:
        raise StorageConfigurationError(
            "Managed storage URLs are invalid."
        ) from exc

    if endpoint_port is not None and not 1 <= endpoint_port <= 65535:
        raise StorageConfigurationError(
            "Managed object-storage URL contains an invalid port."
        )
    if (
        parsed_endpoint.scheme != "https"
        or not parsed_endpoint.hostname
        or parsed_endpoint.username is not None
        or parsed_endpoint.password is not None
        or parsed_endpoint.query
        or parsed_endpoint.fragment
    ):
        raise StorageConfigurationError(
            "HIRESENSE_S3_ENDPOINT_URL must be an HTTPS endpoint URL."
        )
    if "/" in (bucket or "") or "\\" in (bucket or "") or any(
        character.isspace() for character in (bucket or "")
    ):
        raise StorageConfigurationError(
            "HIRESENSE_S3_BUCKET must be a single valid bucket name."
        )
    return ManagedStorageConfig(
        database_url=postgres.database_url,
        database_sslmode=postgres.database_sslmode,
        database_schema=postgres.database_schema,
        s3_endpoint_url=(endpoint or "").rstrip("/"),
        s3_bucket=bucket or "",
        s3_region=region or "",
        s3_access_key_id=access_key or "",
        s3_secret_access_key=secret_key or "",
        s3_session_token=session_token,
    )


def load_environment() -> None:
    """Load local ``.env`` values only in explicit SQLite development mode.

    ``load_dotenv`` never overrides variables that are already set, so a key
    exported by the shell or supplied by the user always wins.
    """
    if storage_mode() != "sqlite-dev":
        return
    load_dotenv(ENV_FILE)
    load_dotenv()


def _streamlit_secret(name: str) -> str | None:
    """Return a Streamlit secret if Streamlit is running with secrets set."""
    try:
        import streamlit as st
    except Exception:  # noqa: BLE001 - optional dependency at runtime
        return None
    try:
        value = st.secrets.get(name)
    except Exception:  # noqa: BLE001 - missing secrets.toml raises
        return None
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _lookup(name: str) -> str | None:
    """Read a setting from the environment, then Streamlit secrets."""
    value = os.getenv(name, "").strip()
    if value:
        return value
    return _streamlit_secret(name)


def data_dir() -> Path:
    """Return the local data directory (database + stored PDFs).

    Override with ``HIRESENSE_DATA_DIR``; defaults to ``<repo>/data``. The
    directory is gitignored and is never served as a public folder.
    """
    raw = os.getenv("HIRESENSE_DATA_DIR", "").strip()
    return Path(raw).expanduser() if raw else PROJECT_ROOT / "data"


def model_name() -> str:
    """Return the Groq model id, allowing an override via ``GROQ_MODEL``."""
    return _lookup("GROQ_MODEL") or DEFAULT_MODEL


def resolve_api_key(explicit: str | None = None) -> str:
    """Resolve a session-only Groq key; local development may use a fallback.

    Managed workspaces always require a key supplied by the current user.
    Never read a shared server credential when a managed user leaves it blank.
    """
    key = (explicit or "").strip()
    if key and key != PLACEHOLDER_API_KEY:
        return key

    if runtime_profile() == "local-dev" and storage_mode() in {
        "sqlite-dev", "sqlite-test"
    }:
        key = (_lookup("GROQ_API_KEY") or "").strip()
        if key and key != PLACEHOLDER_API_KEY:
            return key
        raise LLMConfigError(MISSING_KEY_MESSAGE)

    raise LLMConfigError(
        "No Groq API key was supplied. Create your own key at "
        "https://console.groq.com/keys and enter it in Screening. "
        "The key stays in your session only."
    )


def _env_int(
    name: str, default: int, *, minimum: int, maximum: int
) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigurationError(
            f"{name} must be a whole number (for example {default})."
        ) from exc
    if not minimum <= value <= maximum:
        raise ConfigurationError(
            f"{name} must be between {minimum} and {maximum}."
        )
    return value


def _env_float(
    name: str, default: float, *, minimum: float, maximum: float
) -> float:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise ConfigurationError(
            f"{name} must be a number (for example {default})."
        ) from exc
    if not minimum <= value <= maximum:
        raise ConfigurationError(
            f"{name} must be between {minimum} and {maximum}."
        )
    return value


def get_settings() -> Settings:
    """Build settings; local ``.env`` loading is limited to sqlite-dev."""
    load_environment()
    return Settings(
        model=model_name(),
        max_batch_size=_env_int(
            "HIRESENSE_MAX_BATCH_SIZE", 25, minimum=1, maximum=500
        ),
        max_pdf_bytes=_env_int(
            "HIRESENSE_MAX_PDF_BYTES", 10 * 1024 * 1024,
            minimum=1024, maximum=100 * 1024 * 1024,
        ),
        max_pdf_pages=_env_int(
            "HIRESENSE_MAX_PDF_PAGES", 10, minimum=1, maximum=100
        ),
        max_resume_chars=_env_int(
            "HIRESENSE_MAX_RESUME_CHARS", MAX_RESUME_CHARS,
            minimum=500, maximum=200_000,
        ),
        request_delay_seconds=_env_float(
            "HIRESENSE_REQUEST_DELAY_SECONDS", 1.0, minimum=0.0, maximum=60.0
        ),
        max_retries=_env_int("HIRESENSE_MAX_RETRIES", 3, minimum=0, maximum=10),
        backoff_base_seconds=_env_float(
            "HIRESENSE_BACKOFF_BASE_SECONDS", 1.0, minimum=0.1, maximum=60.0
        ),
        backoff_max_seconds=_env_float(
            "HIRESENSE_BACKOFF_MAX_SECONDS", 20.0, minimum=0.1, maximum=300.0
        ),
        retry_after_max_seconds=_env_float(
            "HIRESENSE_RETRY_AFTER_MAX_SECONDS", 60.0,
            minimum=1.0, maximum=600.0,
        ),
        request_timeout_seconds=_env_float(
            "HIRESENSE_REQUEST_TIMEOUT_SECONDS", 60.0,
            minimum=5.0, maximum=300.0,
        ),
    )
