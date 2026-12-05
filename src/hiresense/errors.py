"""Domain exceptions used across HireSense AI.

Provider-specific exceptions are translated into these types in
:mod:`hiresense.services.llm_service`, so the rest of the app (CLI, future UI)
never depends on the Groq SDK. Messages are written for non-technical users
and deliberately never contain API keys, request headers or resume text.
"""

from __future__ import annotations

GROQ_KEYS_URL = "https://console.groq.com/keys"
GROQ_RATE_LIMITS_URL = "https://console.groq.com/docs/rate-limits"
GROQ_MODELS_URL = "https://console.groq.com/docs/models"


class HireSenseError(Exception):
    """Base class for all expected application errors."""


class ConfigurationError(HireSenseError):
    """Raised when an environment setting is invalid."""


class LLMError(HireSenseError):
    """Base class for provider failures.

    Attributes:
        retryable: whether retrying the same request may succeed.
        retry_after: seconds requested by the provider, if any.
    """

    def __init__(
        self,
        message: str,
        *,
        retryable: bool = False,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(message)
        self.retryable = retryable
        self.retry_after = retry_after


class LLMConfigError(LLMError):
    """Raised when no usable API key is configured."""


class LLMAuthError(LLMError):
    """Raised when the provider rejects the API key."""


class LLMRateLimitError(LLMError):
    """Raised on HTTP 429 or an exhausted quota."""


class LLMTimeoutError(LLMError):
    """Raised when the provider does not answer in time."""


class LLMConnectionError(LLMError):
    """Raised when the provider cannot be reached."""


class LLMServerError(LLMError):
    """Raised on a temporary provider-side 5xx failure."""


class LLMBadRequestError(LLMError):
    """Raised when the provider rejects the request as invalid."""


class LLMUnsupportedModelError(LLMError):
    """Raised when the configured model is unavailable to this account."""


class LLMStructuredOutputError(LLMError):
    """Raised when the response is empty or does not match the schema."""


MISSING_KEY_MESSAGE = (
    "No Groq API key was found. Create a free key at "
    f"{GROQ_KEYS_URL}, then either paste it into the app (it stays in memory "
    "for this session only) or put GROQ_API_KEY=... in your local .env file. "
    "Never commit that file."
)


def unsupported_model_message(model: str) -> str:
    """Return a user-facing explanation for an unavailable model."""
    return (
        f"The model '{model}' is not available to your Groq account. "
        "Set GROQ_MODEL to a model you can access (the default is "
        f"openai/gpt-oss-120b). See {GROQ_MODELS_URL}."
    )


def auth_error_message() -> str:
    """Return a user-facing explanation for a rejected API key."""
    return (
        "Groq rejected your API key. Copy the full key again from "
        f"{GROQ_KEYS_URL} and make sure it has not been deleted or revoked. "
        "Keys are shown only once when they are created."
    )


def rate_limit_message() -> str:
    """Return a user-facing explanation for rate limits/quota exhaustion."""
    return (
        "Groq's rate limit or quota for your account was reached. Wait a "
        "little, then retry only the failed resumes. App-side limits cannot "
        f"increase your provider quota. Current limits: {GROQ_RATE_LIMITS_URL}"
    )
