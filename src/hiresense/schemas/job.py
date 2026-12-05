"""Schemas for structured job-description extraction."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class JDKeywords(BaseModel):
    """Hiring requirements extracted from a job description.

    ``extra="forbid"`` produces ``additionalProperties: false`` in the JSON
    schema, which Groq's strict structured-output mode requires.
    """

    model_config = ConfigDict(extra="forbid")

    job_title: str = Field(..., description="Job title in the JD")
    must_have_skills: list[str] = Field(
        ..., description="Mandatory skills/technologies/tools"
    )
    nice_to_have_skills: list[str] = Field(
        ..., description="Optional / preferred skills"
    )
    min_experience_years: int = Field(
        ..., description="Minimum years of experience required, 0 if not stated"
    )
