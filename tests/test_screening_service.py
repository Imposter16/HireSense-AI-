"""Tests for result assembly; no network calls are made."""

from __future__ import annotations

from pathlib import Path

import pytest

from hiresense.schemas.candidate import EmploymentEntry, ResumeInfo
from hiresense.schemas.job import JDKeywords
from hiresense.services.screening_service import build_result, extract_jd_keywords
from hiresense.services.scoring_service import keyword_score


def make_jd() -> JDKeywords:
    return JDKeywords(
        job_title="Junior Full Stack Developer",
        must_have_skills=["Java", "SQL"],
        nice_to_have_skills=["Docker"],
        min_experience_years=1,
    )


def make_info(**overrides: object) -> ResumeInfo:
    values: dict[str, object] = {
        "candidate_name": "Jane Doe",
        "email": "llm@example.com",
        "phone": "0000000000",
        "total_experience_years": 2.0,
        "fit_score": 70,
        "fit_reason": "Relevant backend experience.",
        "employment_history": [],
    }
    values.update(overrides)
    return ResumeInfo(**values)  # type: ignore[arg-type]


def test_build_result_prefers_regex_contacts_and_scores() -> None:
    text = "Jane Doe jane@example.com +91 98765 43210 Java SQL Docker"
    jd = make_jd()

    result = build_result(
        Path("resumes/jane.pdf"),
        make_info(),
        text,
        jd,
        keyword_score(jd, text),
    )

    assert result.file == "jane.pdf"
    assert result.phone == "+919876543210"
    assert result.email == "jane@example.com"
    assert result.keyword_score == pytest.approx(100.0)
    assert result.final_score == pytest.approx(91.0)


def test_build_result_falls_back_to_file_stem() -> None:
    result = build_result(
        Path("resumes/fallback_name.pdf"),
        make_info(candidate_name=""),
        "Java SQL",
        make_jd(),
        keyword_score(make_jd(), "Java SQL"),
    )

    assert result.name == "fallback_name"


def test_build_result_penalises_low_experience() -> None:
    jd = make_jd()
    text = "Java SQL Docker"

    result = build_result(
        Path("resume.pdf"),
        make_info(total_experience_years=0.0),
        text,
        jd,
        keyword_score(jd, text),
    )

    expected = (0.7 * 100.0 + 0.3 * 70) * 0.85
    assert result.final_score == pytest.approx(round(expected, 1))


def test_employment_history_requires_verbatim_resume_evidence() -> None:
    text = (
        "Backend Engineer at Example Corp (2022 - Present). Java SQL Docker."
    )
    jd = make_jd()
    info = make_info(
        employment_history=[
            EmploymentEntry(
                title="Backend Engineer",
                company="Example Corp",
                period="2022 - Present",
                evidence="Backend Engineer at Example Corp (2022 - Present)",
            ),
            EmploymentEntry(
                title="Chief Architect",
                company="Imaginary Inc",
                period="1999 - 2022",
                evidence="Chief Architect at Imaginary Inc",
            ),
        ]
    )

    result = build_result(
        Path("resume.pdf"), info, text, jd, keyword_score(jd, text)
    )

    assert len(result.employment_history) == 1
    assert result.employment_history[0].company == "Example Corp"


def test_empty_job_description_is_rejected_without_calling_llm() -> None:
    with pytest.raises(ValueError):
        extract_jd_keywords("   ")
