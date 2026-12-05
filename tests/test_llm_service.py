"""Provider tests. Everything is mocked; no key and no network are used."""

from __future__ import annotations

from dataclasses import replace
from unittest.mock import MagicMock

import httpx
import pytest
from groq import APIConnectionError, APITimeoutError

import hiresense.services.llm_service as llm
from hiresense.config import Settings
from hiresense.errors import (
    LLMAuthError,
    LLMBadRequestError,
    LLMConnectionError,
    LLMRateLimitError,
    LLMServerError,
    LLMStructuredOutputError,
    LLMTimeoutError,
    LLMUnsupportedModelError,
    auth_error_message,
    rate_limit_message,
)
from hiresense.schemas.candidate import ResumeInfo
from hiresense.services.llm_service import (
    GroqProvider,
    LLMStats,
    ask_llm,
    compute_retry_delay,
    format_stats,
    map_provider_error,
    test_connection as check_connection,
)
from llm_fakes import VALID_RESUME_JSON, FakeProvider


def make_settings(**overrides):
    values = {
        "max_retries": 3,
        "backoff_base_seconds": 1.0,
        "backoff_max_seconds": 20.0,
        "request_delay_seconds": 0.0,
    }
    values.update(overrides)
    return replace(Settings(), **values)


class FakeResponse:
    def __init__(self, status_code: int, headers: dict | None = None) -> None:
        self.status_code = status_code
        self.headers = headers or {}


class FakeStatusError(Exception):
    def __init__(
        self, status_code: int, text: str = "", headers: dict | None = None
    ) -> None:
        super().__init__(text or f"HTTP {status_code}")
        self.status_code = status_code
        self.response = FakeResponse(status_code, headers)


def ask(provider, settings=None) -> ResumeInfo:
    return ask_llm(
        ResumeInfo,
        "resume_info",
        "system",
        "user",
        provider=provider,
        settings=settings or make_settings(),
    )


def test_success_returns_model_and_records_tokens() -> None:
    provider = FakeProvider([VALID_RESUME_JSON])

    result = ask(provider)

    assert isinstance(result, ResumeInfo)
    assert result.candidate_name == "Jane Doe"
    assert provider.stats.requests == 1
    assert provider.stats.successes == 1
    assert provider.stats.total_tokens == 15


def test_strict_response_format_is_sent() -> None:
    provider = FakeProvider([VALID_RESUME_JSON])

    ask(provider)

    payload = provider.calls[0]["response_format"]
    assert payload["type"] == "json_schema"
    assert payload["json_schema"]["strict"] is True
    assert payload["json_schema"]["name"] == "resume_info"


def test_transient_error_is_retried_then_succeeds(monkeypatch) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr(llm.time, "sleep", lambda seconds: sleeps.append(seconds))
    provider = FakeProvider(
        [LLMRateLimitError("busy", retryable=True), VALID_RESUME_JSON]
    )

    result = ask(provider)

    assert result.candidate_name == "Jane Doe"
    assert len(provider.calls) == 2
    assert provider.stats.retries == 1
    assert len(sleeps) == 1
    assert 0.0 <= sleeps[0] <= 1.0


def test_retry_after_is_respected(monkeypatch) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr(llm.time, "sleep", lambda seconds: sleeps.append(seconds))
    provider = FakeProvider(
        [
            LLMRateLimitError("slow down", retryable=True, retry_after=2.5),
            VALID_RESUME_JSON,
        ]
    )

    ask(provider)

    assert sleeps == [2.5]


def test_auth_error_is_not_retried(monkeypatch) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr(llm.time, "sleep", lambda seconds: sleeps.append(seconds))
    provider = FakeProvider([LLMAuthError("bad key")])

    with pytest.raises(LLMAuthError):
        ask(provider)

    assert len(provider.calls) == 1
    assert provider.stats.retries == 0
    assert sleeps == []


def test_retry_exhaustion_raises_after_max_retries(monkeypatch) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr(llm.time, "sleep", lambda seconds: sleeps.append(seconds))
    provider = FakeProvider(
        [LLMRateLimitError("busy", retryable=True) for _ in range(4)]
    )

    with pytest.raises(LLMRateLimitError):
        ask(provider)

    assert len(provider.calls) == 4
    assert provider.stats.retries == 3
    assert len(sleeps) == 3


def test_invalid_structured_output_is_not_retried() -> None:
    provider = FakeProvider(["this is not json"])

    with pytest.raises(LLMStructuredOutputError):
        ask(provider)

    assert len(provider.calls) == 1
    assert provider.stats.retries == 0


def test_empty_content_is_reported() -> None:
    provider = FakeProvider([""])

    with pytest.raises(LLMStructuredOutputError):
        ask(provider)


def test_compute_retry_delay_is_bounded_and_jittered() -> None:
    base = make_settings()

    class HalfRng:
        def uniform(self, low: float, high: float) -> float:
            return high * 0.5

    assert compute_retry_delay(
        LLMRateLimitError("busy", retryable=True), 0, base, rng=HalfRng()
    ) == pytest.approx(0.5)
    assert compute_retry_delay(
        LLMRateLimitError("busy", retryable=True), 2, base, rng=HalfRng()
    ) == pytest.approx(2.0)
    assert compute_retry_delay(
        LLMRateLimitError("busy", retryable=True), 20, base, rng=HalfRng()
    ) == pytest.approx(10.0)


def test_compute_retry_delay_caps_retry_after() -> None:
    error = LLMRateLimitError("busy", retryable=True, retry_after=999)
    settings = make_settings(retry_after_max_seconds=60.0)

    assert compute_retry_delay(error, 0, settings) == 60.0


@pytest.mark.parametrize(
    ("error", "expected_type", "retryable"),
    [
        (FakeStatusError(401), LLMAuthError, False),
        (FakeStatusError(403), LLMAuthError, False),
        (FakeStatusError(429, headers={"retry-after": "2"}), LLMRateLimitError, True),
        (FakeStatusError(500), LLMServerError, True),
        (FakeStatusError(503), LLMServerError, True),
        (FakeStatusError(400, "model not found"), LLMUnsupportedModelError, False),
        (FakeStatusError(404), LLMUnsupportedModelError, False),
        (FakeStatusError(400, "bad request"), LLMBadRequestError, False),
    ],
)
def test_error_mapping(error, expected_type, retryable) -> None:
    mapped = map_provider_error(error, "openai/gpt-oss-120b")

    assert isinstance(mapped, expected_type)
    assert mapped.retryable is retryable


def test_rate_limit_mapping_carries_retry_after() -> None:
    mapped = map_provider_error(
        FakeStatusError(429, headers={"retry-after": "7"}), "m"
    )

    assert isinstance(mapped, LLMRateLimitError)
    assert mapped.retry_after == 7.0


def test_timeout_and_connection_errors_are_retryable() -> None:
    request = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")

    timeout = map_provider_error(APITimeoutError(request=request), "m")
    connection = map_provider_error(
        APIConnectionError(request=request), "m"
    )

    assert isinstance(timeout, LLMTimeoutError) and timeout.retryable
    assert isinstance(connection, LLMConnectionError) and connection.retryable


def test_groq_provider_records_usage() -> None:
    client = MagicMock()
    client.chat.completions.create.return_value = MagicMock(
        choices=[MagicMock(message=MagicMock(content="hello"))],
        usage=MagicMock(prompt_tokens=4, completion_tokens=2, total_tokens=6),
    )
    provider = GroqProvider(client=client, model="test-model")

    response = provider.complete([{"role": "user", "content": "hi"}])

    assert response.content == "hello"
    assert provider.stats.requests == 1
    assert provider.stats.successes == 1
    assert provider.stats.total_tokens == 6


def test_groq_provider_maps_and_counts_failures() -> None:
    client = MagicMock()
    client.chat.completions.create.side_effect = FakeStatusError(
        429, headers={"retry-after": "3"}
    )
    provider = GroqProvider(client=client, model="test-model", stats=LLMStats())

    with pytest.raises(LLMRateLimitError):
        provider.complete([{"role": "user", "content": "hi"}])

    assert provider.stats.requests == 1
    assert provider.stats.failures == 1
    assert provider.stats.successes == 0


def test_connection_test_success_does_not_expose_key() -> None:
    result = check_connection(
        provider=FakeProvider(["OK"]), settings=make_settings()
    )

    assert result.ok is True
    assert "Connected to Groq" in result.message
    assert "gsk_" not in result.message


def test_connection_test_failure_is_friendly_and_secret_free() -> None:
    result = check_connection(
        provider=FakeProvider([LLMAuthError(auth_error_message())]),
        settings=make_settings(),
    )

    assert result.ok is False
    assert "rejected your API key" in result.message
    assert "gsk_" not in result.message


def test_groq_429_exhaustion_is_actionable_and_secret_free(monkeypatch) -> None:
    monkeypatch.setattr(llm.time, "sleep", lambda seconds: None)
    provider = FakeProvider(
        [
            LLMRateLimitError(
                rate_limit_message(), retryable=True, retry_after=1.0
            )
            for _ in range(2)
        ]
    )

    with pytest.raises(LLMRateLimitError) as excinfo:
        ask(provider, make_settings(max_retries=1))

    message = str(excinfo.value)
    assert "rate limit" in message.lower()
    assert "console.groq.com/docs/rate-limits" in message
    assert "gsk_" not in message
    assert len(provider.calls) == 2


def test_groq_timeout_is_reported_without_retry_when_disabled() -> None:
    provider = FakeProvider(
        [
            LLMTimeoutError(
                "Groq took too long to respond. Check your connection and "
                "try again.",
                retryable=True,
            )
        ]
    )

    with pytest.raises(LLMTimeoutError) as excinfo:
        ask(provider, make_settings(max_retries=0))

    assert "took too long" in str(excinfo.value)
    assert len(provider.calls) == 1


def test_groq_5xx_is_retried_then_succeeds(monkeypatch) -> None:
    monkeypatch.setattr(llm.time, "sleep", lambda seconds: None)
    provider = FakeProvider(
        [
            LLMServerError("Groq had a temporary problem.", retryable=True),
            VALID_RESUME_JSON,
        ]
    )

    result = ask(provider, make_settings(max_retries=1))

    assert result.candidate_name == "Jane Doe"
    assert len(provider.calls) == 2
    assert provider.stats.retries == 1


def test_invalid_key_is_not_retried_and_points_to_console() -> None:
    provider = FakeProvider([LLMAuthError(auth_error_message())])

    with pytest.raises(LLMAuthError) as excinfo:
        ask(provider, make_settings(max_retries=3))

    message = str(excinfo.value)
    assert "console.groq.com/keys" in message
    assert "gsk_" not in message
    assert len(provider.calls) == 1
    assert provider.stats.retries == 0


def test_schema_mismatch_is_reported_without_retry() -> None:
    provider = FakeProvider(['{"candidate_name": "Jane Doe"}'])

    with pytest.raises(LLMStructuredOutputError) as excinfo:
        ask(provider)

    assert "expected format" in str(excinfo.value)
    assert len(provider.calls) == 1
    assert provider.stats.retries == 0


def test_format_stats_has_counters() -> None:
    stats = LLMStats(
        requests=3, successes=2, failures=1, retries=1, total_tokens=42
    )

    text = format_stats(stats)

    assert "requests: 3" in text
    assert "failures: 1" in text
    assert "retries: 1" in text
    assert "tokens: 42" in text
