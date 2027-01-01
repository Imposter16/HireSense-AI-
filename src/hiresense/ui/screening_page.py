"""Screening workspace: upload PDFs, confirm consent, screen and review.

The page is deliberately thin. Validation, duplicate detection, screening and
persistence all live in :class:`hiresense.services.screening_workspace`.
"""

from __future__ import annotations

import logging

import streamlit as st

from hiresense.errors import LLMConfigError, LLMError
from hiresense.schemas.records import DuplicateDecision, JobRecord
from hiresense.services.job_service import JobService
from hiresense.services.screening_workspace import (
    ScreeningFile,
    ScreeningFileState,
    ScreeningValidationError,
    ScreeningWorkspace,
    format_size,
)
from hiresense.store import HireSenseStore
from hiresense.ui import components

logger = logging.getLogger(__name__)

STATE_KEYS = {
    "screening_files": [],
    "screening_job_id": None,
    "screening_job_selector": None,
    "screening_consent": False,
    "screening_finished": False,
    "screening_api_key": "",
    "screening_upload_nonce": 0,
}

STATUS_TONES = {
    ScreeningFileState.QUEUED: "neutral",
    ScreeningFileState.PROCESSING: "info",
    ScreeningFileState.COMPLETED: "success",
    ScreeningFileState.FAILED: "danger",
    ScreeningFileState.DUPLICATE: "warning",
}


def _ensure_state() -> None:
    for key, value in STATE_KEYS.items():
        if key not in st.session_state:
            st.session_state[key] = value


def _job_id_from_state(value: object) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, str):
        value = value.strip()
        if value.isdecimal():
            return int(value)
    return None


def _select_job() -> None:
    job_id = _job_id_from_state(
        st.session_state.get("screening_job_selector")
    )
    st.session_state.screening_job_id = job_id
    logger.debug("Screening job selected: job_id=%r", job_id)
    _reset()


def _load_active_job(
    store: HireSenseStore, job_id: int | None
) -> JobRecord | None:
    job = store.jobs.get(job_id) if job_id is not None else None
    active = job is not None and job.archived_at is None
    logger.debug(
        "Screening job lookup: job_id=%r found=%s active=%s",
        job_id,
        job is not None,
        active,
    )
    return job if active else None


def _reset() -> None:
    st.session_state.screening_files = []
    st.session_state.screening_consent = False
    st.session_state.screening_finished = False
    st.session_state.screening_upload_nonce = (
        int(st.session_state.screening_upload_nonce) + 1
    )


def _to_jobs() -> None:
    _reset()
    st.session_state.page = "Jobs"
    st.session_state.job_view = None
    st.session_state.job_edit = None


def _render_file_table(files: list[ScreeningFile]) -> str:
    rows = []
    for item in files:
        detail = item.message
        if item.state is ScreeningFileState.COMPLETED and item.result is not None:
            detail = (
                f"{item.result.name} · score {item.result.final_score:.1f} · "
                + detail
            )
        if item.probable_duplicates and item.state is not ScreeningFileState.DUPLICATE:
            names = ", ".join(
                duplicate.name for duplicate in item.probable_duplicates
            )
            detail += f" Possible duplicate: {names}."
        rows.append(
            "<tr>"
            "<td><strong>"
            + components.escape(item.filename)
            + "</strong></td>"
            '<td class="hs-num">'
            + components.escape(format_size(item.size_bytes))
            + "</td>"
            "<td>"
            + components.badge(item.state.value, STATUS_TONES[item.state])
            + "</td>"
            "<td>"
            + components.escape(detail)
            + "</td>"
            "</tr>"
        )
    return (
        '<div class="hs-table-wrap"><table class="hs-table">'
        "<thead><tr>"
        '<th scope="col">File</th>'
        '<th scope="col">Size</th>'
        '<th scope="col">Status</th>'
        '<th scope="col">Details</th>'
        "</tr></thead><tbody>"
        + "".join(rows)
        + "</tbody></table></div>"
    )


def render(store: HireSenseStore) -> None:
    """Render the screening workspace."""
    _ensure_state()
    workspace = ScreeningWorkspace(store)
    logger.debug(
        "Screening page rerun: job_id=%r staged_files=%d",
        _job_id_from_state(st.session_state.get("screening_job_id")),
        len(st.session_state.screening_files),
    )

    components.page_header(
        "Screen resumes",
        "Upload text-based PDFs, review them, then send extracted text to "
        "Groq for scoring against one job.",
        eyebrow="SCREENING WORKSPACE",
    )

    if st.session_state.screening_files:
        _render_review(workspace, store)
        return
    _render_setup(workspace)


def _render_setup(workspace: ScreeningWorkspace) -> None:
    jobs = JobService(workspace.store.database, workspace.store.jobs).list_jobs()

    if not jobs:
        st.session_state.screening_job_id = None
        components.empty_state(
            "Create a job first",
            "Screening compares resumes against a job description and its "
            "must-have and nice-to-have skills. Add an active job, then come "
            "back here.",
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
    selected_job_id = _job_id_from_state(
        st.session_state.get("screening_job_id")
    )
    if selected_job_id not in job_ids:
        selected_job_id = job_ids[0]
    st.session_state.screening_job_id = selected_job_id

    # Streamlit discards widget state on reruns where the selector is absent.
    selector_job_id = _job_id_from_state(
        st.session_state.get("screening_job_selector")
    )
    if selector_job_id not in job_ids or selector_job_id != selected_job_id:
        st.session_state.screening_job_selector = selected_job_id

    st.selectbox(
        "Job to screen against",
        job_ids,
        key="screening_job_selector",
        on_change=_select_job,
        format_func=lambda job_id: next(
            (
                f"{summary.job.title} · {summary.resume_count} resume"
                + ("" if summary.resume_count == 1 else "s")
                + " screened"
                for summary in jobs
                if summary.job.id == job_id
            ),
            f"Job #{job_id}",
        ),
    )

    uploaded = st.file_uploader(
        "Resume PDFs",
        type=["pdf"],
        accept_multiple_files=True,
        key=f"screening_uploader_{int(st.session_state.screening_upload_nonce)}",
        help=(
            "Drag and drop one or more text-based PDFs. Scanned/image-only "
            "PDFs are not supported because HireSense does not use OCR."
        ),
    )

    settings = workspace.settings
    st.caption(
        f"Limits: up to {settings.max_batch_size} PDFs per batch, "
        f"{format_size(settings.max_pdf_bytes)} per PDF, "
        f"{settings.max_pdf_pages} pages each. Text-based PDFs only; no OCR."
    )

    if not uploaded:
        st.markdown("")
        components.empty_state(
            "No files selected yet",
            "Drop PDF resumes above. You will see every file and its size, "
            "then a review step before anything is sent to Groq.",
            icon="↑",
        )
        return

    total_bytes = sum(
        len(upload.getvalue()) if hasattr(upload, "getvalue") else 0
        for upload in uploaded
    )
    components.section_header(
        "Selected files",
        f"{len(uploaded)} file(s) · {format_size(total_bytes)} in total",
    )
    st.markdown(
        _render_file_table(
            [
                ScreeningFile(
                    filename=str(upload.name),
                    size_bytes=(
                        len(upload.getvalue())
                        if hasattr(upload, "getvalue")
                        else 0
                    ),
                    state=ScreeningFileState.QUEUED,
                    message="Ready for validation.",
                )
                for upload in uploaded
            ]
        ),
        unsafe_allow_html=True,
    )

    st.markdown(
        "<div style='height:0.8rem'></div>", unsafe_allow_html=True
    )
    if st.button(
        "Review selected files",
        type="primary",
        use_container_width=False,
    ):
        selected_job_id = _job_id_from_state(
            st.session_state.get("screening_job_id")
        )
        if selected_job_id not in job_ids:
            st.warning("Select an active job before reviewing resumes.")
            return
        try:
            files = workspace.prepare(uploaded, job_id=selected_job_id)
        except ScreeningValidationError as exc:
            st.error(str(exc))
            return
        st.session_state.screening_files = files
        st.session_state.screening_consent = False
        st.session_state.screening_finished = False
        st.rerun()


def _render_review(
    workspace: ScreeningWorkspace, store: HireSenseStore
) -> None:
    files: list[ScreeningFile] = st.session_state.screening_files
    job_id = _job_id_from_state(st.session_state.get("screening_job_id"))
    job = _load_active_job(workspace.store, job_id)
    if job is None:
        _reset()
        st.session_state.screening_job_id = None
        st.warning(
            "The selected job is no longer available. Choose an active job "
            "and select the resumes again."
        )
        _render_setup(workspace)
        return

    if st.session_state.screening_finished:
        _render_summary(workspace, store, job, files)
        return

    st.button("← Change files or job", on_click=_reset)

    components.section_header(
        f"Screening for {job.title}",
        f"{len(files)} file(s) in this batch",
    )
    st.markdown(
        "<div style='height:0.55rem'></div>", unsafe_allow_html=True
    )
    st.markdown(_render_file_table(files), unsafe_allow_html=True)

    duplicates = [
        duplicate
        for item in files
        for duplicate in item.probable_duplicates
        if not duplicate.in_batch
    ]
    if duplicates:
        names = ", ".join(
            sorted({duplicate.name for duplicate in duplicates})
        )
        st.warning(
            "Possible duplicate candidates detected: "
            f"{names}. They are still queued. You can link or ignore the "
            "match after screening, or remove the file now with "
            "“Change files or job”."
        )

    failed = [item for item in files if item.is_failed]
    if failed:
        st.info(
            f"{len(failed)} file(s) failed local validation and will not be "
            "sent to Groq. The remaining files can still be screened."
        )

    st.markdown("<div style='height:0.4rem'></div>", unsafe_allow_html=True)
    st.info(
        "**What is sent to Groq.** Nothing is sent until you tick the consent "
        "box and press Confirm. After that, HireSense extracts the text from "
        "each PDF and sends the text (never the PDF file itself) to Groq, "
        f"your configured LLM provider, using the model `{workspace.settings.model}`. "
        "Hosted screening requires your own Groq API key. PDFs and results stay in the "
        "workspace's private storage; Groq's own retention and privacy "
        "policies apply to the text they receive. Only upload resumes you are "
        "allowed to process."
    )
    st.caption(
        "Scanned or image-only PDFs have no extractable text and fail "
        "validation. HireSense does not perform OCR."
    )

    st.text_input(
        "Groq API key",
        type="password",
        key="screening_api_key",
        help=(
            "Used only in this browser session and never written to the "
            "database or logs. Hosted users must enter their own key. "
            "Only explicit local SQLite development can use a configured fallback."
        ),
    )
    st.checkbox(
        "I understand that resume text will be sent to Groq for analysis.",
        key="screening_consent",
    )

    pending = sum(1 for item in files if item.is_pending)
    if pending == 0:
        st.warning(
            "No files are queued. All selected files are duplicates or "
            "failed validation. Use “Change files or job” to choose again."
        )
        return

    if st.button(
        f"Confirm and screen {pending} resume(s)",
        type="primary",
        use_container_width=False,
        disabled=not st.session_state.screening_consent,
    ):
        job = _load_active_job(
            workspace.store,
            _job_id_from_state(st.session_state.get("screening_job_id")),
        )
        if job is None:
            _reset()
            st.session_state.screening_job_id = None
            st.warning(
                "The selected job is no longer active. Choose an active job "
                "and select the resumes again."
            )
            st.rerun()
            return
        _run_screen(workspace, job, files, api_key=_api_key())


def _api_key() -> str | None:
    value = str(st.session_state.get("screening_api_key", "")).strip()
    return value or None


def _run_screen(
    workspace: ScreeningWorkspace,
    job: JobRecord,
    files: list[ScreeningFile],
    *,
    api_key: str | None,
    retry: bool = False,
) -> None:
    total = (
        workspace.retryable_failures(files)
        if retry
        else sum(1 for item in files if item.is_pending)
    )
    progress = st.progress(0.0, text="Starting…")
    placeholder = st.empty()

    def on_update(current: list[ScreeningFile]) -> None:
        remaining = sum(
            1
            for item in current
            if item.state
            in (ScreeningFileState.QUEUED, ScreeningFileState.PROCESSING)
        )
        done = max(0, min(total, total - remaining))
        progress.progress(
            done / total if total else 1.0,
            text=f"Processed {done} of {total}",
        )
        placeholder.markdown(
            _render_file_table(current), unsafe_allow_html=True
        )

    placeholder.markdown(_render_file_table(files), unsafe_allow_html=True)
    try:
        if retry:
            workspace.retry_failed(
                files, job, api_key=api_key, on_update=on_update
            )
        else:
            workspace.screen(
                files, job, api_key=api_key, on_update=on_update
            )
    except LLMConfigError as exc:
        progress.empty()
        placeholder.empty()
        st.error(str(exc))
        return
    except LLMError as exc:
        progress.empty()
        placeholder.empty()
        st.error(str(exc))
        return

    progress.progress(1.0, text="Batch finished")
    st.session_state.screening_finished = True
    st.rerun()


def _render_summary(
    workspace: ScreeningWorkspace,
    store: HireSenseStore,
    job: JobRecord,
    files: list[ScreeningFile],
) -> None:
    st.button("← Screen more resumes", on_click=_reset)

    counts = workspace.counts(files)
    completed = counts[ScreeningFileState.COMPLETED]
    failed = counts[ScreeningFileState.FAILED]
    duplicates = counts[ScreeningFileState.DUPLICATE]

    components.page_header(
        "Screening summary",
        f"Batch for {job.title} finished. Results are saved in your private workspace.",
        eyebrow="BATCH COMPLETE",
    )

    st.markdown("<div style='height:0.55rem'></div>", unsafe_allow_html=True)
    columns = st.columns(4, gap="medium")
    cards = [
        ("Completed", completed, "Saved with a score"),
        ("Failed", failed, "Did not produce a saved result"),
        ("Duplicates", duplicates, "Skipped before reaching Groq"),
        ("Files", len(files), "In this batch"),
    ]
    for column, (label, value, helper) in zip(columns, cards):
        with column:
            components.metric_card(label, value, helper)

    st.markdown("<div style='height:1rem'></div>", unsafe_allow_html=True)
    st.markdown(_render_file_table(files), unsafe_allow_html=True)

    if completed == 0:
        st.warning(
            "No resumes were completed in this batch. Fix the failed files "
            "or check the Groq connection, then try again."
        )

    retryable = workspace.retryable_failures(files)
    if retryable:
        st.markdown(
            "<div style='height:0.4rem'></div>", unsafe_allow_html=True
        )
        st.warning(
            f"{retryable} failed resume(s) can be retried. Only failed files "
            "are sent again; completed resumes are never re-run."
        )
        st.text_input(
            "Groq API key",
            type="password",
            key="screening_api_key",
            help="Enter your own key if needed to retry. It stays in this session.",
        )
        if st.button(
            f"Retry {retryable} failed resume(s)",
            type="secondary",
        ):
            _run_screen(
                workspace,
                job,
                files,
                api_key=_api_key(),
                retry=True,
            )

    _render_duplicate_review(store, files)


def _render_duplicate_review(
    store: HireSenseStore, files: list[ScreeningFile]
) -> None:
    reviewable = [
        item
        for item in files
        if item.state is ScreeningFileState.COMPLETED
        and item.candidate_id is not None
        and any(
            duplicate.candidate_id is not None
            for duplicate in item.probable_duplicates
        )
    ]
    if not reviewable:
        return

    st.markdown("<div style='height:1rem'></div>", unsafe_allow_html=True)
    components.section_header(
        "Possible duplicate candidates",
        "Confirm whether each new resume belongs to an existing candidate.",
    )
    for item in reviewable:
        with st.expander(
            f"{item.filename} · candidate #{item.candidate_id}", expanded=False
        ):
            for duplicate in item.probable_duplicates:
                if duplicate.candidate_id is None:
                    continue
                st.markdown(
                    '<div class="hs-job-title">'
                    + components.escape(duplicate.name)
                    + "</div>"
                    '<div class="hs-job-meta">'
                    + components.escape(duplicate.reason)
                    + "</div>",
                    unsafe_allow_html=True,
                )
                link_col, ignore_col, _ = st.columns([1.3, 1.3, 2.4])
                with link_col:
                    if st.button(
                        "Link as same person",
                        key=(
                            f"link_{item.candidate_id}_"
                            f"{duplicate.candidate_id}"
                        ),
                        use_container_width=True,
                    ):
                        store.decide_duplicate(
                            item.candidate_id,
                            duplicate.candidate_id,
                            DuplicateDecision.LINKED,
                        )
                        item.probable_duplicates.remove(duplicate)
                        st.session_state.flash = (
                            "success",
                            f"Linked {item.filename} to {duplicate.name}.",
                        )
                        st.rerun()
                with ignore_col:
                    if st.button(
                        "Not a duplicate",
                        key=(
                            f"ignore_{item.candidate_id}_"
                            f"{duplicate.candidate_id}"
                        ),
                        use_container_width=True,
                    ):
                        store.decide_duplicate(
                            item.candidate_id,
                            duplicate.candidate_id,
                            DuplicateDecision.IGNORED,
                        )
                        item.probable_duplicates.remove(duplicate)
                        st.session_state.flash = (
                            "info",
                            f"Ignored the duplicate match for "
                            f"{item.filename}.",
                        )
                        st.rerun()
