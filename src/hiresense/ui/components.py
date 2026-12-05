"""Reusable presentation helpers.

Pure rendering: these functions receive plain values and never query the
database. All user-supplied text is HTML-escaped before it reaches markup.
"""

from __future__ import annotations

import html
from datetime import datetime

import streamlit as st

from hiresense.schemas.records import ReviewStatus
from hiresense.services.dashboard_service import ScreeningActivity


def escape(value: object) -> str:
    """Escape text for safe interpolation into custom HTML."""
    return html.escape(str(value), quote=True)


def page_header(title: str, subtitle: str, eyebrow: str = "HR WORKSPACE") -> None:
    """Render the standard page title block."""
    st.markdown(
        '<div class="hs-eyebrow">'
        + escape(eyebrow)
        + '</div><div class="hs-page-title">'
        + escape(title)
        + '</div><div class="hs-page-sub">'
        + escape(subtitle)
        + "</div>",
        unsafe_allow_html=True,
    )


def section_header(title: str, subtitle: str = "") -> None:
    """Render a section heading with an optional helper line."""
    markup = '<div class="hs-section-title">' + escape(title) + "</div>"
    if subtitle:
        markup += '<div class="hs-section-sub">' + escape(subtitle) + "</div>"
    st.markdown(markup, unsafe_allow_html=True)


def metric_card(label: str, value: int | str, helper: str) -> None:
    """Render one dashboard KPI card."""
    st.markdown(
        '<div class="hs-metric">'
        '<div class="hs-metric-label">'
        + escape(label)
        + '</div><div class="hs-metric-value hs-mono">'
        + escape(value)
        + '</div><div class="hs-metric-help">'
        + escape(helper)
        + "</div></div>",
        unsafe_allow_html=True,
    )


def empty_state(title: str, body: str, icon: str = "◎") -> None:
    """Render a friendly empty state."""
    st.markdown(
        '<div class="hs-empty">'
        '<div class="hs-empty-icon">'
        + escape(icon)
        + '</div><div class="hs-empty-title">'
        + escape(title)
        + '</div><div class="hs-empty-body">'
        + escape(body)
        + "</div></div>",
        unsafe_allow_html=True,
    )


def badge(text: str, tone: str = "neutral") -> str:
    """Return a badge as HTML; ``tone`` is success/warning/danger/info/neutral."""
    allowed = {"success", "warning", "danger", "info", "neutral"}
    safe_tone = tone if tone in allowed else "neutral"
    return (
        '<span class="hs-badge hs-badge-'
        + safe_tone
        + '">'
        + escape(text)
        + "</span>"
    )


def status_badge(status: ReviewStatus | str) -> str:
    """Return the badge for a candidate review status."""
    value = status.value if isinstance(status, ReviewStatus) else str(status)
    tones = {
        ReviewStatus.SHORTLISTED.value: "success",
        ReviewStatus.NEEDS_REVIEW.value: "warning",
        ReviewStatus.REJECTED.value: "danger",
        ReviewStatus.ON_HOLD.value: "neutral",
    }
    return badge(value, tones.get(value, "neutral"))


def chip(text: str, accent: bool = False) -> str:
    """Return a single skill chip as HTML."""
    class_name = "hs-chip hs-chip-accent" if accent else "hs-chip"
    return '<span class="' + class_name + '">' + escape(text) + "</span>"


def chips(skills: list[str], *, accent: bool = False, limit: int | None = None) -> str:
    """Return skill chips, optionally collapsing the remainder into ``+N``."""
    if not skills:
        return '<span class="hs-muted">None specified</span>'
    shown = skills if limit is None else skills[:limit]
    markup = "".join(chip(skill, accent=accent) for skill in shown)
    if limit is not None and len(skills) > limit:
        markup += chip(f"+{len(skills) - limit} more")
    return markup


def format_datetime(value: str) -> str:
    """Format a stored ISO timestamp in the viewer's local time."""
    try:
        parsed = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return value or "—"
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone()
    return parsed.strftime("%d %b %Y, %H:%M")


def format_date(value: str) -> str:
    """Format a stored ISO timestamp as a date only."""
    try:
        parsed = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return value or "—"
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone()
    return parsed.strftime("%d %b %Y")


def render_flash() -> None:
    """Display and clear the one-shot session flash message."""
    payload = st.session_state.pop("flash", None)
    if not payload:
        return
    level, message = payload
    if level == "success":
        st.success(message)
    elif level == "error":
        st.error(message)
    elif level == "warning":
        st.warning(message)
    else:
        st.info(message)


def activity_table(items: list[ScreeningActivity]) -> None:
    """Render recent screenings as a responsive, accessible table."""
    rows = []
    for item in items:
        rows.append(
            "<tr>"
            "<td><strong>"
            + escape(item.candidate_name)
            + "</strong></td>"
            "<td>"
            + escape(item.job_title)
            + "</td>"
            '<td class="hs-num">'
            + f"{item.final_score:.1f}"
            + "</td>"
            "<td>"
            + status_badge(item.review_status)
            + "</td>"
            "<td>"
            + escape(format_datetime(item.created_at))
            + "</td>"
            "</tr>"
        )
    st.markdown(
        '<div class="hs-table-wrap"><table class="hs-table">'
        "<thead><tr>"
        '<th scope="col">Candidate</th>'
        '<th scope="col">Job</th>'
        '<th scope="col">Score</th>'
        '<th scope="col">Status</th>'
        '<th scope="col">Screened</th>'
        "</tr></thead><tbody>"
        + "".join(rows)
        + "</tbody></table></div>",
        unsafe_allow_html=True,
    )
