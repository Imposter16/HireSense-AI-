"""Schemas for resume extraction and the final ranked screening result."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class EmploymentEntry(BaseModel):
    """One role explicitly stated in the resume, with supporting evidence.

    ``extra="forbid"`` keeps the JSON schema strict-compatible for Groq. Every
    field is required; the model returns an empty string when the resume does
    not state a value, and :mod:`hiresense.services.screening_service` drops
    entries that have no evidence.
    """

    model_config = ConfigDict(extra="forbid")

    title: str = Field(..., description="Job title as stated in the resume")
    company: str = Field(
        ..., description="Employer name as stated, empty string if not stated"
    )
    period: str = Field(
        ...,
        description=(
            "Dates as stated, e.g. 'Jan 2021 - Present', empty string if the "
            "resume gives no dates"
        ),
    )
    evidence: str = Field(
        ...,
        description=(
            "A short verbatim quote from the resume that supports this role. "
            "Never paraphrase or invent."
        ),
    )


class ResumeInfo(BaseModel):
    """Facts extracted from a single resume by the LLM.

    Field descriptions are part of the JSON schema sent to Groq, so keep them
    aligned with the prompt in :mod:`hiresense.services.screening_service`.
    """

    model_config = ConfigDict(extra="forbid")

    candidate_name: str = Field(
        ..., description="Full name of the candidate, empty string if not found"
    )
    email: str = Field(..., description="Email address, empty string if not found")
    phone: str = Field(..., description="Mobile number, empty string if not found")
    total_experience_years: float = Field(
        ..., description="Total years of professional experience, 0 if fresher"
    )
    fit_score: int = Field(
        ..., description="0-100 overall fit of this resume for the job description"
    )
    fit_reason: str = Field(
        ..., description="One short sentence explaining the fit score"
    )
    employment_history: list[EmploymentEntry] = Field(
        ...,
        description=(
            "Roles the resume explicitly states, most recent first. Include an "
            "entry only when the resume text supports it and quote that text "
            "as evidence. Use an empty list when no roles are stated; never "
            "infer or invent employment history."
        ),
    )


class ScreeningResult(BaseModel):
    """One row of the ranked output, matching the CSV export column order.

    ``employment_history`` is stored locally for the candidate profile but is
    not part of the CSV export.
    """

    file: str
    name: str
    phone: str
    email: str
    experience_years: float
    keyword_score: float
    llm_score: int
    final_score: float
    matched_must_have: str
    matched_nice_to_have: str
    reason: str
    employment_history: list[EmploymentEntry] = Field(default_factory=list)
