"""Groq integration behind a small provider interface.

Design goals:

* BYOK: the key is resolved lazily from the session, environment or
  Streamlit secrets and is never written anywhere by this module.
* One concurrent request: callers make synchronous calls one at a time.
* Bounded retries with exponential backoff and jitter for transient errors.
* No automatic retries for authentication or invalid-request errors.
* Observable usage: request/success/failure/retry counts and token usage.
* Provider isolation: the CLI and future UI only see :class:`LLMProvider`.

Nothing here logs. Error messages never contain the API key, headers or
resume text.
"""

from __future__ import annotations

import random
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Mapping, Protocol, Sequence, TypeVar

from dotenv import load_dotenv
from groq import (
    APIConnectionError,
    APIError,
    APITimeoutError,
    Groq,
)
from pydantic import BaseModel, ValidationError

from hiresense.config import (
    ENV_FILE,
    Settings,
    get_settings,
    model_name,
    resolve_api_key,
)
from hiresense.errors import (
    LLMAuthError,
    LLMBadRequestError,
    LLMConfigError,
    LLMConnectionError,
    LLMError,
    LLMRateLimitError,
    LLMServerError,
    LLMStructuredOutputError,
    LLMTimeoutError,
    LLMUnsupportedModelError,
    auth_error_message,
    rate_limit_message,
    unsupported_model_message,
)

T = TypeVar("T", bound=BaseModel)


# ------------------------------------------------------------------ metrics
@dataclass
class LLMStats:
    """Counters for one screening session.

    ``requests`` counts attempts sent to the provider, so a call that is
    retried twice counts as three requests and two retries.
    """

    requests: int = 0
    successes: int = 0
    failures: int = 0
    retries: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0

    def record_tokens(
        self, prompt_tokens: int, completion_tokens: int, total_tokens: int
    ) -> None:
        self.prompt_tokens += prompt_tokens
        self.completion_tokens += completion_tokens
        self.total_tokens += total_tokens


@dataclass(frozen=True, slots=True)
class LLMResponse:
    """Provider-neutral response returned by :meth:`LLMProvider.complete`."""

    content: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


@dataclass(frozen=True, slots=True)
class ConnectionTestResult:
    """Result of a safe connection test; never contains the API key."""

    ok: bool
    model: str
    message: str
    latency_ms: float | None = None


# ------------------------------------------------------------------ provider
class LLMProvider(Protocol):
    """Minimal interface another provider can implement later."""

    model: str
    stats: LLMStats

    def complete(
        self,
        messages: Sequence[Mapping[str, str]],
        *,
        response_format: dict | None = None,
        temperature: float = 0.0,
        max_tokens: int | None = None,
    ) -> LLMResponse:
        """Send one completion request and return text plus token usage."""


class GroqProvider:
    """Groq implementation of :class:`LLMProvider`."""

    def __init__(
        self, client: Groq, model: str, stats: LLMStats | None = None
    ) -> None:
        self._client = client
        self.model = model
        self.stats = stats or LLMStats()

    def complete(
        self,
        messages: Sequence[Mapping[str, str]],
        *,
        response_format: dict | None = None,
        temperature: float = 0.0,
        max_tokens: int | None = None,
    ) -> LLMResponse:
        self.stats.requests += 1
        kwargs: dict = {
            "model": self.model,
            "messages": list(messages),
            "temperature": temperature,
        }
        if response_format is not None:
            kwargs["response_format"] = response_format
        if max_tokens is not None:
            kwargs["max_tokens"] = max_tokens

        try:
            response = self._client.chat.completions.create(**kwargs)
        except LLMError:
            raise
        except Exception as exc:  # noqa: BLE001 - translated to domain errors
            self.stats.failures += 1
            raise map_provider_error(exc, self.model) from exc

        self.stats.successes += 1
        choice = response.choices[0] if response.choices else None
        content = choice.message.content if choice is not None else ""
        usage = getattr(response, "usage", None)
        prompt_tokens = int(getattr(usage, "prompt_tokens", 0) or 0)
        completion_tokens = int(getattr(usage, "completion_tokens", 0) or 0)
        total_tokens = int(getattr(usage, "total_tokens", 0) or 0)
        self.stats.record_tokens(prompt_tokens, completion_tokens, total_tokens)
        return LLMResponse(
            content=content or "",
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
        )


def build_provider(
    api_key: str | None = None,
    *,
    settings: Settings | None = None,
    stats: LLMStats | None = None,
) -> GroqProvider:
    """Create a Groq provider for the user's own key.

    The SDK's built-in retries are disabled so this module owns the retry
    policy and the reported counters stay accurate.
    """
    active = settings or get_settings()
    key = resolve_api_key(api_key)
    client = Groq(
        api_key=key,
        timeout=active.request_timeout_seconds,
        max_retries=0,
    )
    return GroqProvider(client=client, model=active.model, stats=stats)


# ------------------------------------------------------------------ errors
def _status_code(exc: BaseException) -> int | None:
    status = getattr(exc, "status_code", None)
    if status is None:
        response = getattr(exc, "response", None)
        status = getattr(response, "status_code", None)
    try:
        return int(status) if status is not None else None
    except (TypeError, ValueError):
        return None


def _retry_after_seconds(exc: BaseException) -> float | None:
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None)
    if not headers:
        return None
    raw = headers.get("retry-after")
    if not raw:
        return None
    try:
        return max(0.0, float(raw))
    except (TypeError, ValueError):
        pass
    try:
        when = parsedate_to_datetime(str(raw))
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        return max(0.0, (when - datetime.now(timezone.utc)).total_seconds())
    except (TypeError, ValueError, OverflowError):
        return None


def _looks_like_unsupported_model(exc: BaseException) -> bool:
    text = str(exc).lower()
    return "model" in text and any(
        phrase in text
        for phrase in (
            "not found",
            "does not exist",
            "decommissioned",
            "not supported",
            "unsupported",
            "invalid model",
            "no access",
        )
    )


def map_provider_error(exc: BaseException, model: str) -> LLMError:
    """Translate a provider exception into a friendly domain error."""
    if isinstance(exc, (APITimeoutError, TimeoutError)):
        return LLMTimeoutError(
            "Groq took too long to respond. Check your connection and try "
            "again; the resume was not marked as processed.",
            retryable=True,
        )
    if isinstance(exc, APIConnectionError):
        return LLMConnectionError(
            "Could not reach Groq. Check your internet connection, firewall "
            "or VPN, then retry the failed resumes.",
            retryable=True,
        )

    status = _status_code(exc)
    retry_after = _retry_after_seconds(exc)

    if status in (401, 403):
        return LLMAuthError(auth_error_message(), retryable=False)
    if status == 429:
        return LLMRateLimitError(
            rate_limit_message(), retryable=True, retry_after=retry_after
        )
    if status == 400:
        if _looks_like_unsupported_model(exc):
            return LLMUnsupportedModelError(
                unsupported_model_message(model), retryable=False
            )
        return LLMBadRequestError(
            "Groq rejected the request as invalid. Check that GROQ_MODEL is "
            "set correctly and that the resume is a text-based PDF.",
            retryable=False,
        )
    if status == 404:
        return LLMUnsupportedModelError(
            unsupported_model_message(model), retryable=False
        )
    if status is not None and 500 <= status < 600:
        return LLMServerError(
            "Groq had a temporary server problem. Retry the failed resumes "
            "in a moment.",
            retryable=True,
            retry_after=retry_after,
        )
    if isinstance(exc, APIError):
        return LLMConnectionError(
            "The request to Groq failed. Check your connection and retry the "
            "failed resumes.",
            retryable=True,
        )
    return LLMError(
        "The request to Groq failed unexpectedly. Retry the failed resumes.",
        retryable=False,
    )


# ------------------------------------------------------------------ retries
def compute_retry_delay(
    error: LLMError,
    attempt: int,
    settings: Settings,
    *,
    rng: random.Random | None = None,
) -> float:
    """Return a bounded, jittered delay before the next attempt.

    ``attempt`` is zero-based. A provider ``Retry-After`` is respected up to
    ``settings.retry_after_max_seconds``; otherwise full jitter is applied to
    an exponentially growing base so many clients do not retry in lockstep.
    """
    if error.retry_after is not None:
        return min(error.retry_after, settings.retry_after_max_seconds)
    base = min(
        settings.backoff_base_seconds * (2**attempt),
        settings.backoff_max_seconds,
    )
    generator = rng or random
    return base * generator.uniform(0.0, 1.0)


def make_response_format(name: str, model: type[BaseModel]) -> dict:
    """Build the ``response_format`` payload for Groq strict mode."""
    return {
        "type": "json_schema",
        "json_schema": {
            "name": name,
            "schema": model.model_json_schema(),
            "strict": True,
        },
    }


def ask_llm(
    model_cls: type[T],
    name: str,
    system: str,
    user: str,
    *,
    provider: LLMProvider | None = None,
    api_key: str | None = None,
    settings: Settings | None = None,
) -> T:
    """Make one structured-output call with bounded retries.

    Invalid structured output is not retried: strict mode makes it rare and a
    deterministic request would usually fail the same way.
    """
    active = settings or get_settings()
    llm = provider or build_provider(api_key, settings=active)
    response_format = make_response_format(name, model_cls)

    result: LLMResponse | None = None
    for attempt in range(active.max_retries + 1):
        try:
            result = llm.complete(
                [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                response_format=response_format,
                temperature=0,
            )
            break
        except LLMError as exc:
            if not exc.retryable or attempt >= active.max_retries:
                raise
            llm.stats.retries += 1
            time.sleep(compute_retry_delay(exc, attempt, active))

    if result is None:  # pragma: no cover - defensive, loop always sets it
        raise LLMError("The LLM request produced no result.")

    if not result.content:
        raise LLMStructuredOutputError(
            "Groq returned an empty response. Try again, or switch to a model "
            "that supports structured outputs such as openai/gpt-oss-120b."
        )
    try:
        return model_cls.model_validate_json(result.content)
    except ValidationError as exc:
        raise LLMStructuredOutputError(
            "Groq returned data that did not match the expected format. Try "
            "again, or switch to a model that supports structured outputs."
        ) from exc


def test_connection(
    *,
    provider: LLMProvider | None = None,
    api_key: str | None = None,
    settings: Settings | None = None,
) -> ConnectionTestResult:
    """Check the key and model with a one-token request.

    The result never includes the key. This is safe to show in the UI and is
    also available as ``hiresense --test-connection``.
    """
    active = settings or get_settings()
    llm = provider or build_provider(api_key, settings=active)
    started = time.perf_counter()
    try:
        llm.complete(
            [{"role": "user", "content": "Reply with OK."}],
            temperature=0,
            max_tokens=1,
        )
    except LLMError as exc:
        elapsed = (time.perf_counter() - started) * 1000
        return ConnectionTestResult(
            ok=False,
            model=llm.model,
            message=f"Connection test failed: {exc}",
            latency_ms=round(elapsed, 1),
        )
    elapsed = (time.perf_counter() - started) * 1000
    return ConnectionTestResult(
        ok=True,
        model=llm.model,
        message=(
            f"Connected to Groq successfully. Your key works with the model "
            f"'{llm.model}'."
        ),
        latency_ms=round(elapsed, 1),
    )


def format_stats(stats: LLMStats) -> str:
    """Return a one-line, secret-free usage summary."""
    return (
        f"LLM requests: {stats.requests} | successes: {stats.successes} | "
        f"failures: {stats.failures} | retries: {stats.retries} | "
        f"tokens: {stats.total_tokens}"
    )


# Re-export for code written against the previous module layout.
__all__ = [
    "ConnectionTestResult",
    "ENV_FILE",
    "GroqProvider",
    "LLMProvider",
    "LLMStats",
    "LLMResponse",
    "ask_llm",
    "build_provider",
    "compute_retry_delay",
    "format_stats",
    "get_api_key",
    "make_response_format",
    "map_provider_error",
    "test_connection",
]


def get_api_key() -> str:
    """Backwards-compatible wrapper around :func:`resolve_api_key`."""
    return resolve_api_key()


def load_environment() -> None:
    """Backwards-compatible wrapper around :func:`config.load_environment`."""
    load_dotenv(ENV_FILE)
    load_dotenv()


# ``model_name`` is re-exported for older callers.
__all__ += ["model_name"]
