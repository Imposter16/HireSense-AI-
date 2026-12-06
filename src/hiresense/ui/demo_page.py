"""Read-only synthetic sample screen for managed mode before enablement."""

from __future__ import annotations

import streamlit as st

from hiresense.synthetic_demo import DEMO_CANDIDATES, DEMO_JOB


def render() -> None:
    st.title("HireSense AI · Read-only synthetic demo")
    st.info(
        "This page contains fictional sample records only. It does not open "
        "database or file storage, accept uploads, export HR data, or call "
        "an AI provider."
    )

    left, middle, right = st.columns(3)
    left.metric("Sample jobs", "1")
    middle.metric("Fictional candidates", str(len(DEMO_CANDIDATES)))
    right.metric("Storage / AI", "Not connected")

    st.subheader("Sample job")
    st.markdown(f"**{DEMO_JOB.title}** · {DEMO_JOB.status}")
    st.write(DEMO_JOB.description)

    st.subheader("Fictional screening results")
    for candidate in DEMO_CANDIDATES:
        st.markdown(
            f"**{candidate.name}** · {candidate.role} · "
            f"{candidate.score}/100 · {candidate.status}  \n"
            f"`{candidate.email}`"
        )
