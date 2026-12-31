"""Dashboard data assembled from the configured workspace database.

The dashboard never uses demo figures: every value is a query against the
configured database. No Streamlit imports live here, so the numbers can be tested
without the UI.
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from hiresense.db import Database
from hiresense.repositories import JobRepository
from hiresense.schemas.records import JobSummary, ReviewStatus


class DashboardMetrics(BaseModel):
    """The four headline numbers shown on the dashboard."""

    resumes_screened: int = 0
    active_jobs: int = 0
    shortlisted: int = 0
    awaiting_review: int = 0


class ScreeningActivity(BaseModel):
    """One recent screening row for the dashboard table."""

    candidate_name: str
    job_title: str
    final_score: float
    review_status: ReviewStatus
    created_at: str


class DashboardData(BaseModel):
    """Everything the dashboard needs for one render."""

    metrics: DashboardMetrics = Field(default_factory=DashboardMetrics)
    recent_activity: list[ScreeningActivity] = Field(default_factory=list)
    recent_jobs: list[JobSummary] = Field(default_factory=list)

    @property
    def is_empty(self) -> bool:
        return (
            self.metrics.resumes_screened == 0
            and self.metrics.active_jobs == 0
            and self.metrics.shortlisted == 0
            and self.metrics.awaiting_review == 0
        )


class DashboardService:
    """Read-only queries for the HR dashboard."""

    def __init__(self, database: Database, jobs: JobRepository) -> None:
        self._db = database
        self._jobs = jobs

    def load(self, *, activity_limit: int = 6) -> DashboardData:
        return DashboardData(
            metrics=self.metrics(),
            recent_activity=self.recent_activity(limit=activity_limit),
            recent_jobs=self.recent_jobs(limit=4),
        )

    def metrics(self) -> DashboardMetrics:
        with self._db.connection() as connection:
            resumes = int(
                connection.execute(
                    """
                    SELECT COUNT(DISTINCT resume_file_id) AS record_count
                    FROM screening_results
                    WHERE workspace_id = ?
                    """,
                    (self._db.workspace_id,),
                ).fetchone()["record_count"]
            )
            active_jobs = int(
                connection.execute(
                    "SELECT COUNT(*) AS record_count FROM jobs "
                    "WHERE workspace_id = ? AND archived_at IS NULL",
                    (self._db.workspace_id,),
                ).fetchone()["record_count"]
            )
            shortlisted = int(
                connection.execute(
                    "SELECT COUNT(*) AS record_count FROM candidates "
                    "WHERE workspace_id = ? AND review_status = ?",
                    (
                        self._db.workspace_id,
                        ReviewStatus.SHORTLISTED.value,
                    ),
                ).fetchone()["record_count"]
            )
            awaiting = int(
                connection.execute(
                    "SELECT COUNT(*) AS record_count FROM candidates "
                    "WHERE workspace_id = ? AND review_status = ?",
                    (
                        self._db.workspace_id,
                        ReviewStatus.NEEDS_REVIEW.value,
                    ),
                ).fetchone()["record_count"]
            )
        return DashboardMetrics(
            resumes_screened=resumes,
            active_jobs=active_jobs,
            shortlisted=shortlisted,
            awaiting_review=awaiting,
        )

    def recent_activity(self, *, limit: int = 6) -> list[ScreeningActivity]:
        with self._db.connection() as connection:
            rows = connection.execute(
                """
                SELECT c.name AS candidate_name,
                       j.title AS job_title,
                       s.final_score AS final_score,
                       c.review_status AS review_status,
                       s.created_at AS created_at
                FROM screening_results s
                JOIN candidates c
                    ON c.id = s.candidate_id
                   AND c.workspace_id = s.workspace_id
                JOIN jobs j
                    ON j.id = s.job_id
                   AND j.workspace_id = s.workspace_id
                WHERE s.workspace_id = ?
                ORDER BY s.created_at DESC, s.id DESC
                LIMIT ?
                """,
                (self._db.workspace_id, limit),
            ).fetchall()
        return [
            ScreeningActivity(
                candidate_name=row["candidate_name"],
                job_title=row["job_title"],
                final_score=float(row["final_score"]),
                review_status=ReviewStatus(row["review_status"]),
                created_at=row["created_at"],
            )
            for row in rows
        ]

    def recent_jobs(self, *, limit: int = 4) -> list[JobSummary]:
        jobs = self._jobs.list()[:limit]
        counts = self._resume_counts()
        return [
            JobSummary(job=job, resume_count=counts.get(job.id, 0))
            for job in jobs
        ]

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
