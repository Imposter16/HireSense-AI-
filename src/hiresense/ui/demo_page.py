"""Read-only synthetic pages for managed mode before HR workflows are enabled."""

from __future__ import annotations

import streamlit as st

from hiresense.synthetic_demo import DEMO_CANDIDATES, DEMO_JOB


_PAGE_TITLES = {
    "Dashboard": "Dashboard",
    "Screening": "Screening",
    "Candidates": "Candidates",
    "Jobs": "Job Management",
    "Privacy": "Privacy & data",
}


def _render_candidate_rows(*, include_email: bool = False) -> None:
    for candidate in DEMO_CANDIDATES:
        details = f"{candidate.role} · {candidate.score}/100 · {candidate.status}"
        if include_email:
            details += f" · `{candidate.email}`"
        st.markdown(f"**{candidate.name}** · {details}")


def _render_dashboard() -> None:
    average_score = round(
        sum(candidate.score for candidate in DEMO_CANDIDATES)
        / len(DEMO_CANDIDATES)
    )
    left, middle, right = st.columns(3)
    left.metric("Sample jobs", "1")
    middle.metric("Fictional candidates", str(len(DEMO_CANDIDATES)))
    right.metric("Average sample score", f"{average_score}/100")

    st.subheader("Sample job")
    st.markdown(f"**{DEMO_JOB.title}** · {DEMO_JOB.status}")
    st.write(DEMO_JOB.description)

    st.subheader("Fictional screening results")
    _render_candidate_rows()


def _render_screening() -> None:
    st.subheader("Sample screening results")
    st.caption(
        "These scores are fixed fictional examples. Resume uploads, screening "
        "runs, and AI-provider calls are unavailable in this preview."
    )
    _render_candidate_rows()


def _render_candidates() -> None:
    st.subheader("Fictional candidate records")
    _render_candidate_rows(include_email=True)


def _render_jobs() -> None:
    st.subheader("Sample job")
    st.markdown(f"**{DEMO_JOB.title}** · {DEMO_JOB.status}")
    st.write(DEMO_JOB.description)
    st.caption("Job creation and editing are disabled in this synthetic preview.")


def _render_privacy() -> None:
    st.subheader("Privacy & data")
    st.info(
        "This preview uses immutable fictional records held in the application. "
        "It does not read or write a database or resume files. No real HR data "
        "is available here."
    )


_PAGE_RENDERERS = {
    "Dashboard": _render_dashboard,
    "Screening": _render_screening,
    "Candidates": _render_candidates,
    "Jobs": _render_jobs,
    "Privacy": _render_privacy,
}


def render() -> None:
    page = st.session_state.get("page", "Dashboard")
    page_title = _PAGE_TITLES.get(page, "Dashboard")
    st.title(page_title)
    st.info(
        "Read-only synthetic demo · Fictional sample records only. No database "
        "or file storage is opened, and uploads, mutations, exports, downloads, "
        "deletion, and AI-provider calls are unavailable."
    )
    _PAGE_RENDERERS.get(page, _render_dashboard)()
