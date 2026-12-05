"""Deterministic keyword matching and score calculation.

All scoring is plain Python so results are reproducible and testable without
an API call. The LLM only supplies extracted facts; it never decides the final
rank on its own.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from hiresense.schemas.job import JDKeywords

MUST_HAVE_WEIGHT = 0.7
NICE_TO_HAVE_WEIGHT = 0.3
BELOW_EXPERIENCE_PENALTY = 0.85


@dataclass(frozen=True)
class KeywordScore:
    """Keyword overlap outcome for one resume."""

    score: float
    must_hit: list[str] = field(default_factory=list)
    nice_hit: list[str] = field(default_factory=list)
    must_ratio: float = 0.0
    nice_ratio: float = 0.0


def keyword_hit(keyword: str, text: str) -> bool:
    """Return True when ``keyword`` appears in ``text`` as a whole phrase.

    Matching is case-insensitive and bounded on both ends, so ``Java`` does not
    match ``JavaScript``.
    """
    pattern = r"(?<![\w])" + re.escape(keyword.lower()) + r"(?![\w])"
    return re.search(pattern, text.lower()) is not None


def keyword_score(jd: JDKeywords, text: str) -> KeywordScore:
    """Score a resume against the JD's must-have and nice-to-have skills.

    The historical formula was always ``0.7 * must + 0.3 * nice``, with an
    empty list treated as 1.0. That awarded 30 free points to any JD without
    nice-to-haves, so weights are now renormalised over the lists that exist.
    A JD with no skills at all still scores 100 (nothing to compare against).
    """
    must_hit = [skill for skill in jd.must_have_skills if keyword_hit(skill, text)]
    nice_hit = [
        skill for skill in jd.nice_to_have_skills if keyword_hit(skill, text)
    ]

    must_ratio = (
        len(must_hit) / len(jd.must_have_skills) if jd.must_have_skills else 0.0
    )
    nice_ratio = (
        len(nice_hit) / len(jd.nice_to_have_skills)
        if jd.nice_to_have_skills
        else 0.0
    )

    if jd.must_have_skills and jd.nice_to_have_skills:
        score = 100 * (
            MUST_HAVE_WEIGHT * must_ratio + NICE_TO_HAVE_WEIGHT * nice_ratio
        )
    elif jd.must_have_skills:
        score = 100 * must_ratio
    elif jd.nice_to_have_skills:
        score = 100 * nice_ratio
    else:
        score = 100.0

    return KeywordScore(
        score=score,
        must_hit=must_hit,
        nice_hit=nice_hit,
        must_ratio=must_ratio,
        nice_ratio=nice_ratio,
    )


def compute_final_score(
    keyword_score_value: float,
    llm_fit_score: float,
    experience_years: float,
    min_experience_years: int,
) -> float:
    """Blend keyword and LLM scores, then apply the experience penalty.

    The result is not rounded; callers round for display and CSV output.
    """
    final = 0.7 * keyword_score_value + 0.3 * llm_fit_score
    if experience_years < min_experience_years:
        final *= BELOW_EXPERIENCE_PENALTY
    return final
