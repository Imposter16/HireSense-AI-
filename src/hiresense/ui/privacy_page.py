"""Privacy, responsible use and local-data deletion controls."""

from __future__ import annotations

import streamlit as st

from hiresense.config import model_name
from hiresense.store import HireSenseStore
from hiresense.ui import components

STATE_KEYS = {
    "privacy_clear_nonce": 0,
}

CLEARED_STATE = (
    "candidate_view",
    "ranking_job_id",
    "ranking_job_committed",
    "ranking_selected",
    "ranking_compare",
    "screening_files",
    "screening_finished",
    "screening_job_id",
    "screening_job_selector",
    "job_view",
    "job_edit",
    "confirm_archive",
    "confirm_delete_job",
)


def _ensure_state() -> None:
    for key, value in STATE_KEYS.items():
        if key not in st.session_state:
            st.session_state[key] = value


def _to_jobs() -> None:
    st.session_state.page = "Jobs"
    st.session_state.job_view = None
    st.session_state.job_edit = None


def _to_candidates() -> None:
    st.session_state.page = "Candidates"
    st.session_state.candidate_view = None


def _bullets(items: list[str]) -> str:
    return (
        "<ul style='margin:0.45rem 0 0 0; padding-left:1.1rem; color:#334155; "
        "font-size:0.87rem; line-height:1.6'>"
        + "".join("<li>" + components.escape(item) + "</li>" for item in items)
        + "</ul>"
    )


def render(store: HireSenseStore) -> None:
    """Render the privacy and responsible-use screen."""
    _ensure_state()

    components.page_header(
        "Privacy & data",
        "Where candidate data lives, what leaves this machine, how scores "
        "should be read, and how to delete local data.",
        eyebrow="RESPONSIBLE USE",
    )

    st.info(
        "**HireSense is an HR screening assistant, not an autonomous hiring "
        "decision system.** It extracts and compares job-relevant evidence, "
        "but every shortlist, rejection and hold decision must be made by a "
        "person."
    )

    left, right = st.columns([1.65, 1], gap="large")

    with left:
        _render_storage(store)
        st.markdown("<div style='height:0.7rem'></div>", unsafe_allow_html=True)
        _render_transmission()
        st.markdown("<div style='height:0.7rem'></div>", unsafe_allow_html=True)
        _render_responsible_use()
        st.markdown("<div style='height:0.7rem'></div>", unsafe_allow_html=True)
        _render_scoring_limits()

    with right:
        _render_deletion(store)
        st.markdown("<div style='height:0.7rem'></div>", unsafe_allow_html=True)
        _render_individual_deletion()
        st.markdown("<div style='height:0.7rem'></div>", unsafe_allow_html=True)
        _render_tips()


def _render_storage(store: HireSenseStore) -> None:
    candidate_count = store.candidates.count()
    job_count = store.jobs.count()
    screening_count = store.screenings.count()
    try:
        pdf_count = len(list(store.storage.uploads_dir.glob("*.pdf")))
    except OSError:  # pragma: no cover - defensive for unusual file systems
        pdf_count = 0

    with st.container(border=True):
        components.section_header(
            "Where your data lives",
            "Everything stays in one local folder on this machine.",
        )
        st.markdown(
            _bullets(
                [
                    f"Data folder: {store.data_dir}",
                    "SQLite database: hiresense.db (jobs, candidates, scores, "
                    "notes, duplicate decisions).",
                    "Uploaded PDFs: uploads/<sha256>.pdf, named by content "
                    "hash rather than the original filename.",
                    f"Stored now: {candidate_count} candidate(s), "
                    f"{job_count} job(s), {screening_count} screening result(s), "
                    f"{pdf_count} PDF file(s).",
                    "The data folder, uploads and common report names are "
                    "listed in .gitignore and are not served as a public or "
                    "static folder.",
                    "PDFs can only be opened through an explicit download in "
                    "the candidate profile; there is no public URL to a resume.",
                ]
            ),
            unsafe_allow_html=True,
        )


def _render_transmission() -> None:
    with st.container(border=True):
        components.section_header(
            "What leaves this machine",
            "Only when you confirm screening.",
        )
        st.markdown(
            _bullets(
                [
                    "Extracted resume text is sent to Groq, the configured "
                    f"LLM provider, using the model '{model_name()}' from "
                    "GROQ_MODEL. The PDF file itself is not uploaded.",
                    "The Screening screen shows a disclosure and requires an "
                    "explicit confirmation before any resume text is sent. "
                    "Without that confirmation, no provider request is made.",
                    "Your API key is read from the session field, environment, "
                    ".env or Streamlit secrets. It is never written to the "
                    "database, CSV files or logs.",
                    "Groq's own retention and privacy terms apply to the text "
                    "they receive. Only upload resumes you are allowed to "
                    "process.",
                    "HireSense itself sends no analytics, telemetry or resume "
                    "data anywhere else.",
                ]
            ),
            unsafe_allow_html=True,
        )


def _render_responsible_use() -> None:
    with st.container(border=True):
        components.section_header(
            "Responsible use",
            "What HireSense deliberately does not do.",
        )
        st.markdown(
            _bullets(
                [
                    "It does not score religion, caste, race, ethnicity, "
                    "gender, disability, age, marital status, political views "
                    "or any other protected or sensitive attribute.",
                    "Contact details such as email, phone and address are "
                    "stored for HR contact only. They are never part of the "
                    "keyword or LLM fit score.",
                    "Experience is never inferred from age or graduation year. "
                    "The estimate comes from the resume text and is labelled "
                    "as an AI estimate with uncertainty.",
                    "Only professional employment is listed as employment "
                    "history. Internships, academic projects and education are "
                    "not treated as professional employment.",
                    "Missing skills are shown as 'not found in the resume', "
                    "not as proof that a candidate lacks the skill.",
                    "Manual review status and notes are always available, and "
                    "HireSense never rejects a candidate automatically.",
                ]
            ),
            unsafe_allow_html=True,
        )


def _render_scoring_limits() -> None:
    with st.container(border=True):
        components.section_header(
            "How the scores work",
            "Stored components, not a hiring verdict.",
        )
        st.markdown(
            _bullets(
                [
                    "Keyword score: deterministic whole-phrase matching of the "
                    "job's must-have and nice-to-have skills against resume "
                    "text. Synonyms and aliases are not normalised yet.",
                    "LLM fit score: a 0-100 assessment generated by Groq from "
                    "the resume text and job requirements. It can be wrong, "
                    "overconfident or biased by wording.",
                    "Final score: 0.7 × keyword + 0.3 × LLM, multiplied by 0.85 "
                    "when the experience estimate is below the job minimum.",
                    "Experience comes from an AI extraction and carries an "
                    "uncertainty label. It is not verified employment history.",
                    "Use the profile's score components and evidence to check "
                    "the result yourself. Do not treat the final score as an "
                    "automatic pass/fail line.",
                ]
            ),
            unsafe_allow_html=True,
        )


def _render_deletion(store: HireSenseStore) -> None:
    with st.container(border=True):
        components.section_header(
            "Delete all local data",
            "Permanent and irreversible.",
        )
        candidate_count = store.candidates.count()
        job_count = store.jobs.count()
        st.markdown(
            f"<div class='hs-muted' style='margin-top:0.5rem'>"
            f"{candidate_count} candidate record(s), {job_count} job(s), all "
            "screening results, notes and stored PDFs will be removed from "
            "this machine.</div>",
            unsafe_allow_html=True,
        )
        nonce = int(st.session_state.privacy_clear_nonce)
        confirm = st.checkbox(
            "I understand this permanently deletes every local candidate, "
            "job, result and stored PDF.",
            key=f"privacy_clear_confirm_{nonce}",
        )
        if st.button(
            "Delete all local data",
            type="primary",
            use_container_width=True,
            disabled=not confirm,
            key=f"privacy_clear_button_{nonce}",
        ):
            removed = store.clear_local_data(confirm=True)
            for key in CLEARED_STATE:
                st.session_state.pop(key, None)
            st.session_state.privacy_clear_nonce = nonce + 1
            st.session_state.flash = (
                "success",
                f"Deleted all local data. Removed {removed} stored PDF file(s).",
            )
            st.rerun()
        st.caption(
            "This does not delete files you exported or copies of resumes "
            "kept elsewhere. Remove those yourself."
        )


def _render_individual_deletion() -> None:
    with st.container(border=True):
        components.section_header(
            "Delete individual records",
            "Use the record's own screen for a scoped deletion.",
        )
        st.markdown(
            "<div class='hs-muted' style='margin-top:0.5rem'>Candidate "
            "profiles and job records each have a confirmed delete action. "
            "Deleting a candidate also removes their screening results and any "
            "PDF no longer used by another candidate.</div>",
            unsafe_allow_html=True,
        )
        st.button(
            "Open candidates",
            use_container_width=True,
            on_click=_to_candidates,
        )
        st.button(
            "Open jobs",
            use_container_width=True,
            on_click=_to_jobs,
        )


def _render_tips() -> None:
    with st.container(border=True):
        components.section_header("Data hygiene", "Small habits that help.")
        st.markdown(
            _bullets(
                [
                    "Use synthetic resumes for demos, screenshots and issues.",
                    "Delete exported CSV files when you no longer need them; "
                    "they contain candidate personal data.",
                    "Revoke unused Groq keys in the Groq console.",
                    "Keep .env, .streamlit/secrets.toml and the data folder out "
                    "of version control.",
                ]
            ),
            unsafe_allow_html=True,
        )
