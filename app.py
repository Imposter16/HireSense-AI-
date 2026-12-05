"""HireSense AI Streamlit entry point.

Run with:

    uv run streamlit run app.py

The UI only renders. Persistence and job logic live in ``hiresense.services``
and ``hiresense.store``.
"""

from __future__ import annotations

import sys
from pathlib import Path

try:
    from hiresense.store import HireSenseStore
    from hiresense.ui import components, theme
    from hiresense.ui.candidates_page import render as render_candidates
    from hiresense.ui.dashboard_page import render as render_dashboard
    from hiresense.ui.jobs_page import render as render_jobs
    from hiresense.ui.privacy_page import render as render_privacy
    from hiresense.ui.screening_page import render as render_screening
except ModuleNotFoundError:  # running from a checkout without an install
    sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))
    from hiresense.store import HireSenseStore
    from hiresense.ui import components, theme
    from hiresense.ui.candidates_page import render as render_candidates
    from hiresense.ui.dashboard_page import render as render_dashboard
    from hiresense.ui.jobs_page import render as render_jobs
    from hiresense.ui.privacy_page import render as render_privacy
    from hiresense.ui.screening_page import render as render_screening

import streamlit as st

st.set_page_config(
    page_title="HireSense AI · HR workspace",
    page_icon="💼",
    layout="wide",
    initial_sidebar_state="expanded",
)

DEFAULT_STATE = {
    "page": "Dashboard",
    "job_view": None,
    "job_edit": None,
    "confirm_archive": None,
    "confirm_delete_job": None,
    "form_nonce": 0,
    "flash": None,
}


def _ensure_state() -> None:
    for key, value in DEFAULT_STATE.items():
        if key not in st.session_state:
            st.session_state[key] = value


def _sidebar() -> None:
    with st.sidebar:
        st.markdown(
            '<div class="hs-brand">'
            '<div class="hs-logo">H</div>'
            '<div><div class="hs-brand-name">HireSense AI</div>'
            '<div class="hs-brand-sub">HR workspace</div></div>'
            "</div>",
            unsafe_allow_html=True,
        )
        st.markdown(
            '<div class="hs-nav-label">Workspace</div>',
            unsafe_allow_html=True,
        )

        nav_items = (
            ("▦  Dashboard", "Dashboard"),
            ("◈  Screening", "Screening"),
            ("◉  Candidates", "Candidates"),
            ("▤  Job Management", "Jobs"),
            ("◇  Privacy & data", "Privacy"),
        )
        for label, page in nav_items:
            active = st.session_state.page == page
            if st.button(
                label,
                key=f"nav_{page}",
                type="primary" if active else "secondary",
                use_container_width=True,
            ):
                if not active:
                    st.session_state.page = page
                    st.rerun()

        st.markdown(
            '<div class="hs-sidebar-card">'
            '<div class="hs-sidebar-card-title">Local workspace</div>'
            '<div class="hs-sidebar-card-body">Jobs, candidates and screening '
            "results stay in a local SQLite database. Resume text is sent to "
            "Groq only when screening runs.</div>"
            "</div>",
            unsafe_allow_html=True,
        )
        st.markdown(
            '<div class="hs-sidebar-foot">HireSense AI · v0.1<br>'
            "Single-user MVP</div>",
            unsafe_allow_html=True,
        )


def main() -> None:
    theme.inject()
    _ensure_state()
    _sidebar()

    try:
        store = HireSenseStore()
    except Exception:  # noqa: BLE001 - show a usable error instead of a trace
        st.error(
            "HireSense could not open the local workspace. Check that the "
            "data folder is writable, then reload the page."
        )
        st.stop()

    components.render_flash()

    if st.session_state.page == "Jobs":
        render_jobs(store)
    elif st.session_state.page == "Screening":
        render_screening(store)
    elif st.session_state.page == "Candidates":
        render_candidates(store)
    elif st.session_state.page == "Privacy":
        render_privacy(store)
    else:
        render_dashboard(store)


main()
