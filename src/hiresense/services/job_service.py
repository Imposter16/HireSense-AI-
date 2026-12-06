"""Job management rules used by the Streamlit pages.

The UI only collects values and renders results; validation, skill parsing,
archive state and resume counts live here so they can be tested without
Streamlit.
"""

from __future__ import annotations

import re

from hiresense.db import Database
from hiresense.repositories import JobRepository
from hiresense.schemas.job import JDKeywords
from hiresense.schemas.records import JobRecord, JobSummary

EMPLOYMENT_TYPES: tuple[str, ...] = (
    "Full-time",
    "Part-time",
    "Contract",
    "Internship",
    "Temporary",
)

MAX_JD_BYTES = 512 * 1024


class JobValidationError(ValueError):
    """Raised when a job form value is invalid."""


def parse_skills(value: str) -> list[str]:
    """Split comma/semicolon/newline separated skills, trim and dedupe."""
    seen: set[str] = set()
    skills: list[str] = []
    for part in re.split(r"[,;\n]+", value or ""):
        skill = part.strip()
        if not skill:
            continue
        key = skill.casefold()
        if key in seen:
            continue
        seen.add(key)
        skills.append(skill)
    return skills


def format_skills(skills: list[str]) -> str:
    """Format a skill list for display in a text area."""
    return ", ".join(skills)


class JobService:
    """Application logic for creating, editing and archiving jobs."""

    def __init__(self, database: Database, jobs: JobRepository) -> None:
        self._db = database
        self._jobs = jobs

    def list_jobs(self, *, include_archived: bool = False) -> list[JobSummary]:
        counts = self._resume_counts()
        return [
            JobSummary(job=job, resume_count=counts.get(job.id, 0))
            for job in self._jobs.list(include_archived=include_archived)
        ]

    def get_job(self, job_id: int) -> JobRecord | None:
        return self._jobs.get(job_id)

    def get_job_summary(self, job_id: int) -> JobSummary | None:
        job = self._jobs.get(job_id)
        if job is None:
            return None
        return JobSummary(
            job=job, resume_count=self._resume_counts().get(job.id, 0)
        )

    def create_job(
        self,
        *,
        title: str,
        description: str,
        must_have_skills: str,
        nice_to_have_skills: str,
        min_experience_years: int | None = None,
        location: str = "",
        employment_type: str = "",
    ) -> JobRecord:
        cleaned = self._validate(
            title=title,
            description=description,
            min_experience_years=min_experience_years,
            location=location,
            employment_type=employment_type,
        )
        jd = JDKeywords(
            job_title=cleaned["title"],
            must_have_skills=parse_skills(must_have_skills),
            nice_to_have_skills=parse_skills(nice_to_have_skills),
            min_experience_years=cleaned["min_experience_years"],
        )
        return self._jobs.create(
            jd,
            cleaned["description"],
            location=cleaned["location"],
            employment_type=cleaned["employment_type"],
        )

    def update_job(
        self,
        job_id: int,
        *,
        title: str,
        description: str,
        must_have_skills: str,
        nice_to_have_skills: str,
        min_experience_years: int | None = None,
        location: str = "",
        employment_type: str = "",
    ) -> JobRecord:
        if self._jobs.get(job_id) is None:
            raise JobValidationError("That job no longer exists.")
        cleaned = self._validate(
            title=title,
            description=description,
            min_experience_years=min_experience_years,
            location=location,
            employment_type=employment_type,
        )
        updated = self._jobs.update(
            job_id,
            title=cleaned["title"],
            description=cleaned["description"],
            must_have_skills=parse_skills(must_have_skills),
            nice_to_have_skills=parse_skills(nice_to_have_skills),
            min_experience_years=cleaned["min_experience_years"],
            location=cleaned["location"],
            employment_type=cleaned["employment_type"],
        )
        if updated is None:  # pragma: no cover - guarded above
            raise JobValidationError("That job no longer exists.")
        return updated

    def archive_job(self, job_id: int) -> bool:
        return self._jobs.archive(job_id) is not None

    def restore_job(self, job_id: int) -> bool:
        return self._jobs.restore(job_id) is not None

    @staticmethod
    def read_txt_upload(uploaded: object) -> str:
        """Read a small ``.txt`` job description without claiming DOCX/OCR.

        Args:
            uploaded: Streamlit ``UploadedFile``-like object with ``name`` and
                ``read()``.

        Raises:
            JobValidationError: wrong extension, too large, empty or unreadable.
        """
        name = str(getattr(uploaded, "name", "") or "")
        if name and not name.lower().endswith(".txt"):
            raise JobValidationError(
                "Only .txt job descriptions are supported. Paste the text for "
                "other formats."
            )
        try:
            data = uploaded.read()  # type: ignore[attr-defined]
        except Exception as exc:  # noqa: BLE001 - surface a friendly message
            raise JobValidationError("Could not read the uploaded file.") from exc
        if isinstance(data, str):
            raw = data.encode("utf-8")
        else:
            raw = bytes(data)
        if len(raw) > MAX_JD_BYTES:
            raise JobValidationError(
                "That .txt file is larger than 512 KB. Paste only the job "
                "description."
            )
        for encoding in ("utf-8-sig", "utf-16", "latin-1"):
            try:
                text = raw.decode(encoding)
                break
            except UnicodeDecodeError:
                continue
        else:  # pragma: no cover - latin-1 decodes any byte sequence
            raise JobValidationError("Could not decode that text file.")
        text = text.replace("\x00", "").strip()
        if not text:
            raise JobValidationError("The uploaded .txt file is empty.")
        return text

    def _resume_counts(self) -> dict[int, int]:
        with self._db.connection() as connection:
            rows = connection.execute(
                """
                SELECT job_id, COUNT(DISTINCT resume_file_id) AS resume_count
                FROM screening_results
                WHERE workspace_id = ?
                GROUP BY job_id
                """,
                (self._db.workspace_id,),
            ).fetchall()
        return {
            int(row["job_id"]): int(row["resume_count"]) for row in rows
        }

    @staticmethod
    def _validate(
        *,
        title: str,
        description: str,
        min_experience_years: int | None,
        location: str,
        employment_type: str,
    ) -> dict:
        clean_title = (title or "").strip()
        if not clean_title:
            raise JobValidationError("Add a job title.")
        if len(clean_title) > 200:
            raise JobValidationError("Keep the job title under 200 characters.")

        clean_description = (description or "").strip()
        if not clean_description:
            raise JobValidationError(
                "Add a job description so resumes have something to be "
                "screened against."
            )

        experience = 0 if min_experience_years is None else int(
            min_experience_years
        )
        if experience < 0:
            raise JobValidationError("Minimum experience cannot be negative.")

        clean_location = (location or "").strip()
        if len(clean_location) > 200:
            raise JobValidationError("Keep the location under 200 characters.")

        clean_type = (employment_type or "").strip()
        if clean_type and clean_type not in EMPLOYMENT_TYPES:
            raise JobValidationError("Choose a valid employment type.")

        return {
            "title": clean_title,
            "description": clean_description,
            "min_experience_years": experience,
            "location": clean_location,
            "employment_type": clean_type,
        }
