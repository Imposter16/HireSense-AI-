"""Candidate ranking and profile reads for the HR workspace.

Rankings are built from locally persisted screening results, joined with the
candidate, job and resume-file records. Nothing here calls an LLM: scores and
AI explanations are read exactly as they were saved, so changing a review
status or a note never alters them.

Missing must-have skills are derived by comparing the skills stored as matched
during screening with the job's current must-have list. They are shown as
"not found in the resume", never as a judgement about the candidate.
"""

from __future__ import annotations

from enum import Enum
from pathlib import Path
from typing import Iterable

from pydantic import BaseModel, Field

from hiresense.repositories import (
    CandidateRepository,
    JobRepository,
    ResumeFileRepository,
    ScreeningRepository,
)
from hiresense.schemas.candidate import EmploymentEntry
from hiresense.schemas.records import (
    CandidateRecord,
    JobRecord,
    ResumeFileRecord,
    ReviewStatus,
    ScreeningRecord,
)
from hiresense.services.storage_service import ResumeStorage, StorageError

SORT_OPTIONS: tuple[str, ...] = ("Final score", "Candidate name", "Experience")

MIN_COMPARISON = 2
MAX_COMPARISON = 3


class ComparisonError(ValueError):
    """Raised when a comparison selection is not 2-3 candidates from a job."""


class HistoryState(str, Enum):
    """Whether employment history was part of the extraction for a screening."""

    CAPTURED = "captured"
    NOT_CAPTURED = "not_captured"


class ExperienceEstimate(BaseModel):
    """The stored experience estimate plus how far it can be trusted."""

    years: float
    basis: str
    uncertainty: str
    explanation: str


class CandidateRanking(BaseModel):
    """One candidate's persisted screening for a job, ready to display."""

    candidate: CandidateRecord
    screening: ScreeningRecord
    job: JobRecord
    resume_file: ResumeFileRecord
    matched_must_have: list[str] = Field(default_factory=list)
    missing_must_have: list[str] = Field(default_factory=list)
    matched_nice_to_have: list[str] = Field(default_factory=list)


class CandidateProfile(BaseModel):
    """Everything the candidate profile screen shows for one job."""

    candidate: CandidateRecord
    screening: ScreeningRecord
    job: JobRecord
    resume_file: ResumeFileRecord
    matched_must_have: list[str] = Field(default_factory=list)
    missing_must_have: list[str] = Field(default_factory=list)
    matched_nice_to_have: list[str] = Field(default_factory=list)
    experience: ExperienceEstimate
    employment_history: list[EmploymentEntry] = Field(default_factory=list)
    history_state: HistoryState
    name_is_fallback: bool = False
    pdf_available: bool = False


class RankingService:
    """Read rankings/profiles and apply HR-only review changes."""

    def __init__(
        self,
        jobs: JobRepository,
        candidates: CandidateRepository,
        files: ResumeFileRepository,
        screenings: ScreeningRepository,
        storage: ResumeStorage,
    ) -> None:
        self._jobs = jobs
        self._candidates = candidates
        self._files = files
        self._screenings = screenings
        self._storage = storage

    @classmethod
    def from_store(cls, store) -> "RankingService":
        """Build the service from a :class:`hiresense.store.HireSenseStore`."""
        return cls(
            store.jobs,
            store.candidates,
            store.files,
            store.screenings,
            store.storage,
        )

    # ------------------------------------------------------------- retrieval
    def rankings(self, job_id: int) -> list[CandidateRanking]:
        """Return every persisted candidate result for one job.

        Rows are ordered by final score, highest first, matching the default
        ranking order. Screenings whose candidate or file record has vanished
        are skipped instead of showing partial data.
        """
        job = self._jobs.get(job_id)
        if job is None:
            return []

        rows: list[CandidateRanking] = []
        for screening in self._screenings.list_for_job(job_id):
            candidate = self._candidates.get(screening.candidate_id)
            resume_file = self._files.get(screening.resume_file_id)
            if candidate is None or resume_file is None:
                continue
            rows.append(
                self._ranking(job, candidate, screening, resume_file)
            )
        return rows

    def profile(
        self, candidate_id: int, job_id: int
    ) -> CandidateProfile | None:
        """Return the profile for one candidate screened against one job.

        Returns ``None`` when the candidate, job or screening no longer
        exists. The latest saved screening for the pair is used.
        """
        job = self._jobs.get(job_id)
        candidate = self._candidates.get(candidate_id)
        if job is None or candidate is None:
            return None

        matching = [
            screening
            for screening in self._screenings.list_for_candidate(candidate_id)
            if screening.job_id == job_id
        ]
        if not matching:
            return None
        screening = matching[0]
        resume_file = self._files.get(screening.resume_file_id)
        if resume_file is None:
            return None

        ranking = self._ranking(job, candidate, screening, resume_file)
        return CandidateProfile(
            candidate=candidate,
            screening=screening,
            job=job,
            resume_file=resume_file,
            matched_must_have=ranking.matched_must_have,
            missing_must_have=ranking.missing_must_have,
            matched_nice_to_have=ranking.matched_nice_to_have,
            experience=self.experience_estimate(screening),
            employment_history=list(screening.employment_history),
            history_state=(
                HistoryState.CAPTURED
                if screening.employment_history_extracted
                else HistoryState.NOT_CAPTURED
            ),
            name_is_fallback=self._name_is_fallback(candidate, resume_file),
            pdf_available=self.pdf_available(resume_file),
        )

    def pdf_path(self, resume_file: ResumeFileRecord) -> Path | None:
        """Return a local path when storage is local; cloud storage has none."""
        owned_file = self._owned_resume_file(resume_file)
        if owned_file is None:
            return None
        try:
            path = self._storage.resolve(owned_file.stored_path)
        except StorageError:
            return None
        return path if path.is_file() else None

    def pdf_available(self, resume_file: ResumeFileRecord) -> bool:
        """Check availability within this workspace's private storage."""
        owned_file = self._owned_resume_file(resume_file)
        if owned_file is None:
            return False
        try:
            return self._storage.exists(owned_file.stored_path)
        except StorageError:
            return False

    def read_resume_bytes(self, resume_file: ResumeFileRecord) -> bytes:
        """Authorize and read one PDF from this workspace's storage."""
        owned_file = self._owned_resume_file(resume_file)
        if owned_file is None:
            raise PermissionError("The resume file is not in this workspace.")
        if not self.pdf_available(owned_file):
            raise StorageError("The stored resume is unavailable.")
        return self._storage.read_bytes(owned_file.stored_path)

    def _owned_resume_file(
        self, resume_file: ResumeFileRecord
    ) -> ResumeFileRecord | None:
        """Resolve a file record through this workspace's repository."""
        return self._files.get(resume_file.id)

    # --------------------------------------------------------------- filters
    @staticmethod
    def filter_rankings(
        rows: Iterable[CandidateRanking],
        *,
        search: str = "",
        statuses: Iterable[ReviewStatus] | None = None,
        min_score: float | None = None,
        max_score: float | None = None,
    ) -> list[CandidateRanking]:
        """Filter rankings by text search, review status and score range.

        Search is case-insensitive across name, email and phone. An empty
        status selection means "all statuses"; omitted score bounds mean "no
        bound". Filters never change the underlying records.
        """
        needle = search.strip().casefold()
        wanted = {status.value for status in statuses or ()}
        result = []
        for row in rows:
            candidate = row.candidate
            if needle and not any(
                needle in value.casefold()
                for value in (
                    candidate.name,
                    candidate.email,
                    candidate.phone,
                )
            ):
                continue
            if wanted and candidate.review_status.value not in wanted:
                continue
            score = row.screening.final_score
            if min_score is not None and score < min_score:
                continue
            if max_score is not None and score > max_score:
                continue
            result.append(row)
        return result

    @staticmethod
    def comparison_rows(
        rows: Iterable[CandidateRanking],
        candidate_ids: Iterable[int],
    ) -> list[CandidateRanking]:
        """Return 2-3 selected candidates in the order HR chose them.

        Duplicate ids are ignored. The selection must contain between
        :data:`MIN_COMPARISON` and :data:`MAX_COMPARISON` distinct candidates,
        all from the supplied ranking (which is always one job).
        """
        by_id = {row.candidate.id: row for row in rows}
        ordered: list[int] = []
        for candidate_id in candidate_ids:
            if candidate_id not in ordered:
                ordered.append(candidate_id)
        if not MIN_COMPARISON <= len(ordered) <= MAX_COMPARISON:
            raise ComparisonError(
                f"Select {MIN_COMPARISON} or {MAX_COMPARISON} candidates to "
                "compare."
            )
        missing = [
            candidate_id for candidate_id in ordered if candidate_id not in by_id
        ]
        if missing:
            raise ComparisonError(
                "Those candidates are not part of this job's ranking. "
                "Refresh the page and select them again."
            )
        return [by_id[candidate_id] for candidate_id in ordered]

    @staticmethod
    def sort_rankings(
        rows: Iterable[CandidateRanking],
        *,
        sort_by: str = "Final score",
        descending: bool = True,
    ) -> list[CandidateRanking]:
        """Sort rankings by final score, candidate name or experience.

        Name sort is case-insensitive and always ascending-friendly; the
        ``descending`` flag applies to every supported sort. Ties fall back to
        the candidate name so the order stays stable.
        """
        rows = list(rows)
        if sort_by == "Candidate name":
            key = lambda row: (
                row.candidate.name.casefold(),
                row.candidate.id,
            )
        elif sort_by == "Experience":
            key = lambda row: (
                row.screening.experience_years,
                row.candidate.name.casefold(),
                row.candidate.id,
            )
        else:
            key = lambda row: (
                row.screening.final_score,
                row.candidate.name.casefold(),
                row.candidate.id,
            )
        return sorted(rows, key=key, reverse=descending)

    @staticmethod
    def status_counts(
        rows: Iterable[CandidateRanking],
    ) -> dict[ReviewStatus, int]:
        """Count candidates per review status for the filter summary."""
        counts = {status: 0 for status in ReviewStatus}
        for row in rows:
            counts[row.candidate.review_status] += 1
        return counts

    # ---------------------------------------------------------------- review
    def update_status(
        self, candidate_id: int, status: ReviewStatus | str
    ) -> CandidateRecord | None:
        """Set the manual review status without touching any AI score.

        Only the candidate row is updated. Screening results, score
        components and the AI explanation are left exactly as saved.
        """
        value = status if isinstance(status, ReviewStatus) else ReviewStatus(status)
        return self._candidates.update_review(candidate_id, value)

    def update_notes(
        self, candidate_id: int, notes: str
    ) -> CandidateRecord | None:
        """Save HR notes for a candidate. AI fields are not touched."""
        return self._candidates.update_notes(candidate_id, notes)

    # --------------------------------------------------------------- helpers
    def _ranking(
        self,
        job: JobRecord,
        candidate: CandidateRecord,
        screening: ScreeningRecord,
        resume_file: ResumeFileRecord,
    ) -> CandidateRanking:
        matched = list(screening.matched_must_have)
        matched_keys = {skill.casefold() for skill in matched}
        missing = [
            skill
            for skill in job.must_have_skills
            if skill.casefold() not in matched_keys
        ]
        return CandidateRanking(
            candidate=candidate,
            screening=screening,
            job=job,
            resume_file=resume_file,
            matched_must_have=matched,
            missing_must_have=missing,
            matched_nice_to_have=list(screening.matched_nice_to_have),
        )

    @staticmethod
    def experience_estimate(screening: ScreeningRecord) -> ExperienceEstimate:
        """Return the stored experience estimate with its uncertainty."""
        history = screening.employment_history
        years = screening.experience_years
        basis = "AI estimate from the resume text"
        if not screening.employment_history_extracted:
            return ExperienceEstimate(
                years=years,
                basis=basis,
                uncertainty="Unverified",
                explanation=(
                    "Employment history was not captured for this screening, "
                    "so the estimate could not be cross-checked."
                ),
            )
        dated = [entry for entry in history if entry.period.strip()]
        if history and dated:
            return ExperienceEstimate(
                years=years,
                basis=basis,
                uncertainty="Lower",
                explanation=(
                    f"Cross-checked against {len(dated)} dated role(s) "
                    "extracted from the resume."
                ),
            )
        if history:
            return ExperienceEstimate(
                years=years,
                basis=basis,
                uncertainty="Medium",
                explanation=(
                    "Roles were extracted, but their dates were not all "
                    "stated, so the total could not be verified."
                ),
            )
        return ExperienceEstimate(
            years=years,
            basis=basis,
            uncertainty="Higher",
            explanation=(
                "No employment history was found in the resume, so the "
                "estimate comes from the rest of the text and is approximate."
            ),
        )

    @staticmethod
    def _name_is_fallback(
        candidate: CandidateRecord, resume_file: ResumeFileRecord
    ) -> bool:
        stem = Path(resume_file.original_filename).stem.strip()
        return bool(stem) and candidate.name.strip().casefold() == stem.casefold()
