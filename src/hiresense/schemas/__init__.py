"""Pydantic schemas shared by the screening services and the future UI."""

from hiresense.schemas.candidate import ResumeInfo, ScreeningResult
from hiresense.schemas.job import JDKeywords
from hiresense.schemas.records import (
    CandidateIntake,
    CandidateRecord,
    DuplicateDecision,
    DuplicateDecisionRecord,
    DuplicateMatch,
    DuplicateReport,
    JobRecord,
    JobSummary,
    ResumeFileRecord,
    ReviewStatus,
    ScreeningRecord,
)

__all__ = [
    "CandidateIntake",
    "CandidateRecord",
    "DuplicateDecision",
    "DuplicateDecisionRecord",
    "DuplicateMatch",
    "DuplicateReport",
    "JDKeywords",
    "JobRecord",
    "JobSummary",
    "ResumeFileRecord",
    "ResumeInfo",
    "ReviewStatus",
    "ScreeningRecord",
    "ScreeningResult",
]
