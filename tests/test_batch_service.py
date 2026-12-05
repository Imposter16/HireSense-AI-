"""Batch orchestration tests using synthetic PDFs and a fake provider."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from hiresense.config import Settings
from hiresense.errors import LLMAuthError, LLMRateLimitError
from hiresense.schemas.job import JDKeywords
from hiresense.services.screening_service import retry_failed, screen_batch
from llm_fakes import VALID_RESUME_JSON, FakeProvider
from pdf_factory import make_text_pdf

BODY = "Java SQL Docker " + "professional experience " * 5


def make_jd() -> JDKeywords:
    return JDKeywords(
        job_title="Developer",
        must_have_skills=["Java", "SQL"],
        nice_to_have_skills=["Docker"],
        min_experience_years=1,
    )


def write_pdf(tmp_path: Path, name: str, text: str = BODY) -> Path:
    path = tmp_path / name
    path.write_bytes(make_text_pdf(text))
    return path


def make_settings(**overrides) -> Settings:
    values = {
        "max_batch_size": 10,
        "request_delay_seconds": 0.0,
        "max_retries": 0,
        "max_resume_chars": 12_000,
    }
    values.update(overrides)
    return replace(Settings(), **values)


def test_batch_respects_maximum_size(tmp_path: Path) -> None:
    paths = [write_pdf(tmp_path, "a.pdf"), write_pdf(tmp_path, "b.pdf")]
    provider = FakeProvider([VALID_RESUME_JSON])

    outcome = screen_batch(
        make_jd(),
        paths,
        provider=provider,
        settings=make_settings(max_batch_size=1),
    )

    assert len(outcome.results) == 1
    assert outcome.skipped == 1
    assert len(provider.calls) == 1


def test_delay_is_applied_between_resumes(tmp_path: Path) -> None:
    paths = [write_pdf(tmp_path, "a.pdf"), write_pdf(tmp_path, "b.pdf")]
    provider = FakeProvider([VALID_RESUME_JSON, VALID_RESUME_JSON])
    sleeps: list[float] = []

    screen_batch(
        make_jd(),
        paths,
        provider=provider,
        settings=make_settings(request_delay_seconds=1.5),
        sleep=sleeps.append,
    )

    assert sleeps == [1.5]


def test_retry_failed_only_retries_the_failure(tmp_path: Path) -> None:
    path = write_pdf(tmp_path, "a.pdf")
    provider = FakeProvider(
        [LLMRateLimitError("busy", retryable=True), VALID_RESUME_JSON]
    )
    settings = make_settings()

    first = screen_batch(
        make_jd(), [path], provider=provider, settings=settings
    )
    assert first.results == []
    assert len(first.failures) == 1
    assert first.failures[0].retryable is True

    second = retry_failed(
        first,
        make_jd(),
        provider=provider,
        settings=settings,
    )

    assert len(second.results) == 1
    assert second.failures == []
    assert len(provider.calls) == 2


def test_non_retryable_failure_is_not_retried(tmp_path: Path) -> None:
    path = write_pdf(tmp_path, "a.pdf")
    provider = FakeProvider([LLMAuthError("bad key")])
    settings = make_settings()

    first = screen_batch(
        make_jd(), [path], provider=provider, settings=settings
    )
    second = retry_failed(
        first, make_jd(), provider=provider, settings=settings
    )

    assert len(first.failures) == 1
    assert first.failures[0].retryable is False
    assert second is first
    assert len(provider.calls) == 1


def test_resume_text_is_truncated_before_sending(tmp_path: Path) -> None:
    path = write_pdf(tmp_path, "a.pdf", "Java SQL " + "x" * 800)
    provider = FakeProvider([VALID_RESUME_JSON])

    screen_batch(
        make_jd(),
        [path],
        provider=provider,
        settings=make_settings(max_resume_chars=200),
    )

    user_message = provider.calls[0]["messages"][1]["content"]
    resume_part = user_message.split("RESUME:\n", 1)[1]
    assert len(resume_part) <= 200
