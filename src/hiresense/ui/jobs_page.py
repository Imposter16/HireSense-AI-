"""Job Management screen: list, create, view, edit and archive jobs."""

from __future__ import annotations

import streamlit as st

from hiresense.schemas.records import JobRecord, JobSummary
from hiresense.services.job_service import (
    EMPLOYMENT_TYPES,
    JobService,
    JobValidationError,
    format_skills,
)
from hiresense.store import HireSenseStore
from hiresense.ui import components

FILTERS = ("Active", "Archived", "All")


def _new_job() -> None:
    st.session_state.form_nonce = int(st.session_state.form_nonce) + 1
    st.session_state.job_edit = "new"
    st.session_state.job_view = None
    st.session_state.confirm_archive = None
    st.session_state.confirm_delete_job = None


def _open_view(job_id: int) -> None:
    st.session_state.job_view = job_id
    st.session_state.job_edit = None
    st.session_state.confirm_archive = None
    st.session_state.confirm_delete_job = None


def _edit_job(job_id: int) -> None:
    st.session_state.form_nonce = int(st.session_state.form_nonce) + 1
    st.session_state.job_edit = job_id
    st.session_state.job_view = None
    st.session_state.confirm_archive = None
    st.session_state.confirm_delete_job = None


def _back_to_list() -> None:
    st.session_state.form_nonce = int(st.session_state.form_nonce) + 1
    st.session_state.job_view = None
    st.session_state.job_edit = None
    st.session_state.confirm_archive = None
    st.session_state.confirm_delete_job = None


def _meta_line(job: JobRecord) -> str:
    parts = [part for part in (job.location, job.employment_type) if part]
    if job.min_experience_years > 0:
        parts.append(f"{job.min_experience_years}+ years experience")
    else:
        parts.append("Experience not specified")
    return " · ".join(parts)


def _resume_label(count: int) -> str:
    return f"{count} resume" + ("" if count == 1 else "s") + " screened"


def render(store: HireSenseStore) -> None:
    """Render the jobs screen based on the current session state."""
    service = JobService(store.database, store.jobs)

    if st.session_state.job_edit is not None:
        _render_form(service)
        return
    if st.session_state.job_view is not None:
        _render_detail(store, service, int(st.session_state.job_view))
        return
    _render_list(service)


def _render_list(service: JobService) -> None:
    header, action = st.columns([4.2, 1.3])
    with header:
        components.page_header(
            "Job Management",
            "Create and maintain the roles you screen against. Archived jobs "
            "keep their screening history.",
            eyebrow="HIRING WORKSPACE",
        )
    with action:
        st.markdown(
            "<div style='height:1.85rem'></div>", unsafe_allow_html=True
        )
        st.button(
            "New job",
            type="primary",
            use_container_width=True,
            on_click=_new_job,
        )

    st.markdown("<div style='height:0.45rem'></div>", unsafe_allow_html=True)

    current_filter = st.radio(
        "Show jobs",
        FILTERS,
        index=0,
        horizontal=True,
        label_visibility="collapsed",
    )

    all_jobs = service.list_jobs(include_archived=True)
    if current_filter == "Active":
        jobs = [item for item in all_jobs if not item.job.is_archived]
    elif current_filter == "Archived":
        jobs = [item for item in all_jobs if item.job.is_archived]
    else:
        jobs = all_jobs

    active_count = sum(1 for item in all_jobs if not item.job.is_archived)
    archived_count = len(all_jobs) - active_count
    st.markdown(
        '<div class="hs-muted">'
        + components.escape(
            f"{active_count} active · {archived_count} archived"
        )
        + "</div>",
        unsafe_allow_html=True,
    )
    st.markdown("<div style='height:0.7rem'></div>", unsafe_allow_html=True)

    if not jobs:
        if not all_jobs:
            components.empty_state(
                "No jobs yet",
                "Add the first role you are hiring for. You can paste a job "
                "description or upload a .txt file, then set the skills that "
                "matter.",
                icon="▤",
            )
            column, _ = st.columns([1, 3])
            with column:
                st.button(
                    "Create your first job",
                    type="primary",
                    use_container_width=True,
                    on_click=_new_job,
                )
        elif current_filter == "Archived":
            components.empty_state(
                "No archived jobs",
                "Archived jobs will appear here and can be restored at any "
                "time.",
                icon="▤",
            )
        else:
            components.empty_state(
                "No active jobs",
                "Every job is archived right now. Switch the filter to "
                "Archived to restore one, or create a new role.",
                icon="▤",
            )
        return

    for summary in jobs:
        _job_card(summary, service)


def _job_card(summary: JobSummary, service: JobService) -> None:
    job = summary.job
    with st.container(border=True):
        info, actions = st.columns([4.4, 1.25])
        with info:
            title_line = (
                '<div class="hs-job-title">'
                + components.escape(job.title)
                + "</div>"
            )
            if job.is_archived:
                title_line = (
                    title_line
                    + "<div style='margin-top:0.35rem'>"
                    + components.badge("Archived", "neutral")
                    + "</div>"
                )
            st.markdown(title_line, unsafe_allow_html=True)
            st.markdown(
                '<div class="hs-job-meta">'
                + components.escape(_meta_line(job))
                + "</div>",
                unsafe_allow_html=True,
            )
            st.markdown(
                "<div style='margin-top:0.55rem'>"
                + components.chips(job.must_have_skills, limit=6)
                + "</div>",
                unsafe_allow_html=True,
            )
            st.markdown(
                '<div class="hs-job-count" style="margin-top:0.5rem">'
                + components.escape(_resume_label(summary.resume_count))
                + " · Created "
                + components.escape(components.format_date(job.created_at))
                + "</div>",
                unsafe_allow_html=True,
            )
        with actions:
            st.button(
                "View",
                key=f"view_job_{job.id}",
                use_container_width=True,
                on_click=_open_view,
                args=(job.id,),
            )
            st.button(
                "Edit",
                key=f"edit_job_{job.id}",
                use_container_width=True,
                on_click=_edit_job,
                args=(job.id,),
            )
            if job.is_archived:
                if st.button(
                    "Restore",
                    key=f"restore_job_{job.id}",
                    use_container_width=True,
                ):
                    service.restore_job(job.id)
                    st.session_state.flash = (
                        "success",
                        f"Restored “{job.title}”.",
                    )
                    st.rerun()
            else:
                if st.button(
                    "Archive",
                    key=f"archive_job_{job.id}",
                    use_container_width=True,
                ):
                    st.session_state.confirm_archive = job.id
                    st.rerun()

        if not job.is_archived and st.session_state.confirm_archive == job.id:
            st.warning(
                "Archive this job? It will disappear from active lists. "
                "Screening history is kept and it can be restored."
            )
            confirm_col, cancel_col, _ = st.columns([1.1, 1.1, 3])
            with confirm_col:
                if st.button(
                    "Yes, archive",
                    key=f"list_confirm_archive_{job.id}",
                    type="primary",
                    use_container_width=True,
                ):
                    service.archive_job(job.id)
                    st.session_state.confirm_archive = None
                    st.session_state.flash = (
                        "success",
                        f"Archived “{job.title}”. You can restore it from the "
                        "Archived filter.",
                    )
                    st.rerun()
            with cancel_col:
                if st.button(
                    "Cancel",
                    key=f"list_cancel_archive_{job.id}",
                    use_container_width=True,
                ):
                    st.session_state.confirm_archive = None
                    st.rerun()


def _render_detail(
    store: HireSenseStore, service: JobService, job_id: int
) -> None:
    summary = service.get_job_summary(job_id)
    if summary is None:
        st.session_state.flash = ("error", "That job no longer exists.")
        st.session_state.job_view = None
        st.rerun()

    job = summary.job
    st.button("← All jobs", on_click=_back_to_list)

    header, actions = st.columns([4.2, 1.7])
    with header:
        components.page_header(
            job.title,
            _meta_line(job),
            eyebrow="JOB RECORD",
        )
        if job.is_archived:
            st.markdown(
                components.badge("Archived", "neutral"),
                unsafe_allow_html=True,
            )
    with actions:
        st.markdown(
            "<div style='height:1.85rem'></div>", unsafe_allow_html=True
        )
        edit_col, archive_col, delete_col = st.columns(3)
        with edit_col:
            st.button(
                "Edit job",
                key=f"detail_edit_{job.id}",
                use_container_width=True,
                on_click=_edit_job,
                args=(job.id,),
            )
        with delete_col:
            if st.button(
                "Delete",
                key=f"detail_delete_{job.id}",
                use_container_width=True,
            ):
                st.session_state.confirm_delete_job = job.id
                st.rerun()
        with archive_col:
            if job.is_archived:
                if st.button(
                    "Restore",
                    key=f"detail_restore_{job.id}",
                    type="primary",
                    use_container_width=True,
                ):
                    service.restore_job(job.id)
                    st.session_state.flash = (
                        "success",
                        f"Restored “{job.title}”.",
                    )
                    st.rerun()
            else:
                if st.button(
                    "Archive",
                    key=f"detail_archive_{job.id}",
                    use_container_width=True,
                ):
                    st.session_state.confirm_archive = job.id
                    st.rerun()

    if st.session_state.confirm_archive == job.id:
        st.warning(
            "Archive this job? It will be hidden from the dashboard and the "
            "active jobs list. Screening history is kept and the job can be "
            "restored."
        )
        confirm_col, cancel_col, _ = st.columns([1.2, 1.2, 3])
        with confirm_col:
            if st.button(
                "Yes, archive",
                key=f"confirm_archive_{job.id}",
                type="primary",
                use_container_width=True,
            ):
                service.archive_job(job.id)
                st.session_state.confirm_archive = None
                st.session_state.flash = (
                    "success",
                    f"Archived “{job.title}”. You can restore it from the "
                    "Archived filter.",
                )
                st.rerun()
        with cancel_col:
            if st.button(
                "Cancel",
                key=f"cancel_archive_{job.id}",
                use_container_width=True,
            ):
                st.session_state.confirm_archive = None
                st.rerun()

    if st.session_state.confirm_delete_job == job.id:
        st.error(
            "Delete this job permanently? Its screening results are removed. "
            "Candidate records and stored PDFs are kept; delete a candidate "
            "from their profile to remove their data. This cannot be undone."
        )
        confirm_col, cancel_col, _ = st.columns([1.2, 1.2, 3])
        with confirm_col:
            if st.button(
                "Yes, delete job",
                key=f"confirm_delete_job_{job.id}",
                type="primary",
                use_container_width=True,
            ):
                store.delete_job(job.id, confirm=True)
                st.session_state.confirm_delete_job = None
                st.session_state.job_view = None
                st.session_state.flash = (
                    "success",
                    f"Deleted “{job.title}”. Its screening results were "
                    "removed.",
                )
                st.rerun()
        with cancel_col:
            if st.button(
                "Cancel",
                key=f"cancel_delete_job_{job.id}",
                use_container_width=True,
            ):
                st.session_state.confirm_delete_job = None
                st.rerun()

    st.markdown("<div style='height:0.8rem'></div>", unsafe_allow_html=True)

    main, side = st.columns([2.15, 1], gap="large")

    with main:
        with st.container(border=True):
            components.section_header("Job description")
            st.markdown(
                '<div class="hs-description" style="margin-top:0.65rem">'
                + components.escape(job.description).replace("\n", "<br>")
                + "</div>",
                unsafe_allow_html=True,
            )

        st.markdown("<div style='height:0.8rem'></div>", unsafe_allow_html=True)

        with st.container(border=True):
            components.section_header(
                "Requirements", "Skills used for deterministic matching"
            )
            st.markdown(
                '<div class="hs-muted" style="margin-top:0.8rem">'
                "Must-have</div>"
                '<div style="margin-top:0.35rem">'
                + components.chips(job.must_have_skills, accent=True)
                + "</div>"
                '<div class="hs-muted" style="margin-top:0.8rem">'
                "Nice-to-have</div>"
                '<div style="margin-top:0.35rem">'
                + components.chips(job.nice_to_have_skills)
                + "</div>",
                unsafe_allow_html=True,
            )

    with side:
        components.metric_card(
            "Resumes screened",
            summary.resume_count,
            "Distinct PDFs scored for this job",
        )
        st.markdown("<div style='height:0.7rem'></div>", unsafe_allow_html=True)
        components.metric_card(
            "Minimum experience",
            (
                f"{job.min_experience_years} yrs"
                if job.min_experience_years > 0
                else "Not stated"
            ),
            "Used for the experience penalty",
        )
        st.markdown("<div style='height:0.9rem'></div>", unsafe_allow_html=True)
        st.markdown(
            '<div class="hs-muted">Created '
            + components.escape(components.format_date(job.created_at))
            + "</div>",
            unsafe_allow_html=True,
        )
        if job.location:
            st.markdown(
                '<div class="hs-muted">Location: '
                + components.escape(job.location)
                + "</div>",
                unsafe_allow_html=True,
            )
        if job.employment_type:
            st.markdown(
                '<div class="hs-muted">Type: '
                + components.escape(job.employment_type)
                + "</div>",
                unsafe_allow_html=True,
            )


def _render_form(service: JobService) -> None:
    editing = isinstance(st.session_state.job_edit, int)
    job = service.get_job(int(st.session_state.job_edit)) if editing else None
    if editing and job is None:
        st.session_state.flash = ("error", "That job no longer exists.")
        st.session_state.job_edit = None
        st.rerun()

    job_id = job.id if job is not None else 0
    nonce = int(st.session_state.form_nonce)
    prefix = f"{'edit' if editing else 'new'}_{job_id}_{nonce}"

    components.page_header(
        "Edit job" if editing else "Create job",
        "Paste a description or upload a .txt file, then set the requirements "
        "used for screening.",
        eyebrow="JOB MANAGEMENT",
    )
    st.button("← All jobs", on_click=_back_to_list)

    st.markdown("<div style='height:0.5rem'></div>", unsafe_allow_html=True)

    title_key = f"job_title_{prefix}"
    location_key = f"job_location_{prefix}"
    employment_key = f"job_employment_{prefix}"
    description_key = f"job_description_{prefix}"
    must_key = f"job_must_{prefix}"
    nice_key = f"job_nice_{prefix}"
    experience_key = f"job_experience_{prefix}"

    initial = {
        title_key: job.title if job else "",
        location_key: job.location if job else "",
        employment_key: job.employment_type if job else "",
        description_key: job.description if job else "",
        must_key: format_skills(job.must_have_skills) if job else "",
        nice_key: format_skills(job.nice_to_have_skills) if job else "",
        experience_key: job.min_experience_years if job else 0,
    }
    for key, value in initial.items():
        if key not in st.session_state:
            st.session_state[key] = value

    uploaded = st.file_uploader(
        "Upload a job description (.txt)",
        type=["txt"],
        key=f"job_upload_{prefix}",
        help="Optional. Paste the description instead if you use another format.",
    )
    if uploaded is not None:
        try:
            uploaded_text = service.read_txt_upload(uploaded)
        except JobValidationError as exc:
            st.error(str(exc))
        else:
            st.caption(
                f"Loaded {len(uploaded_text):,} characters from {uploaded.name}."
            )
            with st.expander("Preview uploaded text", expanded=False):
                st.text(uploaded_text[:4000])
            if st.button(
                "Use uploaded text",
                key=f"use_upload_{prefix}",
                use_container_width=False,
            ):
                st.session_state[description_key] = uploaded_text
                st.rerun()

    with st.form(key=f"job_form_{prefix}", clear_on_submit=False):
        st.text_input("Job title", key=title_key, placeholder="e.g. Backend Engineer")

        location_col, employment_col = st.columns(2)
        with location_col:
            st.text_input(
                "Location (optional)",
                key=location_key,
                placeholder="e.g. Pune, India or Remote",
            )
        with employment_col:
            options = ["", *EMPLOYMENT_TYPES]
            if st.session_state[employment_key] not in options:
                st.session_state[employment_key] = ""
            st.selectbox(
                "Employment type (optional)",
                options,
                key=employment_key,
                format_func=lambda value: value or "Not specified",
            )

        st.text_area(
            "Job description",
            key=description_key,
            height=240,
            placeholder="Paste the full job description here…",
        )

        must_col, nice_col = st.columns(2)
        with must_col:
            st.text_area(
                "Must-have skills",
                key=must_key,
                height=130,
                placeholder="Java, SQL, REST APIs",
                help="Separate skills with commas, semicolons or new lines.",
            )
        with nice_col:
            st.text_area(
                "Nice-to-have skills",
                key=nice_key,
                height=130,
                placeholder="Docker, AWS, PostgreSQL",
                help="Separate skills with commas, semicolons or new lines.",
            )

        st.number_input(
            "Minimum experience (years)",
            min_value=0,
            max_value=50,
            step=1,
            key=experience_key,
            help="Set to 0 if the job description does not state a minimum.",
        )

        submitted = st.form_submit_button(
            "Save changes" if editing else "Create job",
            type="primary",
            use_container_width=True,
        )

    if submitted:
        description = st.session_state[description_key]
        if not description.strip() and uploaded is not None:
            try:
                description = service.read_txt_upload(uploaded)
            except JobValidationError as exc:
                st.error(str(exc))
                return
        try:
            if editing and job is not None:
                updated = service.update_job(
                    job.id,
                    title=st.session_state[title_key],
                    description=description,
                    must_have_skills=st.session_state[must_key],
                    nice_to_have_skills=st.session_state[nice_key],
                    min_experience_years=st.session_state[experience_key],
                    location=st.session_state[location_key],
                    employment_type=st.session_state[employment_key],
                )
                st.session_state.job_view = updated.id
                st.session_state.flash = (
                    "success",
                    f"Saved changes to “{updated.title}”.",
                )
            else:
                created = service.create_job(
                    title=st.session_state[title_key],
                    description=description,
                    must_have_skills=st.session_state[must_key],
                    nice_to_have_skills=st.session_state[nice_key],
                    min_experience_years=st.session_state[experience_key],
                    location=st.session_state[location_key],
                    employment_type=st.session_state[employment_key],
                )
                st.session_state.job_view = created.id
                st.session_state.flash = (
                    "success",
                    f"Created “{created.title}”.",
                )
            st.session_state.job_edit = None
            st.session_state.form_nonce = nonce + 1
            st.rerun()
        except JobValidationError as exc:
            st.error(str(exc))

    if st.button("Cancel", key=f"cancel_form_{prefix}"):
        st.session_state.job_view = job.id if job is not None else None
        st.session_state.job_edit = None
        st.session_state.form_nonce = nonce + 1
        st.rerun()
