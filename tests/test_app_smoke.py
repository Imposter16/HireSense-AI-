"""Headless Streamlit smoke tests using synthetic local data.

These exercise the real app script, navigation, form submission and the
archive confirmation. No network or API key is involved.
"""

from __future__ import annotations

import logging
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from hiresense import auth, config
from hiresense.schemas.candidate import ScreeningResult
from hiresense.schemas.job import JDKeywords
from hiresense.schemas.records import ReviewStatus
from hiresense.services.screening_workspace import (
    ScreeningFile,
    ScreeningFileState,
    ScreeningWorkspace,
)
from hiresense.store import HireSenseStore
from pdf_factory import make_text_pdf

ROOT = Path(__file__).resolve().parents[1]
WORKSPACE_ID = "a" * 64


def find_button(app: AppTest, label: str):
    return next(button for button in app.button if button.label == label)


def set_input(app: AppTest, label: str, value: str) -> None:
    widget = next(item for item in app.text_input if item.label == label)
    widget.set_value(value)


def set_area(app: AppTest, label: str, value: str) -> None:
    widget = next(item for item in app.text_area if item.label == label)
    widget.set_value(value)


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch):
    data_dir = tmp_path / "data"
    monkeypatch.setenv("HIRESENSE_DATA_DIR", str(data_dir))
    monkeypatch.setattr(config, "_streamlit_secret", lambda name: None)
    identity = auth.WorkspaceIdentity(
        issuer=auth.GOOGLE_CANONICAL_ISSUER,
        subject="synthetic-test-user",
        identity_key="a" * 64,
    )
    monkeypatch.setattr(auth, "current_identity", lambda: identity)
    monkeypatch.setattr(
        HireSenseStore,
        "for_identity",
        classmethod(
            lambda cls, identity, *, data_root=None: cls(
                data_dir, workspace_id=WORKSPACE_ID
            )
        ),
    )
    app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=60)
    app.run()
    return app, data_dir


def test_unauthenticated_app_only_renders_sign_in(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr(config, "_streamlit_secret", lambda name: None)
    monkeypatch.setattr(auth, "current_identity", lambda: None)
    monkeypatch.setattr(auth, "oidc_configuration_ready", lambda: True)
    app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=60)

    app.run()

    assert list(app.exception) == []
    assert any(button.label == "Continue with Google" for button in app.button)
    assert not any(button.label == "Create job" for button in app.button)
    assert len(app.file_uploader) == 0


def test_managed_default_is_authenticated_read_only_synthetic_demo(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("HIRESENSE_STORAGE_MODE", "managed")
    monkeypatch.delenv("HIRESENSE_LOCAL_DEV", raising=False)
    monkeypatch.delenv("HIRESENSE_MANAGED_HR_ENABLED", raising=False)
    monkeypatch.setattr(config, "managed_hr_workflows_enabled", lambda: False)
    identity = auth.WorkspaceIdentity(
        issuer=auth.GOOGLE_CANONICAL_ISSUER,
        subject="synthetic-demo-user",
        identity_key="b" * 64,
    )
    monkeypatch.setattr(auth, "current_identity", lambda: identity)
    monkeypatch.setattr(
        HireSenseStore,
        "for_identity",
        classmethod(
            lambda cls, identity, *, data_root=None: pytest.fail(
                "read-only demo must not open persistence"
            )
        ),
    )
    monkeypatch.setattr(
        config,
        "managed_storage_config",
        lambda: pytest.fail("read-only demo must not initialize storage"),
    )
    import hiresense.services.screening_workspace as screening_workspace

    monkeypatch.setattr(
        screening_workspace,
        "build_provider",
        lambda *args, **kwargs: pytest.fail(
            "read-only demo must not create an AI provider"
        ),
    )
    app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=60)

    app.run()

    assert list(app.exception) == []
    navigation = [
        "▦  Dashboard",
        "◈  Screening",
        "◉  Candidates",
        "▤  Job Management",
        "◇  Privacy & data",
    ]

    def assert_read_only_demo(page_title: str, expected_content: str) -> None:
        assert list(app.exception) == []
        assert any(item.value == page_title for item in app.title)
        visible_copy = "\n".join(
            [item.value for item in app.markdown]
            + [item.value for item in app.info]
        )
        assert expected_content in visible_copy
        assert "synthetic demo" in visible_copy.lower()
        assert "groq" not in visible_copy.lower()
        assert "object storage" not in visible_copy.lower()
        assert len(app.file_uploader) == 0
        assert len(app.get("download_button")) == 0
        assert len(app.text_input) == 0
        assert len(app.text_area) == 0
        assert len(app.selectbox) == 0
        assert [button.label for button in app.button] == navigation + ["Sign out"]

    assert_read_only_demo("Dashboard", "Casey Example")
    for nav_label, page_title, expected_content in (
        (navigation[1], "Screening", "Taylor Sample"),
        (navigation[2], "Candidates", "casey@example.invalid"),
        (navigation[3], "Job Management", "Sample Platform Engineer"),
        (navigation[4], "Privacy & data", "fictional records"),
    ):
        find_button(app, nav_label).click().run()
        assert_read_only_demo(page_title, expected_content)


def test_hosted_sqlite_mode_shows_error_without_opening_store(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.delenv("HIRESENSE_LOCAL_DEV", raising=False)
    monkeypatch.setenv("HIRESENSE_STORAGE_MODE", "sqlite-dev")
    identity = auth.WorkspaceIdentity(
        issuer=auth.GOOGLE_CANONICAL_ISSUER,
        subject="hosted-sqlite-user",
        identity_key="c" * 64,
    )
    monkeypatch.setattr(auth, "current_identity", lambda: identity)
    monkeypatch.setattr(
        HireSenseStore,
        "for_identity",
        classmethod(
            lambda cls, identity, *, data_root=None: pytest.fail(
                "hosted SQLite rejection must happen before store creation"
            )
        ),
    )
    app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=60)

    app.run()

    assert list(app.exception) == []
    assert any("hosted runtime" in item.value for item in app.error)
    assert len(app.file_uploader) == 0


def test_empty_dashboard_renders(workspace) -> None:
    app, data_dir = workspace

    assert list(app.exception) == []
    assert any("Your workspace is ready" in item.value for item in app.markdown)
    assert any(button.label == "Create job" for button in app.button)
    assert HireSenseStore(data_dir, workspace_id=WORKSPACE_ID).jobs.count() == 0


def test_sqlite_dev_mode_keeps_full_workspace_navigation(
    workspace, monkeypatch
) -> None:
    app, _ = workspace
    monkeypatch.setenv("HIRESENSE_STORAGE_MODE", "sqlite-dev")

    app.run()

    assert list(app.exception) == []
    assert any("Your workspace is ready" in item.value for item in app.markdown)
    assert any(button.label == "Create job" for button in app.button)
    assert any(button.label == "◈  Screening" for button in app.button)


def test_screening_page_requires_a_job(workspace) -> None:
    app, _ = workspace

    find_button(app, "◈  Screening").click().run()

    assert list(app.exception) == []
    assert any("Create a job first" in item.value for item in app.markdown)
    assert any(
        button.label == "Go to Job Management" for button in app.button
    )


def test_screening_page_initializes_none_job_selection(workspace) -> None:
    app, data_dir = workspace
    job = HireSenseStore(data_dir, workspace_id=WORKSPACE_ID).jobs.create(
        JDKeywords(
            job_title="Backend Engineer",
            must_have_skills=["Java"],
            nice_to_have_skills=[],
            min_experience_years=0,
        ),
        "Build backend services.",
    )
    app.session_state["page"] = "Screening"
    app.session_state["screening_job_id"] = None

    app.run()

    assert list(app.exception) == []
    assert app.selectbox[0].value == job.id
    assert len(app.file_uploader) == 1


def test_screening_page_discards_staged_files_without_job_selection(
    workspace,
) -> None:
    app, data_dir = workspace
    job = HireSenseStore(data_dir, workspace_id=WORKSPACE_ID).jobs.create(
        JDKeywords(
            job_title="Backend Engineer",
            must_have_skills=["Java"],
            nice_to_have_skills=[],
            min_experience_years=0,
        ),
        "Build backend services.",
    )
    app.session_state["page"] = "Screening"
    app.session_state["screening_job_id"] = None
    app.session_state["screening_files"] = [
        ScreeningFile(
            filename="resume.pdf",
            size_bytes=128,
            state=ScreeningFileState.QUEUED,
            message="Ready for validation.",
        )
    ]

    app.run()

    assert list(app.exception) == []
    assert app.session_state["screening_files"] == []
    assert app.selectbox[0].value == job.id
    assert any(
        "selected job is no longer available" in item.value
        for item in app.warning
    )


def test_screening_page_reviews_files_for_valid_selected_job(workspace) -> None:
    app, data_dir = workspace
    job = HireSenseStore(data_dir, workspace_id=WORKSPACE_ID).jobs.create(
        JDKeywords(
            job_title="Backend Engineer",
            must_have_skills=["Java"],
            nice_to_have_skills=[],
            min_experience_years=0,
        ),
        "Build backend services.",
    )
    app.session_state["page"] = "Screening"
    app.session_state["screening_job_id"] = job.id
    app.session_state["screening_files"] = [
        ScreeningFile(
            filename="resume.pdf",
            size_bytes=128,
            state=ScreeningFileState.QUEUED,
            message="Ready for validation.",
        )
    ]

    app.run()

    assert list(app.exception) == []
    assert any(
        "Screening for Backend Engineer" in item.value
        for item in app.markdown
    )
    assert any(
        "Confirm and screen 1 resume" in button.label for button in app.button
    )


def test_screening_job_persists_through_upload_key_and_scan(
    workspace, monkeypatch, caplog
) -> None:
    caplog.set_level(logging.DEBUG, logger="hiresense.ui.screening_page")
    app, data_dir = workspace
    store = HireSenseStore(data_dir, workspace_id=WORKSPACE_ID)
    store.jobs.create(
        JDKeywords(
            job_title="Older role",
            must_have_skills=["Java"],
            nice_to_have_skills=[],
            min_experience_years=0,
        ),
        "Build backend services.",
    )
    selected_job = store.jobs.create(
        JDKeywords(
            job_title="Selected role",
            must_have_skills=["Python"],
            nice_to_have_skills=[],
            min_experience_years=0,
        ),
        "Build data services.",
    )
    scan_calls = []

    def fake_screen(
        workspace,
        files,
        job,
        *,
        api_key=None,
        on_update=None,
        provider=None,
        sleep=None,
    ):
        scan_calls.append((job.id, api_key is not None, len(files)))
        for item in files:
            item.state = ScreeningFileState.COMPLETED
            item.message = "Test screening completed."
        return files

    monkeypatch.setattr(ScreeningWorkspace, "screen", fake_screen)
    app.session_state["page"] = "Screening"
    app.run()
    app.selectbox[0].set_value(selected_job.id).run()
    assert app.session_state["screening_job_id"] == selected_job.id

    app.file_uploader[0].set_value(
        [
            (
                "first.pdf",
                make_text_pdf("Jane Doe jane@example.com Python"),
                "application/pdf",
            ),
            (
                "second.pdf",
                make_text_pdf("Sam Roe sam@example.com Python experience"),
                "application/pdf",
            ),
        ]
    ).run()
    assert app.session_state["screening_job_id"] == selected_job.id

    find_button(app, "Review selected files").click().run()
    assert list(app.exception) == []
    assert app.session_state["screening_job_id"] == selected_job.id

    api_key = "test-key-not-for-logs"
    next(
        item for item in app.text_input if item.label == "Groq API key"
    ).set_value(api_key).run()
    assert app.session_state["screening_job_id"] == selected_job.id

    app.checkbox[0].set_value(True).run()
    assert app.session_state["screening_job_id"] == selected_job.id
    find_button(app, "Confirm and screen 2 resume(s)").click().run()

    assert list(app.exception) == []
    assert scan_calls == [(selected_job.id, True, 2)]
    assert app.session_state["screening_job_id"] == selected_job.id
    assert f"job_id={selected_job.id}" in caplog.text
    assert api_key not in caplog.text


def test_screening_page_recovers_from_invalid_job_id(workspace) -> None:
    app, data_dir = workspace
    job = HireSenseStore(data_dir, workspace_id=WORKSPACE_ID).jobs.create(
        JDKeywords(
            job_title="Backend Engineer",
            must_have_skills=["Java"],
            nice_to_have_skills=[],
            min_experience_years=0,
        ),
        "Build backend services.",
    )
    app.session_state["page"] = "Screening"
    app.session_state["screening_job_id"] = 999999
    app.session_state["screening_files"] = [
        ScreeningFile(
            filename="resume.pdf",
            size_bytes=128,
            state=ScreeningFileState.QUEUED,
            message="Ready for validation.",
        )
    ]

    app.run()

    assert list(app.exception) == []
    assert app.session_state["screening_files"] == []
    assert app.selectbox[0].value == job.id
    assert any(
        "selected job is no longer available" in item.value
        for item in app.warning
    )


def test_screening_page_lists_active_jobs(workspace) -> None:
    app, data_dir = workspace
    store = HireSenseStore(data_dir, workspace_id=WORKSPACE_ID)
    store.jobs.create(
        JDKeywords(
            job_title="Backend Engineer",
            must_have_skills=["Java"],
            nice_to_have_skills=[],
            min_experience_years=0,
        ),
        "Build backend services.",
    )
    app.run()

    find_button(app, "◈  Screening").click().run()

    assert list(app.exception) == []
    assert any("Screen resumes" in item.value for item in app.markdown)
    assert len(app.file_uploader) == 1
    assert app.file_uploader[0].label == "Resume PDFs"


def seed_screening(data_dir: Path) -> tuple[int, int]:
    """Create one job, candidate and saved screening for UI tests."""
    store = HireSenseStore(data_dir, workspace_id=WORKSPACE_ID)
    job = store.jobs.create(
        JDKeywords(
            job_title="Backend Engineer",
            must_have_skills=["Java", "SQL", "Go"],
            nice_to_have_skills=["Docker"],
            min_experience_years=1,
        ),
        "Build backend services.",
    )
    pdf = data_dir.parent / "jane.pdf"
    pdf.write_bytes(
        make_text_pdf(
            "Jane Doe jane@example.com +91 98765 43210 Java SQL Docker"
        )
    )
    intake = store.add_candidate_from_pdf(
        name="Jane Doe",
        email="jane@example.com",
        phone="9876543210",
        pdf_path=pdf,
    )
    store.screenings.save(
        job_id=job.id,
        candidate_id=intake.candidate.id,
        resume_file_id=intake.file.id,
        result=ScreeningResult(
            file=intake.file.original_filename,
            name="Jane Doe",
            phone="9876543210",
            email="jane@example.com",
            experience_years=3.0,
            keyword_score=66.7,
            llm_score=75,
            final_score=69.2,
            matched_must_have="Java",
            matched_nice_to_have="Docker",
            reason="Relevant backend experience.",
        ),
    )
    return job.id, intake.candidate.id


def seed_candidate(
    data_dir: Path,
    *,
    job_id: int,
    name: str,
    email: str,
    filename: str,
    final_score: float,
) -> int:
    """Add one more screened candidate to an existing job."""
    store = HireSenseStore(data_dir, workspace_id=WORKSPACE_ID)
    pdf = data_dir.parent / filename
    pdf.write_bytes(make_text_pdf(f"{name} {email} Java SQL Docker"))
    intake = store.add_candidate_from_pdf(
        name=name, email=email, phone="", pdf_path=pdf
    )
    store.screenings.save(
        job_id=job_id,
        candidate_id=intake.candidate.id,
        resume_file_id=intake.file.id,
        result=ScreeningResult(
            file=intake.file.original_filename,
            name=name,
            phone="",
            email=email,
            experience_years=1.0,
            keyword_score=60.0,
            llm_score=55,
            final_score=final_score,
            matched_must_have="Java, SQL",
            matched_nice_to_have="",
            reason="Partial match.",
        ),
    )
    return intake.candidate.id


def test_candidates_page_without_jobs(workspace) -> None:
    app, _ = workspace

    find_button(app, "◉  Candidates").click().run()

    assert list(app.exception) == []
    assert any("No jobs to rank yet" in item.value for item in app.markdown)


def test_candidate_ranking_and_profile_render(workspace) -> None:
    app, data_dir = workspace
    _, candidate_id = seed_screening(data_dir)
    app.run()

    find_button(app, "◉  Candidates").click().run()

    assert list(app.exception) == []
    assert any("Candidate ranking" in item.value for item in app.markdown)
    assert any("Jane Doe" in item.value for item in app.markdown)
    assert any(
        "Missing must-have" in item.value for item in app.markdown
    )

    for action, status in (
        ("Shortlist", ReviewStatus.SHORTLISTED),
        ("Reject", ReviewStatus.REJECTED),
        ("On Hold", ReviewStatus.ON_HOLD),
        ("Needs Review", ReviewStatus.NEEDS_REVIEW),
    ):
        find_button(app, action).click().run()
        assert list(app.exception) == []
        saved = HireSenseStore(data_dir, workspace_id=WORKSPACE_ID).candidates.get(candidate_id)
        assert saved is not None
        assert saved.review_status is status
        assert any(status.value in item.value for item in app.markdown)

    find_button(app, "View profile").click().run()
    assert list(app.exception) == []
    assert any("CANDIDATE PROFILE" in item.value for item in app.markdown)
    assert any("Employment history" in item.value for item in app.markdown)
    assert any("AI assessment" in item.value for item in app.markdown)
    assert any("HR notes" in item.value for item in app.markdown)
    assert len(app.text_area) == 1


def test_candidates_empty_job_has_no_export_message(workspace) -> None:
    app, data_dir = workspace
    HireSenseStore(data_dir, workspace_id=WORKSPACE_ID).jobs.create(
        JDKeywords(
            job_title="Backend Engineer",
            must_have_skills=["Java"],
            nice_to_have_skills=[],
            min_experience_years=0,
        ),
        "Build backend services.",
    )
    app.run()

    find_button(app, "◉  Candidates").click().run()

    assert list(app.exception) == []
    assert any(
        "no candidates to export" in item.value.lower()
        for item in [*app.markdown, *app.info]
    )


def test_candidate_comparison_and_csv_export(workspace) -> None:
    app, data_dir = workspace
    job_id, first_id = seed_screening(data_dir)
    second_id = seed_candidate(
        data_dir,
        job_id=job_id,
        name="Sam Applicant",
        email="sam@example.com",
        filename="sam.pdf",
        final_score=55.5,
    )
    app.run()

    find_button(app, "◉  Candidates").click().run()
    assert list(app.exception) == []
    assert len(app.multiselect) == 2

    app.multiselect[1].set_value([first_id, second_id]).run()

    assert list(app.exception) == []
    assert any(
        "Candidate comparison" in item.value for item in app.markdown
    )
    assert any(
        "not an automatic hiring recommendation" in item.value
        for item in app.caption
    )
    download_buttons = app.get("download_button")
    assert len(download_buttons) >= 1

    app.radio[0].set_value("full").run()

    assert list(app.exception) == []
    assert any(
        "full job list" in item.value.lower() for item in app.caption
    )


def test_privacy_page_renders_and_clears_all_data(workspace) -> None:
    app, data_dir = workspace
    seed_screening(data_dir)
    app.run()

    find_button(app, "◇  Privacy & data").click().run()

    assert list(app.exception) == []
    assert any("RESPONSIBLE USE" in item.value for item in app.markdown)
    assert any(
        "not an autonomous hiring decision" in item.value for item in app.info
    )
    store = HireSenseStore(data_dir, workspace_id=WORKSPACE_ID)
    assert store.candidates.count() == 1
    assert store.jobs.count() == 1

    confirm = next(
        box for box in app.checkbox if "permanently" in box.label
    )
    confirm.set_value(True).run()
    assert list(app.exception) == []

    find_button(app, "Delete all workspace data").click().run()

    assert list(app.exception) == []
    cleared = HireSenseStore(data_dir, workspace_id=WORKSPACE_ID)
    assert cleared.candidates.count() == 0
    assert cleared.jobs.count() == 0
    assert cleared.screenings.count() == 0
    assert list((data_dir / "uploads").iterdir()) == []
    assert any("Deleted workspace data" in item.value for item in app.success)


def test_candidate_delete_from_profile(workspace) -> None:
    app, data_dir = workspace
    _, candidate_id = seed_screening(data_dir)
    app.run()

    find_button(app, "◉  Candidates").click().run()
    find_button(app, "View profile").click().run()
    assert list(app.exception) == []

    confirm = next(
        box for box in app.checkbox if "Delete this candidate" in box.label
    )
    confirm.set_value(True).run()
    find_button(app, "Delete candidate").click().run()

    assert list(app.exception) == []
    store = HireSenseStore(data_dir, workspace_id=WORKSPACE_ID)
    assert store.candidates.get(candidate_id) is None
    assert store.screenings.count() == 0
    assert list((data_dir / "uploads").iterdir()) == []


def test_delete_job_from_detail(workspace) -> None:
    app, data_dir = workspace
    job_id, candidate_id = seed_screening(data_dir)
    app.run()

    find_button(app, "▤  Job Management").click().run()
    find_button(app, "View").click().run()
    find_button(app, "Delete").click().run()

    assert list(app.exception) == []
    assert any(
        "Delete this job permanently" in item.value for item in app.error
    )

    find_button(app, "Yes, delete job").click().run()

    assert list(app.exception) == []
    store = HireSenseStore(data_dir, workspace_id=WORKSPACE_ID)
    assert store.jobs.get(job_id) is None
    assert store.screenings.count() == 0
    assert store.candidates.get(candidate_id) is not None


def test_create_and_archive_job_through_ui(workspace) -> None:
    app, data_dir = workspace

    find_button(app, "▤  Job Management").click().run()
    assert list(app.exception) == []
    find_button(app, "New job").click().run()
    assert list(app.exception) == []

    set_input(app, "Job title", "Backend Engineer")
    set_input(app, "Location (optional)", "Pune")
    set_area(app, "Job description", "Build Java and SQL services.")
    set_area(app, "Must-have skills", "Java, SQL")
    set_area(app, "Nice-to-have skills", "Docker")
    app.selectbox[0].set_value("Full-time")
    app.number_input[0].set_value(2)
    find_button(app, "Create job").click().run()

    assert list(app.exception) == []
    store = HireSenseStore(data_dir, workspace_id=WORKSPACE_ID)
    job = store.jobs.list()[0]
    assert job.title == "Backend Engineer"
    assert job.must_have_skills == ["Java", "SQL"]
    assert job.location == "Pune"
    assert job.min_experience_years == 2
    assert any(
        "Created" in message.value for message in app.success
    )

    find_button(app, "Archive").click().run()
    assert list(app.exception) == []
    assert any("Archive this job?" in item.value for item in app.warning)

    find_button(app, "Yes, archive").click().run()
    assert list(app.exception) == []
    archived = HireSenseStore(data_dir, workspace_id=WORKSPACE_ID).jobs.get(job.id)
    assert archived is not None and archived.archived_at is not None
