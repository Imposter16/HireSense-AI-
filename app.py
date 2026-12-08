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
    from hiresense import auth, config
    from hiresense.config import StorageConfigurationError
    from hiresense.store import HireSenseStore
    from hiresense.ui import components, theme
    from hiresense.ui.candidates_page import render as render_candidates
    from hiresense.ui.dashboard_page import render as render_dashboard
    from hiresense.ui.demo_page import render as render_demo
    from hiresense.ui.jobs_page import render as render_jobs
    from hiresense.ui.privacy_page import render as render_privacy
    from hiresense.ui.screening_page import render as render_screening
except ModuleNotFoundError:  # running from a checkout without an install
    sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))
    from hiresense import auth, config
    from hiresense.config import StorageConfigurationError
    from hiresense.store import HireSenseStore
    from hiresense.ui import components, theme
    from hiresense.ui.candidates_page import render as render_candidates
    from hiresense.ui.dashboard_page import render as render_dashboard
    from hiresense.ui.demo_page import render as render_demo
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


def _render_login() -> None:
    st.title("HireSense AI")
    st.warning(
        "Sign in with a Google account (Gmail or Google Workspace) to access "
        "your private HR workspace."
    )
    if auth.oidc_configuration_ready():
        if st.button("Continue with Google", type="primary"):
            st.login()
            st.stop()
    else:
        st.error(
            "Google sign-in is not configured. Configure Streamlit's standard "
            "OIDC [auth] settings in deployment secrets."
        )


def _ensure_state() -> None:
    for key, value in DEFAULT_STATE.items():
        if key not in st.session_state:
            st.session_state[key] = value


def _sidebar(*, read_only_demo: bool = False) -> None:
    with st.sidebar:
        brand_subtitle = "Read-only synthetic demo" if read_only_demo else "HR workspace"
        st.markdown(
            '<div class="hs-brand">'
            '<div class="hs-logo">H</div>'
            '<div><div class="hs-brand-name">HireSense AI</div>'
            f'<div class="hs-brand-sub">{brand_subtitle}</div></div>'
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

        if read_only_demo:
            sidebar_title = "Synthetic preview"
            sidebar_copy = (
                "Fictional sample records only. No database, file storage, "
                "uploads or AI provider is connected."
            )
            footer = "Read-only synthetic demo"
        else:
            sidebar_title = "Private workspace"
            sidebar_copy = (
                "Workspace data is isolated by your authenticated Google "
                "identity. Resume files use private object storage; text is "
                "sent to Groq only after screening confirmation."
            )
            footer = "Private per-user workspace"
        st.markdown(
            '<div class="hs-sidebar-card">'
            f'<div class="hs-sidebar-card-title">{sidebar_title}</div>'
            f'<div class="hs-sidebar-card-body">{sidebar_copy}</div>'
            "</div>",
            unsafe_allow_html=True,
        )
        st.markdown(
            '<div class="hs-sidebar-foot">HireSense AI · v0.1<br>'
            f"{footer}</div>",
            unsafe_allow_html=True,
        )
        if st.button("Sign out", key="sign_out", use_container_width=True):
            st.session_state.clear()
            st.logout()
            st.stop()


def main() -> None:
    theme.inject()
    identity = auth.current_identity()
    if identity is None:
        _render_login()
        st.stop()

    auth.bind_session_identity(st.session_state, identity.identity_key)
    try:
        storage_mode = config.storage_mode()
    except StorageConfigurationError as exc:
        st.error(str(exc))
        st.stop()

    managed_demo = (
        storage_mode == "managed"
        and not config.managed_hr_workflows_enabled()
    )
    access_mode = "managed-synthetic-demo" if managed_demo else "hr-workspace"
    if st.session_state.get("_hiresense_access_mode") != access_mode:
        st.session_state.clear()
        st.session_state["_hiresense_identity_key"] = identity.identity_key
        st.session_state["_hiresense_access_mode"] = access_mode

    _ensure_state()
    _sidebar(read_only_demo=managed_demo)
    if managed_demo:
        render_demo()
        return

    # Reuse the identity-scoped store across reruns instead of revalidating
    # PostgreSQL/RLS and object storage on every widget interaction. The cache
    # key covers both the verified identity and the active access mode, and the
    # entry is discarded on logout or whenever session state is cleared.
    store_key = (identity.identity_key, access_mode)
    cached_store = st.session_state.get("_hiresense_store")
    if (
        isinstance(cached_store, tuple)
        and len(cached_store) == 2
        and cached_store[0] == store_key
    ):
        store = cached_store[1]
    else:
        st.session_state.pop("_hiresense_store", None)
        try:
            store = HireSenseStore.for_identity(identity)
        except StorageConfigurationError as exc:
            st.error(str(exc))
            st.stop()
        except Exception:  # noqa: BLE001 - usable error instead of a trace
            st.error(
                "HireSense could not safely open the configured private "
                "workspace. Verify managed PostgreSQL and S3-compatible "
                "storage configuration and permissions, then reload."
            )
            st.stop()
        st.session_state["_hiresense_store"] = (store_key, store)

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
