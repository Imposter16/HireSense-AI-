"""Configuration, limits and BYOK credential resolution.

Every value can be overridden with an environment variable (or a local
``.env`` file). Defaults are deliberately conservative so a first run on a
free Groq tier does not burn quota. No secret is read at import time.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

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


def load_environment() -> None:
    """Load ``.env`` from the repository root, then fall back to the CWD.

    ``load_dotenv`` never overrides variables that are already set, so a key
    exported by the shell or supplied by the user always wins.
    """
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
    """Resolve the user's own Groq key without persisting it.

    Priority: explicit value (for example a session-only UI field), then the
    environment/``.env``, then Streamlit secrets. A placeholder value is
    treated as missing.

    Raises:
        LLMConfigError: no usable key was found.
    """
    for candidate in (explicit, _lookup("GROQ_API_KEY")):
        key = (candidate or "").strip()
        if key and key != PLACEHOLDER_API_KEY:
            return key
    raise LLMConfigError(MISSING_KEY_MESSAGE)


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
    """Build :class:`Settings` from the environment and local ``.env``."""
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
