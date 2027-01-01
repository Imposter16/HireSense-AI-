"""Dashboard screen: KPIs, recent activity and recent jobs."""

from __future__ import annotations

import streamlit as st

from hiresense.store import HireSenseStore
from hiresense.services.dashboard_service import DashboardService
from hiresense.ui import components


def _start_create_job() -> None:
    st.session_state.page = "Jobs"
    st.session_state.form_nonce = int(st.session_state.form_nonce) + 1
    st.session_state.job_edit = "new"
    st.session_state.job_view = None


def _start_screening() -> None:
    st.session_state.page = "Screening"
    st.session_state.screening_files = []
    st.session_state.screening_finished = False


def _open_job(job_id: int) -> None:
    st.session_state.page = "Jobs"
    st.session_state.job_view = job_id
    st.session_state.job_edit = None


def _quick_actions() -> None:
    st.markdown(
        "<div style='height:1.85rem'></div>", unsafe_allow_html=True
    )
    left, right = st.columns(2)
    with left:
        st.button(
            "Create job",
            type="primary",
            use_container_width=True,
            on_click=_start_create_job,
        )
    with right:
        st.button(
            "Screen resumes",
            use_container_width=True,
            on_click=_start_screening,
        )


def render(store: HireSenseStore) -> None:
    """Render the dashboard for the current user's workspace."""
    service = DashboardService(store.database, store.jobs)
    data = service.load()

    header, actions = st.columns([4.2, 2.1])
    with header:
        components.page_header(
            "Dashboard",
            "A clear view of your hiring pipeline. All figures come from the "
            "private HireSense workspace.",
            eyebrow="HIRING WORKSPACE",
        )
    with actions:
        _quick_actions()

    st.markdown("<div style='height:0.55rem'></div>", unsafe_allow_html=True)

    metrics = data.metrics
    columns = st.columns(4, gap="medium")
    cards = [
        (
            "Resumes screened",
            metrics.resumes_screened,
            "Unique resumes with a screening result",
        ),
        ("Active jobs", metrics.active_jobs, "Jobs not archived"),
        (
            "Shortlisted",
            metrics.shortlisted,
            "Candidates marked Shortlisted",
        ),
        (
            "Awaiting review",
            metrics.awaiting_review,
            "Candidates marked Needs Review",
        ),
    ]
    for column, (label, value, helper) in zip(columns, cards):
        with column:
            components.metric_card(label, value, helper)

    st.markdown("<div style='height:1.4rem'></div>", unsafe_allow_html=True)

    if data.is_empty:
        components.empty_state(
            "Your workspace is ready",
            "Create a job to start building your pipeline. Screening runs will "
            "appear here with candidate scores and review status.",
            icon="H",
        )
        button_column, _ = st.columns([1, 3])
        with button_column:
            st.button(
                "Create your first job",
                type="primary",
                use_container_width=True,
                on_click=_start_create_job,
            )
        return

    activity_column, jobs_column = st.columns([1.55, 1], gap="large")

    with activity_column:
        components.section_header(
            "Recent screening activity",
            "Latest results across all jobs",
        )
        st.markdown(
            "<div style='height:0.45rem'></div>", unsafe_allow_html=True
        )
        if data.recent_activity:
            components.activity_table(data.recent_activity)
        else:
            components.empty_state(
                "No screening activity yet",
                "Once resumes are screened against a job, the latest scores "
                "and review states will appear here.",
                icon="◎",
            )

    with jobs_column:
        components.section_header("Recent jobs", "Active job records")
        st.markdown(
            "<div style='height:0.45rem'></div>", unsafe_allow_html=True
        )
        if not data.recent_jobs:
            components.empty_state(
                "No active jobs",
                "Create or restore a job to see it here.",
                icon="▤",
            )
        else:
            for summary in data.recent_jobs:
                with st.container(border=True):
                    st.markdown(
                        '<div class="hs-job-title">'
                        + components.escape(summary.job.title)
                        + "</div>",
                        unsafe_allow_html=True,
                    )
                    meta = " · ".join(
                        part
                        for part in (
                            summary.job.location,
                            summary.job.employment_type,
                        )
                        if part
                    )
                    st.markdown(
                        '<div class="hs-job-meta">'
                        + components.escape(meta or "Location and type not set")
                        + "</div>",
                        unsafe_allow_html=True,
                    )
                    st.markdown(
                        '<div class="hs-job-count">'
                        + components.escape(
                            f"{summary.resume_count} resume"
                            + ("" if summary.resume_count == 1 else "s")
                            + " screened"
                        )
                        + "</div>",
                        unsafe_allow_html=True,
                    )
                    st.button(
                        "Open job",
                        key=f"dashboard_job_{summary.job.id}",
                        use_container_width=True,
                        on_click=_open_job,
                        args=(summary.job.id,),
                    )
