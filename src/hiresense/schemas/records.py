"""Models for locally persisted jobs, candidates, files and results."""

from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, Field

from hiresense.schemas.candidate import EmploymentEntry


class ReviewStatus(str, Enum):
    """HR review state for a candidate."""

    NEEDS_REVIEW = "Needs Review"
    SHORTLISTED = "Shortlisted"
    REJECTED = "Rejected"
    ON_HOLD = "On Hold"


class DuplicateDecision(str, Enum):
    """An explicit HR decision about a probable duplicate."""

    LINKED = "linked"
    IGNORED = "ignored"


class JobRecord(BaseModel):
    """A persisted job and its extracted requirements."""

    id: int
    title: str
    description: str
    must_have_skills: list[str] = Field(default_factory=list)
    nice_to_have_skills: list[str] = Field(default_factory=list)
    min_experience_years: int = 0
    created_at: str
    location: str = ""
    employment_type: str = ""
    archived_at: str | None = None

    @property
    def is_archived(self) -> bool:
        return self.archived_at is not None


class JobSummary(BaseModel):
    """A job plus the number of distinct resumes screened against it."""

    job: JobRecord
    resume_count: int = 0


class CandidateRecord(BaseModel):
    """A candidate, including review state and optional HR notes."""

    id: int
    name: str
    email: str = ""
    phone: str = ""
    review_status: ReviewStatus = ReviewStatus.NEEDS_REVIEW
    notes: str = ""
    created_at: str
    updated_at: str


class ResumeFileRecord(BaseModel):
    """Metadata for one uploaded PDF and its safe relative local path."""

    id: int
    candidate_id: int
    original_filename: str
    stored_path: str
    sha256: str
    size_bytes: int
    page_count: int | None = None
    created_at: str


class ScreeningRecord(BaseModel):
    """A persisted screening result with its score components."""

    id: int
    job_id: int
    candidate_id: int
    resume_file_id: int
    experience_years: float
    keyword_score: float
    llm_score: int
    final_score: float
    matched_must_have: list[str] = Field(default_factory=list)
    matched_nice_to_have: list[str] = Field(default_factory=list)
    reason: str
    employment_history: list[EmploymentEntry] = Field(default_factory=list)
    employment_history_extracted: bool = False
    created_at: str


class DuplicateMatch(BaseModel):
    """One candidate that looks like the same person or file."""

    candidate_id: int
    kinds: list[str] = Field(default_factory=list)
    reason: str


class DuplicateReport(BaseModel):
    """Duplicate findings for a candidate, including manual-review flags."""

    candidate_id: int
    matches: list[DuplicateMatch] = Field(default_factory=list)
    requires_manual_review: bool = False
    manual_review_reasons: list[str] = Field(default_factory=list)


class DuplicateDecisionRecord(BaseModel):
    """An HR decision to link or ignore a probable duplicate pair."""

    id: int
    candidate_id: int
    matched_candidate_id: int
    decision: DuplicateDecision
    created_at: str


class CandidateIntake(BaseModel):
    """Everything returned when a resume is added to the local store."""

    candidate: CandidateRecord
    file: ResumeFileRecord
    duplicates: DuplicateReport
