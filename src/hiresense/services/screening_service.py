"""Job-description extraction, resume analysis and batch orchestration.

This module owns the end-to-end flow. The CLI and the future Streamlit UI call
:func:`screen_resume` or :func:`screen_batch` and receive Pydantic models, so
neither has to reimplement scoring, prompt handling or retries.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Sequence

from hiresense.config import MIN_RESUME_CHARS, Settings, get_settings
from hiresense.errors import LLMError
from hiresense.schemas.candidate import (
    EmploymentEntry,
    ResumeInfo,
    ScreeningResult,
)
from hiresense.schemas.job import JDKeywords
from hiresense.services.contact_service import extract_email, extract_phone
from hiresense.services.llm_service import (
    LLMProvider,
    ask_llm,
    build_provider,
)
from hiresense.services.pdf_service import (
    EmptyPdfError,
    PdfError,
    read_pdf,
    read_pdf_bytes,
)
from hiresense.services.scoring_service import (
    KeywordScore,
    compute_final_score,
    keyword_score,
)

JD_SYSTEM_PROMPT = (
    "You are an HR assistant. Extract hiring requirements from a job "
    "description. Keep each skill short (e.g. 'Laravel', 'REST API', "
    "'PostgreSQL'). No duplicates."
)

RESUME_SYSTEM_PROMPT = (
    "You are an HR screening assistant. Extract candidate details from the "
    "resume and rate how well the resume fits the job requirements (0-100). "
    "Be strict and honest.\n"
    "Rules:\n"
    "- Judge only job-relevant skills, professional experience and evidence "
    "found in the resume.\n"
    "- Never use name, email, phone, address, gender, age, date of birth, "
    "graduation year, religion, caste, race, ethnicity, disability, marital "
    "status, political views or any other protected or sensitive attribute "
    "as a fit signal.\n"
    "- Do not infer experience from age or graduation year.\n"
    "- Count only professional employment in total_experience_years. Do not "
    "count internships, academic projects, coursework or education."
    "\n"
    "- employment_history: list only professional roles the resume "
    "explicitly states and quote the supporting text as evidence. Do not "
    "list internships, academic projects or education. Never infer a role, "
    "employer or date. Return an empty list when no professional roles are "
    "stated.\n"
    "- fit_reason must explain job-relevant evidence only. It must not "
    "mention protected attributes or contact details."
)


@dataclass(frozen=True, slots=True)
class ScreeningFailure:
    """A resume that could not be screened, with a safe reason."""

    path: Path
    error: str
    retryable: bool

    @property
    def filename(self) -> str:
        return self.path.name


@dataclass(slots=True)
class BatchOutcome:
    """Results and failures from one batch.

    ``skipped`` is the number of resumes not attempted because the configured
    batch limit was reached.
    """

    results: list[ScreeningResult] = field(default_factory=list)
    failures: list[ScreeningFailure] = field(default_factory=list)
    skipped: int = 0


def extract_jd_keywords(
    jd_text: str,
    *,
    provider: LLMProvider | None = None,
    api_key: str | None = None,
    settings: Settings | None = None,
) -> JDKeywords:
    """Turn free-text job description into structured requirements."""
    if not jd_text.strip():
        raise ValueError("Job description is empty")
    return ask_llm(
        JDKeywords,
        "jd_keywords",
        JD_SYSTEM_PROMPT,
        jd_text,
        provider=provider,
        api_key=api_key,
        settings=settings,
    )


def analyse_resume(
    jd: JDKeywords,
    resume_text: str,
    *,
    provider: LLMProvider | None = None,
    api_key: str | None = None,
    settings: Settings | None = None,
) -> ResumeInfo:
    """Extract candidate facts and an LLM fit score from resume text."""
    active = settings or get_settings()
    user = (
        f"JOB REQUIREMENTS:\n{jd.model_dump_json(indent=2)}\n\n"
        f"RESUME:\n{resume_text[: active.max_resume_chars]}"
    )
    return ask_llm(
        ResumeInfo,
        "resume_info",
        RESUME_SYSTEM_PROMPT,
        user,
        provider=provider,
        api_key=api_key,
        settings=active,
    )


def _normalize_evidence(value: str) -> str:
    """Collapse whitespace and case for evidence comparison."""
    return " ".join(value.split()).casefold()


def verified_employment_history(
    info: ResumeInfo, resume_text: str
) -> list[EmploymentEntry]:
    """Keep only roles whose quoted evidence really appears in the resume.

    This guards against a model inventing a role or a paraphrase that the
    resume does not contain. Entries without a verbatim quote are dropped, so
    the profile can never show unsupported employment history.
    """
    haystack = _normalize_evidence(resume_text)
    return [
        entry
        for entry in info.employment_history
        if entry.evidence.strip()
        and (entry.title.strip() or entry.company.strip())
        and _normalize_evidence(entry.evidence) in haystack
    ]


def build_result(
    pdf_path: str | Path,
    info: ResumeInfo,
    resume_text: str,
    jd: JDKeywords,
    keyword: KeywordScore,
) -> ScreeningResult:
    """Combine extracted facts and deterministic scores into one output row.

    Regex contacts win over LLM guesses. The candidate name falls back to the
    file stem, matching the original script.
    """
    path = Path(pdf_path)
    final = compute_final_score(
        keyword.score,
        info.fit_score,
        info.total_experience_years,
        jd.min_experience_years,
    )
    history = verified_employment_history(info, resume_text)
    return ScreeningResult(
        file=path.name,
        name=info.candidate_name or path.stem,
        phone=extract_phone(resume_text) or info.phone,
        email=extract_email(resume_text) or info.email,
        experience_years=info.total_experience_years,
        keyword_score=round(keyword.score, 1),
        llm_score=info.fit_score,
        final_score=round(final, 1),
        matched_must_have=", ".join(keyword.must_hit),
        matched_nice_to_have=", ".join(keyword.nice_hit),
        reason=info.fit_reason,
        employment_history=history,
    )


def screen_resume(
    jd: JDKeywords,
    pdf_path: str | Path,
    *,
    provider: LLMProvider | None = None,
    api_key: str | None = None,
    settings: Settings | None = None,
) -> ScreeningResult:
    """Screen one PDF: extract text, ask the LLM, score, and build a row.

    Raises:
        EmptyPdfError: unreadable text or fewer than ``MIN_RESUME_CHARS``.
        PdfError: the PDF cannot be parsed or exceeds a configured limit.
        LLMError: the provider call failed after retries.
    """
    active = settings or get_settings()
    text = read_pdf(
        pdf_path,
        max_bytes=active.max_pdf_bytes,
        max_pages=active.max_pdf_pages,
    )
    if len(text) < MIN_RESUME_CHARS:
        raise EmptyPdfError(
            f"Not enough readable text (scanned PDF?): {Path(pdf_path).name}"
        )
    info = analyse_resume(
        jd,
        text,
        provider=provider,
        api_key=api_key,
        settings=active,
    )
    keyword = keyword_score(jd, text)
    return build_result(pdf_path, info, text, jd, keyword)


def screen_resume_bytes(
    jd: JDKeywords,
    pdf_bytes: bytes,
    filename: str,
    *,
    provider: LLMProvider | None = None,
    api_key: str | None = None,
    settings: Settings | None = None,
) -> ScreeningResult:
    """Screen uploaded bytes in memory without a local or public PDF path."""
    active = settings or get_settings()
    text = read_pdf_bytes(
        pdf_bytes,
        filename=filename,
        max_bytes=active.max_pdf_bytes,
        max_pages=active.max_pdf_pages,
    )
    if len(text) < MIN_RESUME_CHARS:
        raise EmptyPdfError(
            f"Not enough readable text (scanned PDF?): {Path(filename).name}"
        )
    info = analyse_resume(
        jd,
        text,
        provider=provider,
        api_key=api_key,
        settings=active,
    )
    keyword = keyword_score(jd, text)
    return build_result(Path(filename), info, text, jd, keyword)


def _failure(path: Path, exc: BaseException) -> ScreeningFailure:
    if isinstance(exc, LLMError):
        retryable = exc.retryable
    elif isinstance(exc, PdfError):
        retryable = False
    else:
        retryable = False
    message = str(exc)

    if isinstance(exc, PdfError):
        retryable = False
    if not message:
        message = f"Unexpected error ({type(exc).__name__})"
    return ScreeningFailure(path=path, error=message, retryable=retryable)


def screen_batch(
    jd: JDKeywords,
    pdf_paths: Sequence[str | Path],
    *,
    provider: LLMProvider | None = None,
    api_key: str | None = None,
    settings: Settings | None = None,
    sleep: Callable[[float], None] = time.sleep,
    on_start: Callable[[Path], None] | None = None,
) -> BatchOutcome:
    """Screen resumes one at a time, up to the configured batch limit.

    Only retryable failures are marked for a later retry; successes are never
    repeated. A configurable delay is applied between resumes (never after the
    last one).
    """
    active = settings or get_settings()
    paths = [Path(path) for path in pdf_paths]
    selected = paths[: active.max_batch_size]
    outcome = BatchOutcome(skipped=len(paths) - len(selected))
    llm = provider or build_provider(api_key, settings=active)

    for index, path in enumerate(selected):
        if on_start is not None:
            on_start(path)
        try:
            outcome.results.append(
                screen_resume(
                    jd,
                    path,
                    provider=llm,
                    settings=active,
                )
            )
        except (PdfError, LLMError) as exc:
            outcome.failures.append(_failure(path, exc))
        except Exception as exc:  # noqa: BLE001 - one bad file must not stop all
            outcome.failures.append(_failure(path, exc))

        if index < len(selected) - 1 and active.request_delay_seconds > 0:
            sleep(active.request_delay_seconds)

    return outcome


def retry_failed(
    outcome: BatchOutcome,
    jd: JDKeywords,
    *,
    provider: LLMProvider | None = None,
    api_key: str | None = None,
    settings: Settings | None = None,
    sleep: Callable[[float], None] = time.sleep,
    on_start: Callable[[Path], None] | None = None,
) -> BatchOutcome:
    """Retry only the retryable failures and merge them into the outcome."""
    active = settings or get_settings()
    retryable = [failure for failure in outcome.failures if failure.retryable]
    remaining = [failure for failure in outcome.failures if not failure.retryable]
    if not retryable:
        return outcome

    llm = provider or build_provider(api_key, settings=active)
    merged = BatchOutcome(
        results=list(outcome.results),
        failures=list(remaining),
        skipped=outcome.skipped,
    )

    for index, failure in enumerate(retryable):
        if on_start is not None:
            on_start(failure.path)
        try:
            merged.results.append(
                screen_resume(
                    jd,
                    failure.path,
                    provider=llm,
                    settings=active,
                )
            )
        except (PdfError, LLMError) as exc:
            merged.failures.append(_failure(failure.path, exc))
        except Exception as exc:  # noqa: BLE001 - keep the rest of the batch
            merged.failures.append(_failure(failure.path, exc))

        if index < len(retryable) - 1 and active.request_delay_seconds > 0:
            sleep(active.request_delay_seconds)

    return merged
