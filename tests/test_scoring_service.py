"""Tests for deterministic keyword matching and score calculation."""

from __future__ import annotations

import pytest

from hiresense.schemas.job import JDKeywords
from hiresense.services.scoring_service import (
    compute_final_score,
    keyword_hit,
    keyword_score,
)


def make_jd(
    must: list[str], nice: list[str], min_experience: int = 0
) -> JDKeywords:
    return JDKeywords(
        job_title="Developer",
        must_have_skills=must,
        nice_to_have_skills=nice,
        min_experience_years=min_experience,
    )


@pytest.mark.parametrize(
    ("keyword", "text", "expected"),
    [
        ("Java", "Java developer", True),
        ("java", "JAVA DEVELOPER", True),
        ("Java", "JavaScript developer", False),
        ("SQL", "PostgreSQL", False),
    ],
)
def test_keyword_hit(keyword: str, text: str, expected: bool) -> None:
    assert keyword_hit(keyword, text) is expected


def test_score_uses_70_30_when_both_lists_exist() -> None:
    jd = make_jd(["Java", "SQL"], ["Docker", "AWS"])

    result = keyword_score(jd, "Java and SQL with Docker")

    assert result.must_hit == ["Java", "SQL"]
    assert result.nice_hit == ["Docker"]
    assert result.score == pytest.approx(85.0)


def test_empty_nice_list_is_renormalised() -> None:
    jd = make_jd(["Java"], [])

    assert keyword_score(jd, "Java developer").score == pytest.approx(100.0)
    assert keyword_score(jd, "Python developer").score == pytest.approx(0.0)


def test_empty_must_list_is_renormalised() -> None:
    jd = make_jd([], ["Docker"])

    assert keyword_score(jd, "Docker").score == pytest.approx(100.0)
    assert keyword_score(jd, "Python").score == pytest.approx(0.0)


def test_no_requirements_means_perfect_score() -> None:
    assert keyword_score(make_jd([], []), "anything").score == pytest.approx(100.0)


def test_final_score_blend() -> None:
    assert compute_final_score(80.0, 60.0, 3.0, 1) == pytest.approx(74.0)


def test_final_score_applies_experience_penalty() -> None:
    assert compute_final_score(80.0, 60.0, 0.5, 1) == pytest.approx(62.9)


def test_no_penalty_when_minimum_is_zero() -> None:
    assert compute_final_score(80.0, 60.0, 0.0, 0) == pytest.approx(74.0)
