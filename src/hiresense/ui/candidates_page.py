"""Candidate ranking and candidate profile screens.

The page only reads :class:`hiresense.services.ranking_service.RankingService`
and renders it. Filtering, sorting and the review-status/notes writes live in
that service so they can be tested without Streamlit.
"""

from __future__ import annotations

import re

import streamlit as st

from hiresense.schemas.records import JobRecord, ReviewStatus
from hiresense.services.export_service import rankings_csv_text
from hiresense.services.job_service import JobService
from hiresense.services.ranking_service import (
    SORT_OPTIONS,
    CandidateProfile,
    CandidateRanking,
    ComparisonError,
    HistoryState,
    RankingService,
)
from hiresense.services.screening_workspace import format_size
from hiresense.store import HireSenseStore
from hiresense.ui import components

STATE_KEYS = {
    "ranking_job_id": None,
    "ranking_job_committed": None,
    "ranking_search": "",
    "ranking_statuses": [],
    "ranking_score_range": (0, 100),
    "ranking_sort": "Final score",
    "ranking_direction": "Descending",
    "ranking_selected": None,
    "ranking_compare": [],
    "export_scope": "filtered",
    "candidate_view": None,
}

UNCERTAINTY_TONES = {
    "Lower": "success",
    "Medium": "warning",
    "Higher": "danger",
    "Unverified": "neutral",
}


def _ensure_state() -> None:
    for key, value in STATE_KEYS.items():
        if key not in st.session_state:
            st.session_state[key] = value


def _reset_selection() -> None:
    st.session_state.ranking_selected = None
    st.session_state.ranking_compare = []


def _to_jobs() -> None:
    st.session_state.page = "Jobs"
    st.session_state.job_view = None
    st.session_state.job_edit = None


def _to_screening() -> None:
    st.session_state.page = "Screening"
    st.session_state.screening_files = []
    st.session_state.screening_finished = False


def _back_to_ranking() -> None:
    st.session_state.candidate_view = None


def render(store: HireSenseStore) -> None:
    """Render the ranking screen, or a profile when one is open."""
    _ensure_state()
    if st.session_state.candidate_view is not None:
        _render_profile(store, int(st.session_state.candidate_view))
        return
    _render_ranking(store)


# ------------------------------------------------------------------ ranking
def _render_ranking(store: HireSenseStore) -> None:
    service = RankingService.from_store(store)
    jobs = JobService(store.database, store.jobs).list_jobs(include_archived=True)

    components.page_header(
        "Candidate ranking",
        "Compare every candidate screened for one job. Scores come from "
        "saved results; review status is your manual decision.",
        eyebrow="PIPELINE",
    )

    if not jobs:
        components.empty_state(
            "No jobs to rank yet",
            "Create a job, then screen resumes against it. Rankings appear "
            "here as soon as a result is saved.",
            icon="▤",
        )
        column, _ = st.columns([1, 3])
        with column:
            st.button(
                "Go to Job Management",
                type="primary",
                use_container_width=True,
                on_click=_to_jobs,
            )
        return

    job_ids = [summary.job.id for summary in jobs]
    if st.session_state.ranking_job_id not in job_ids:
        committed = st.session_state.ranking_job_committed
        st.session_state.ranking_job_id = (
            committed if committed in job_ids else job_ids[0]
        )

    st.selectbox(
        "Job",
        job_ids,
        key="ranking_job_id",
        on_change=_reset_selection,
        format_func=lambda job_id: next(
            (
                summary.job.title
                + (" (archived)" if summary.job.is_archived else "")
                + f" · {summary.resume_count} screened"
                for summary in jobs
                if summary.job.id == job_id
            ),
            f"Job #{job_id}",
        ),
    )

    job = store.jobs.get(int(st.session_state.ranking_job_id))
    if job is None:  # pragma: no cover - selection is validated above
        _reset_selection()
        st.rerun()
    # Widget keys are cleared when their widget is not rendered (for example
    # while the profile is open), so keep a durable copy for the profile.
    st.session_state.ranking_job_committed = job.id

    rows = service.rankings(job.id)
    if not rows:
        components.empty_state(
            "No candidates screened for this job",
            "Screen resumes for this role to build its ranking. Every saved "
            "result appears here with its score components.",
            icon="◎",
        )
        st.info(
            "There are no candidates to export for this job yet. Screen at "
            "least one resume to enable CSV reporting."
        )
        column, _ = st.columns([1, 3])
        with column:
            st.button(
                "Screen resumes",
                type="primary",
                use_container_width=True,
                on_click=_to_screening,
            )
        return

    st.markdown("<div style='height:0.7rem'></div>", unsafe_allow_html=True)
    search_column, status_column, score_column = st.columns([1.5, 1.4, 1.5])
    with search_column:
        st.text_input(
            "Search candidates",
            key="ranking_search",
            placeholder="Name, email or phone",
        )
    with status_column:
        st.multiselect(
            "Review status",
            list(ReviewStatus),
            key="ranking_statuses",
            format_func=lambda status: status.value,
            placeholder="All statuses",
        )
    with score_column:
        st.slider("Final score range", 0, 100, key="ranking_score_range")

    sort_column, direction_column, _ = st.columns([1.3, 1.3, 2.2])
    with sort_column:
        st.selectbox("Sort by", SORT_OPTIONS, key="ranking_sort")
    with direction_column:
        st.selectbox(
            "Order", ["Descending", "Ascending"], key="ranking_direction"
        )

    score_range = st.session_state.ranking_score_range
    visible = service.filter_rankings(
        rows,
        search=st.session_state.ranking_search,
        statuses=st.session_state.ranking_statuses,
        min_score=float(score_range[0]),
        max_score=float(score_range[1]),
    )
    visible = service.sort_rankings(
        visible,
        sort_by=st.session_state.ranking_sort,
        descending=st.session_state.ranking_direction == "Descending",
    )

    st.markdown(
        '<div class="hs-muted">'
        + components.escape(
            f"Showing {len(visible)} of {len(rows)} candidate(s) · "
            "final score = 0.7 × keyword + 0.3 × LLM"
        )
        + "</div>",
        unsafe_allow_html=True,
    )
    st.markdown("<div style='height:0.45rem'></div>", unsafe_allow_html=True)

    if not visible:
        st.info(
            "No candidates match these filters. Clear the search, status or "
            "score range to see the full ranking. You can still compare "
            "candidates and export the full list below."
        )
    else:
        st.markdown(_ranking_table(visible), unsafe_allow_html=True)
        st.caption(
            "Experience is an AI estimate. Keyword, LLM and final scores are "
            "stored components, not a hiring decision. Missing must-have "
            "means the skill text was not found in the resume, not that the "
            "candidate lacks it."
        )

        st.markdown(
            "<div style='height:1rem'></div>", unsafe_allow_html=True
        )
        _render_actions(service, visible)

    st.markdown("<div style='height:1rem'></div>", unsafe_allow_html=True)
    _render_comparison(rows)
    st.markdown("<div style='height:1rem'></div>", unsafe_allow_html=True)
    _render_export(store, job, rows, visible)


def _contact_cell(row: CandidateRanking) -> str:
    lines = []
    for label, value in (
        ("Email", row.candidate.email),
        ("Phone", row.candidate.phone),
    ):
        if value:
            lines.append(components.escape(value))
        else:
            lines.append(
                '<span class="hs-muted">'
                + components.escape(f"{label} not found in resume")
                + "</span>"
            )
    return "<br>".join(lines)


def _ranking_table(rows: list[CandidateRanking]) -> str:
    body = []
    for row in rows:
        body.append(
            "<tr>"
            "<td><strong>"
            + components.escape(row.candidate.name)
            + "</strong></td>"
            "<td>"
            + _contact_cell(row)
            + "</td>"
            '<td class="hs-num">'
            + f"{row.screening.experience_years:.1f} yrs"
            + "</td>"
            '<td class="hs-num">'
            + f"{row.screening.keyword_score:.1f}"
            + "</td>"
            '<td class="hs-num">'
            + f"{row.screening.llm_score}"
            + "</td>"
            '<td class="hs-num">'
            + f"{row.screening.final_score:.1f}"
            + "</td>"
            "<td>"
            + components.status_badge(row.candidate.review_status)
            + "</td>"
            "<td>"
            + (
                components.chips(row.matched_must_have, accent=True, limit=3)
                if row.matched_must_have
                else '<span class="hs-muted">None matched</span>'
            )
            + "</td>"
            "<td>"
            + (
                components.chips(row.missing_must_have, limit=3)
                if row.missing_must_have
                else '<span class="hs-muted">None</span>'
            )
            + "</td>"
            "</tr>"
        )
    return (
        '<div class="hs-table-wrap"><table class="hs-table">'
        "<thead><tr>"
        '<th scope="col">Candidate</th>'
        '<th scope="col">Contact</th>'
        '<th scope="col">Exp (AI)</th>'
        '<th scope="col">Keyword</th>'
        '<th scope="col">LLM</th>'
        '<th scope="col">Final</th>'
        '<th scope="col">Review</th>'
        '<th scope="col">Matched must-have</th>'
        '<th scope="col">Missing must-have</th>'
        "</tr></thead><tbody>"
        + "".join(body)
        + "</tbody></table></div>"
    )


def _render_actions(
    service: RankingService, visible: list[CandidateRanking]
) -> None:
    components.section_header(
        "Review actions",
        "Set a manual review status. AI scores and explanations never change.",
    )
    st.markdown("<div style='height:0.45rem'></div>", unsafe_allow_html=True)

    ids = [row.candidate.id for row in visible]
    if st.session_state.ranking_selected not in ids:
        st.session_state.ranking_selected = ids[0]

    by_id = {row.candidate.id: row for row in visible}
    selected_id = st.selectbox(
        "Candidate",
        ids,
        key="ranking_selected",
        format_func=lambda candidate_id: (
            f"{by_id[candidate_id].candidate.name} · "
            f"{by_id[candidate_id].screening.final_score:.1f}"
        ),
    )
    selected = by_id[selected_id]

    shortlist, reject, hold, needs, profile = st.columns([1, 1, 1, 1.15, 1.3])
    with shortlist:
        if st.button(
            "Shortlist",
            key=f"rank_shortlist_{selected_id}",
            type="primary",
            use_container_width=True,
        ):
            _set_status(service, selected, ReviewStatus.SHORTLISTED)
    with reject:
        if st.button(
            "Reject",
            key=f"rank_reject_{selected_id}",
            use_container_width=True,
        ):
            _set_status(service, selected, ReviewStatus.REJECTED)
    with hold:
        if st.button(
            "On Hold",
            key=f"rank_hold_{selected_id}",
            use_container_width=True,
        ):
            _set_status(service, selected, ReviewStatus.ON_HOLD)
    with needs:
        if st.button(
            "Needs Review",
            key=f"rank_needs_{selected_id}",
            use_container_width=True,
        ):
            _set_status(service, selected, ReviewStatus.NEEDS_REVIEW)
    with profile:
        if st.button(
            "View profile",
            key=f"rank_profile_{selected_id}",
            use_container_width=True,
        ):
            st.session_state.candidate_view = selected_id
            st.rerun()

    st.caption(
        "These actions set your review status only. HireSense never rejects "
        "a candidate automatically and never changes an AI score from here."
    )


def _set_status(
    service: RankingService,
    row: CandidateRanking,
    status: ReviewStatus,
) -> None:
    service.update_status(row.candidate.id, status)
    st.session_state.flash = (
        "success",
        f"Review status for {row.candidate.name} set to {status.value}. "
        "AI scores were not changed.",
    )
    st.rerun()


def _render_comparison(rows: list[CandidateRanking]) -> None:
    components.section_header(
        "Candidate comparison",
        "Select two or three candidates from this job to compare saved fields "
        "side by side.",
    )
    all_ids = [row.candidate.id for row in rows]
    if not all_ids:
        return

    st.session_state.ranking_compare = [
        candidate_id
        for candidate_id in (st.session_state.ranking_compare or [])
        if candidate_id in all_ids
    ]
    by_id = {row.candidate.id: row.candidate.name for row in rows}
    chosen_ids = st.multiselect(
        "Candidates to compare",
        all_ids,
        key="ranking_compare",
        max_selections=3,
        format_func=lambda candidate_id: by_id.get(
            candidate_id, f"Candidate #{candidate_id}"
        ),
    )
    st.caption(
        "Selection is kept for this session. Comparisons use saved scores "
        "and extracted fields only; nothing is recalculated."
    )

    if len(chosen_ids) < 2:
        st.info(
            "Select at least two candidates to see the comparison. "
            "Up to three can be compared at once."
        )
        return

    try:
        chosen = RankingService.comparison_rows(rows, chosen_ids)
    except ComparisonError as exc:
        st.warning(str(exc))
        return

    st.markdown("<div style='height:0.5rem'></div>", unsafe_allow_html=True)
    columns = st.columns(len(chosen), gap="medium")
    for column, row in zip(columns, chosen):
        with column:
            _comparison_card(row)

    st.caption(
        "This view lays out stored fields side by side. It is not an "
        "automatic hiring recommendation, and it does not rank the selected "
        "candidates against each other."
    )


def _comparison_card(row: CandidateRanking) -> None:
    experience = RankingService.experience_estimate(row.screening)
    with st.container(border=True):
        st.markdown(
            '<div class="hs-job-title">'
            + components.escape(row.candidate.name)
            + "</div>"
            '<div style="margin-top:0.35rem">'
            + components.status_badge(row.candidate.review_status)
            + "</div>",
            unsafe_allow_html=True,
        )
        st.markdown(
            _field(
                "Experience estimate",
                f"{experience.years:.1f} yrs",
                note=(
                    f"AI estimate · {experience.uncertainty} uncertainty. "
                    f"{experience.explanation}"
                ),
            ),
            unsafe_allow_html=True,
        )
        st.markdown(
            _field(
                "Keyword score",
                f"{row.screening.keyword_score:.1f}",
                note="Deterministic skill match",
            ),
            unsafe_allow_html=True,
        )
        st.markdown(
            _field(
                "LLM fit score",
                f"{row.screening.llm_score}",
                note="AI-generated, 0-100",
            ),
            unsafe_allow_html=True,
        )
        st.markdown(
            _field(
                "Final score",
                f"{row.screening.final_score:.1f}",
                note="Saved blended score",
            ),
            unsafe_allow_html=True,
        )
        st.markdown(
            _comparison_skills(
                "Matched must-have",
                row.matched_must_have,
                accent=True,
                empty="None matched",
            ),
            unsafe_allow_html=True,
        )
        st.markdown(
            _comparison_skills(
                "Missing must-have",
                row.missing_must_have,
                empty="None missing",
            ),
            unsafe_allow_html=True,
        )
        st.markdown(
            '<div class="hs-field-note" style="margin-top:0.5rem">'
            "Missing means the skill text was not found in the resume, not "
            "that the candidate lacks it.</div>",
            unsafe_allow_html=True,
        )


def _comparison_skills(
    label: str, skills: list[str], *, accent: bool = False, empty: str
) -> str:
    return (
        '<div class="hs-field">'
        '<div class="hs-field-label">'
        + components.escape(label)
        + '</div><div class="hs-field-value" style="margin-top:0.25rem">'
        + (
            components.chips(skills, accent=accent)
            if skills
            else '<span class="hs-muted">' + components.escape(empty) + "</span>"
        )
        + "</div></div>"
    )


def _render_export(
    store: HireSenseStore,
    job: JobRecord,
    rows: list[CandidateRanking],
    visible: list[CandidateRanking],
) -> None:
    components.section_header(
        "Export CSV",
        "Download candidates for this job as a UTF-8 CSV file. Resumes, API "
        "keys and raw resume text are never included.",
    )
    scope = st.radio(
        "Rows to export",
        ["filtered", "full"],
        key="export_scope",
        horizontal=True,
        format_func=lambda value: (
            f"Current filtered list ({len(visible)})"
            if value == "filtered"
            else f"Full job list ({len(rows)})"
        ),
    )
    st.caption(
        "Columns: candidate name, email, phone, experience estimate, keyword "
        "score, LLM fit score, final score, matched skills, missing skills, "
        "review status and explanation."
    )

    chosen = visible if scope == "filtered" else rows
    if not chosen:
        st.warning(
            "No candidates in the selected scope to export. Adjust the "
            "search, status or score filters, or choose the full job list."
        )
        return

    label = (
        "current filtered list" if scope == "filtered" else "full job list"
    )
    st.caption(
        f"Scope: {label} · {len(chosen)} row(s) · UTF-8 CSV, generated "
        "locally."
    )
    st.download_button(
        "Download CSV",
        data=rankings_csv_text(chosen, store=store).encode("utf-8"),
        file_name=_csv_filename(job.title, scope),
        mime="text/csv",
        key=f"export_csv_{job.id}_{scope}",
    )
    st.caption(
        "The file contains review data, not the original resumes. Treat "
        "exported candidate data as personal information."
    )


def _csv_filename(job_title: str, scope: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9]+", "-", job_title).strip("-").lower()
    suffix = "filtered" if scope == "filtered" else "all"
    return f"hiresense-{slug or 'job'}-{suffix}.csv"


# ------------------------------------------------------------------ profile
def _render_profile(store: HireSenseStore, candidate_id: int) -> None:
    service = RankingService.from_store(store)
    job_id = st.session_state.get("ranking_job_committed") or st.session_state.get(
        "ranking_job_id"
    )
    profile = (
        service.profile(candidate_id, int(job_id))
        if job_id is not None
        else None
    )
    if profile is None:
        st.session_state.flash = (
            "error",
            "That candidate profile is no longer available for this job.",
        )
        st.session_state.candidate_view = None
        st.rerun()

    st.button("← Back to ranking", on_click=_back_to_ranking)

    header, badges = st.columns([4.2, 1.8])
    with header:
        components.page_header(
            profile.candidate.name,
            f"Screened for {profile.job.title}",
            eyebrow="CANDIDATE PROFILE",
        )
    with badges:
        st.markdown(
            "<div style='height:1.95rem'></div>"
            + components.status_badge(profile.candidate.review_status),
            unsafe_allow_html=True,
        )
        st.caption("AI-generated fields are labelled.")

    st.markdown("<div style='height:0.75rem'></div>", unsafe_allow_html=True)
    main, side = st.columns([2.15, 1], gap="large")

    with main:
        _render_details(profile)
        st.markdown("<div style='height:0.7rem'></div>", unsafe_allow_html=True)
        _render_experience(profile)
        st.markdown("<div style='height:0.7rem'></div>", unsafe_allow_html=True)
        _render_employment_history(profile)
        st.markdown("<div style='height:0.7rem'></div>", unsafe_allow_html=True)
        _render_skills(profile)
        st.markdown("<div style='height:0.7rem'></div>", unsafe_allow_html=True)
        _render_ai_assessment(profile)

    with side:
        _render_review(service, profile)
        st.markdown("<div style='height:0.7rem'></div>", unsafe_allow_html=True)
        _render_notes(service, profile)
        st.markdown("<div style='height:0.7rem'></div>", unsafe_allow_html=True)
        _render_resume(service, profile)
        st.markdown("<div style='height:0.7rem'></div>", unsafe_allow_html=True)
        _render_delete(store, profile)


def _render_delete(store: HireSenseStore, profile: CandidateProfile) -> None:
    candidate = profile.candidate
    with st.container(border=True):
        components.section_header(
            "Delete candidate", "Permanent and irreversible"
        )
        st.markdown(
            "<div class='hs-muted' style='margin-top:0.5rem'>Removes this "
            "candidate, their screening results and any stored PDF that is "
            "not used by another candidate.</div>",
            unsafe_allow_html=True,
        )
        confirm = st.checkbox(
            "Delete this candidate and their data",
            key=f"delete_candidate_confirm_{candidate.id}",
        )
        if st.button(
            "Delete candidate",
            key=f"delete_candidate_{candidate.id}",
            type="primary",
            use_container_width=True,
            disabled=not confirm,
        ):
            store.delete_candidate(candidate.id, confirm=True)
            st.session_state.candidate_view = None
            st.session_state.ranking_selected = None
            st.session_state.ranking_compare = [
                candidate_id
                for candidate_id in (
                    st.session_state.get("ranking_compare") or []
                )
                if candidate_id != candidate.id
            ]
            st.session_state.flash = (
                "success",
                f"Deleted {candidate.name} and their workspace data.",
            )
            st.rerun()


def _field(
    label: str,
    value: str,
    *,
    missing_label: str | None = None,
    note: str = "",
) -> str:
    if value:
        value_html = components.escape(value)
    elif missing_label:
        value_html = (
            '<span class="hs-field-missing">'
            + components.escape(missing_label)
            + "</span>"
        )
    else:
        value_html = '<span class="hs-muted">Not available</span>'
    note_html = (
        '<div class="hs-field-note">' + components.escape(note) + "</div>"
        if note
        else ""
    )
    return (
        '<div class="hs-field">'
        '<div class="hs-field-label">'
        + components.escape(label)
        + '</div><div class="hs-field-value">'
        + value_html
        + "</div>"
        + note_html
        + "</div>"
    )


def _render_details(profile: CandidateProfile) -> None:
    with st.container(border=True):
        components.section_header(
            "Candidate details",
            "Extracted from the resume. Missing values are shown as not found.",
        )
        left, right = st.columns(2)
        with left:
            st.markdown(
                _field(
                    "Name",
                    profile.candidate.name,
                    note=(
                        "The resume text did not state a name, so the file "
                        "name is shown instead."
                        if profile.name_is_fallback
                        else ""
                    ),
                ),
                unsafe_allow_html=True,
            )
            st.markdown(
                _field(
                    "Email",
                    profile.candidate.email,
                    missing_label="Not found in resume",
                ),
                unsafe_allow_html=True,
            )
            st.markdown(
                _field(
                    "Phone",
                    profile.candidate.phone,
                    missing_label="Not found in resume",
                ),
                unsafe_allow_html=True,
            )
        with right:
            st.markdown(
                _field("Source file", profile.resume_file.original_filename),
                unsafe_allow_html=True,
            )
            pages = profile.resume_file.page_count
            st.markdown(
                _field(
                    "PDF pages",
                    f"{pages}" if pages is not None else "",
                    missing_label="Page count unavailable",
                ),
                unsafe_allow_html=True,
            )
            st.markdown(
                _field(
                    "File size",
                    format_size(profile.resume_file.size_bytes),
                ),
                unsafe_allow_html=True,
            )
        st.markdown(
            '<div class="hs-muted" style="margin-top:0.6rem">Screened '
            + components.escape(
                components.format_datetime(profile.screening.created_at)
            )
            + " · candidate record #"
            + str(profile.candidate.id)
            + "</div>",
            unsafe_allow_html=True,
        )


def _render_experience(profile: CandidateProfile) -> None:
    experience = profile.experience
    with st.container(border=True):
        components.section_header(
            "Experience estimate",
            experience.basis,
        )
        st.markdown(
            '<div style="margin-top:0.6rem">'
            '<span class="hs-metric-value">'
            + components.escape(f"{experience.years:.1f} yrs")
            + "</span> "
            + components.badge(
                f"{experience.uncertainty} uncertainty",
                UNCERTAINTY_TONES.get(experience.uncertainty, "neutral"),
            )
            + "</div>"
            '<div class="hs-muted" style="margin-top:0.4rem">'
            + components.escape(experience.explanation)
            + "</div>"
            '<div class="hs-field-note" style="margin-top:0.45rem">'
            "AI-generated estimate. Treat it as a signal, not a verified "
            "employment record."
            "</div>",
            unsafe_allow_html=True,
        )


def _render_employment_history(profile: CandidateProfile) -> None:
    with st.container(border=True):
        components.section_header(
            "Employment history",
            "AI-extracted professional roles only. Internships, academic "
            "projects and education are excluded. Each role shows its "
            "supporting quote.",
        )
        st.markdown(
            "<div style='height:0.5rem'></div>", unsafe_allow_html=True
        )

        if profile.history_state is HistoryState.NOT_CAPTURED:
            st.info(
                "Not captured for this screening. Employment history is only "
                "stored for resumes screened after this feature was added. "
                "Re-screen the resume to capture it. This is different from "
                "the resume having no roles."
            )
            return

        if not profile.employment_history:
            st.markdown(
                '<div class="hs-field-missing">No employment history was '
                "found in the resume.</div>"
                '<div class="hs-muted" style="margin-top:0.3rem">The '
                "extraction looked for explicitly stated roles and found "
                "none.</div>",
                unsafe_allow_html=True,
            )
            return

        for index, entry in enumerate(profile.employment_history):
            if index:
                st.markdown(
                    '<div class="hs-divider"></div>', unsafe_allow_html=True
                )
            heading = " · ".join(
                part for part in (entry.title, entry.company) if part
            )
            st.markdown(
                '<div class="hs-job-title">'
                + components.escape(heading or "Role")
                + "</div>"
                + (
                    '<div class="hs-job-meta">'
                    + components.escape(entry.period)
                    + "</div>"
                    if entry.period
                    else '<div class="hs-job-meta">Dates not stated</div>'
                )
                + '<div class="hs-evidence"><strong>Resume evidence:</strong> '
                + components.escape(entry.evidence)
                + "</div>",
                unsafe_allow_html=True,
            )


def _render_skills(profile: CandidateProfile) -> None:
    with st.container(border=True):
        components.section_header(
            "Skills",
            "Matched by deterministic keyword search against the job's "
            "current requirements.",
        )
        st.markdown(
            '<div class="hs-muted" style="margin-top:0.7rem">'
            "Matched must-have (found in resume)</div>"
            '<div style="margin-top:0.3rem">'
            + (
                components.chips(profile.matched_must_have, accent=True)
                if profile.matched_must_have
                else '<span class="hs-muted">None matched</span>'
            )
            + "</div>"
            '<div class="hs-muted" style="margin-top:0.75rem">'
            "Missing must-have (not found in resume)</div>"
            '<div style="margin-top:0.3rem">'
            + (
                components.chips(profile.missing_must_have)
                if profile.missing_must_have
                else (
                    '<span class="hs-muted">None</span>'
                    if profile.job.must_have_skills
                    else '<span class="hs-muted">The job defines no '
                    "must-have skills.</span>"
                )
            )
            + "</div>"
            '<div class="hs-muted" style="margin-top:0.75rem">'
            "Nice-to-have found in resume</div>"
            '<div style="margin-top:0.3rem">'
            + (
                components.chips(profile.matched_nice_to_have)
                if profile.matched_nice_to_have
                else (
                    '<span class="hs-muted">None found</span>'
                    if profile.job.nice_to_have_skills
                    else '<span class="hs-muted">The job defines no '
                    "nice-to-have skills.</span>"
                )
            )
            + "</div>"
            '<div class="hs-field-note" style="margin-top:0.6rem">'
            "Not found means the skill text was absent from the resume; it "
            "is not a claim that the candidate lacks the skill."
            "</div>",
            unsafe_allow_html=True,
        )


def _render_ai_assessment(profile: CandidateProfile) -> None:
    with st.container(border=True):
        components.section_header(
            "AI assessment",
            "Generated by Groq from the resume text. Scores are stored, not "
            "recomputed here.",
        )
        st.markdown(
            '<div style="margin-top:0.65rem">'
            + components.chip("AI-generated", accent=True)
            + "</div>"
            '<div class="hs-description" style="margin-top:0.5rem">'
            + components.escape(
                profile.screening.reason or "No explanation was returned."
            )
            + "</div>",
            unsafe_allow_html=True,
        )
        st.markdown(
            "<div style='height:0.6rem'></div>", unsafe_allow_html=True
        )
        keyword, llm, final = st.columns(3)
        with keyword:
            components.metric_card(
                "Keyword score",
                f"{profile.screening.keyword_score:.1f}",
                "Deterministic skill match",
            )
        with llm:
            components.metric_card(
                "LLM fit score",
                profile.screening.llm_score,
                "AI-generated, 0-100",
            )
        with final:
            components.metric_card(
                "Final score",
                f"{profile.screening.final_score:.1f}",
                "Saved blended score",
            )
        st.caption(
            "Final = 0.7 × keyword + 0.3 × LLM, multiplied by 0.85 when the "
            "estimate is below the job minimum of "
            f"{profile.job.min_experience_years} year(s)."
        )


def _render_review(
    service: RankingService, profile: CandidateProfile
) -> None:
    candidate = profile.candidate
    with st.container(border=True):
        components.section_header(
            "Review status", "Manual HR decision"
        )
        st.markdown(
            "<div style='margin-top:0.5rem'>"
            + components.status_badge(candidate.review_status)
            + "</div>",
            unsafe_allow_html=True,
        )

        status_key = f"profile_status_{candidate.id}"
        if status_key not in st.session_state:
            st.session_state[status_key] = candidate.review_status
        st.selectbox(
            "Set status",
            list(ReviewStatus),
            key=status_key,
            format_func=lambda status: status.value,
        )
        if st.button(
            "Update review status",
            key=f"profile_save_status_{candidate.id}",
            use_container_width=True,
        ):
            service.update_status(candidate.id, st.session_state[status_key])
            st.session_state.flash = (
                "success",
                f"Review status for {candidate.name} set to "
                f"{st.session_state[status_key].value}. AI scores were not "
                "changed.",
            )
            st.rerun()
        st.caption(
            "Changing this status never edits the keyword, LLM or final "
            "score, and HireSense never rejects a candidate automatically."
        )


def _render_notes(service: RankingService, profile: CandidateProfile) -> None:
    candidate = profile.candidate
    with st.container(border=True):
        components.section_header("HR notes", "Private to your workspace")
        notes_key = f"profile_notes_{candidate.id}"
        if notes_key not in st.session_state:
            st.session_state[notes_key] = candidate.notes
        st.text_area(
            "Notes",
            key=notes_key,
            height=130,
            placeholder="Interview feedback, follow-ups, context…",
            label_visibility="collapsed",
        )
        if st.button(
            "Save notes",
            key=f"profile_save_notes_{candidate.id}",
            use_container_width=True,
        ):
            service.update_notes(candidate.id, st.session_state[notes_key])
            st.session_state.flash = (
                "success",
                f"Saved notes for {candidate.name}.",
            )
            st.rerun()


def _render_resume(
    service: RankingService, profile: CandidateProfile
) -> None:
    with st.container(border=True):
        components.section_header(
            "Source PDF", "Stored privately and never served publicly"
        )
        st.markdown(
            '<div class="hs-muted" style="margin-top:0.5rem">'
            + components.escape(profile.resume_file.original_filename)
            + "</div>",
            unsafe_allow_html=True,
        )
        if not service.pdf_available(profile.resume_file):
            st.warning(
                "The stored PDF for this resume is unavailable in the "
                "private workspace storage. Scores remain available, but the "
                "file cannot be previewed or downloaded."
            )
            return

        try:
            data = service.read_resume_bytes(profile.resume_file)
        except Exception:
            st.warning(
                "The stored PDF could not be read. Scores are still "
                "available."
            )
            return

        st.download_button(
            "Download original PDF",
            data=data,
            file_name=profile.resume_file.original_filename,
            mime="application/pdf",
            key=f"profile_download_{profile.candidate.id}",
            use_container_width=True,
        )
        pdf_renderer = getattr(st, "pdf", None)
        if callable(pdf_renderer):
            with st.expander("Preview PDF", expanded=False):
                try:
                    pdf_renderer(data)
                except Exception:  # noqa: BLE001 - optional viewer component
                    st.caption(
                        "Inline preview needs Streamlit's optional PDF "
                        "component. Use the download button above instead."
                    )
        else:  # pragma: no cover - older Streamlit versions
            st.caption(
                "Inline PDF preview is not available in this Streamlit "
                "version. Use the download button."
            )
        st.caption(
            "The file is read from your private workspace storage only when "
            "you open it."
        )


__all__ = ["render"]
