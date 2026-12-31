"""Regression coverage for PostgreSQL's dictionary-style result rows."""

from contextlib import contextmanager

from hiresense.repositories import (
    CandidateRepository,
    JobRepository,
    ResumeFileRepository,
    ScreeningRepository,
)
from hiresense.services.dashboard_service import DashboardService


class _DictionaryRowDB:
    workspace_id = "a" * 64

    @contextmanager
    def connection(self):
        yield self

    def execute(self, query, parameters):
        assert "AS record_count" in query
        assert "workspace_id = ?" in query
        assert self.workspace_id in parameters
        return self

    def fetchone(self):
        return {"record_count": 7}


def test_dashboard_and_repository_counts_accept_postgres_dict_rows():
    db = _DictionaryRowDB()
    jobs = JobRepository(db)
    metrics = DashboardService(db, jobs).metrics()

    assert metrics.resumes_screened == 7
    assert metrics.active_jobs == 7
    assert metrics.shortlisted == 7
    assert metrics.awaiting_review == 7
    assert jobs.active_count() == 7
    assert jobs.count() == 7
    assert CandidateRepository(db).count() == 7
    assert ResumeFileRepository(db).count_by_stored_path("synthetic.pdf") == 7
    assert ScreeningRepository(db).count() == 7
