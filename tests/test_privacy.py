"""Privacy, responsible-use and safe-storage tests. Synthetic data only."""

from __future__ import annotations

from pathlib import Path

from hiresense.schemas.candidate import ResumeInfo, ScreeningResult
from hiresense.schemas.job import JDKeywords
from hiresense.services.scoring_service import keyword_score
from hiresense.services.screening_service import build_result
from hiresense.store import HireSenseStore
from pdf_factory import make_text_pdf

ROOT = Path(__file__).resolve().parents[1]


def make_store(tmp_path: Path) -> HireSenseStore:
    return HireSenseStore(tmp_path / "data", workspace_id="a" * 64)


def make_jd() -> JDKeywords:
    return JDKeywords(
        job_title="Backend Engineer",
        must_have_skills=["Java", "SQL"],
        nice_to_have_skills=["Docker"],
        min_experience_years=1,
    )


def make_result() -> ScreeningResult:
    return ScreeningResult(
        file="resume.pdf",
        name="Jane Doe",
        phone="9876543210",
        email="jane@example.com",
        experience_years=2.0,
        keyword_score=85.0,
        llm_score=70,
        final_score=80.5,
        matched_must_have="Java, SQL",
        matched_nice_to_have="Docker",
        reason="Relevant backend experience.",
    )


def test_original_filename_is_reduced_to_a_safe_basename(
    tmp_path: Path,
) -> None:
    store = make_store(tmp_path)
    job = store.jobs.create(make_jd(), "Build backend services.")
    pdf = tmp_path / "resume.pdf"
    pdf.write_bytes(make_text_pdf("Java SQL Docker professional experience"))

    _, screening = store.record_screening(
        job_id=job.id,
        pdf_path=pdf,
        original_filename="../../private/evil name.pdf",
        result=make_result(),
    )

    record = store.files.get(screening.resume_file_id)
    assert record is not None
    assert record.original_filename == "evil name.pdf"
    assert ".." not in record.stored_path
    stored = (store.data_dir / record.stored_path).resolve()
    assert stored.is_relative_to(store.data_dir.resolve())
    assert stored.is_file()


def test_contact_details_and_name_do_not_change_scores() -> None:
    jd = make_jd()
    text = (
        "Professional backend engineer with Java SQL Docker experience. "
        "Built production services for five years."
    )
    base = ResumeInfo(
        candidate_name="Jane Doe",
        email="jane@example.com",
        phone="+91 98765 43210",
        total_experience_years=5.0,
        fit_score=80,
        fit_reason="Strong job-relevant backend evidence.",
        employment_history=[],
    )
    changed = base.model_copy(
        update={
            "candidate_name": "A Completely Different Person",
            "email": "different@example.org",
            "phone": "+1 555 0100",
        }
    )

    first = build_result(
        Path("jane.pdf"), base, text, jd, keyword_score(jd, text)
    )
    second = build_result(
        Path("jane.pdf"), changed, text, jd, keyword_score(jd, text)
    )

    assert first.keyword_score == second.keyword_score
    assert first.llm_score == second.llm_score
    assert first.final_score == second.final_score
    assert first.experience_years == second.experience_years


def test_gitignore_covers_secrets_and_candidate_data() -> None:
    lines = {
        line.strip()
        for line in (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    }

    for pattern in (
        ".env",
        ".env.*",
        ".streamlit/secrets.toml",
        "data/",
        "uploads/",
        "resumes/",
        "reports/",
        "exports/",
        "*.csv",
        "*.pdf",
        "*.db",
        "*.log",
    ):
        assert pattern in lines, f"{pattern} must be gitignored"


def test_gitignore_still_allows_the_safe_env_template() -> None:
    text = (ROOT / ".gitignore").read_text(encoding="utf-8")

    assert "!.env.example" in text
