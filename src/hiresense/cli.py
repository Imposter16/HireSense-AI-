"""Temporary CLI entry point that preserves the original workflow.

Run with ``uv run hiresense`` (or ``uv run python -m hiresense``). The future
Streamlit UI will call the same services directly.
"""

from __future__ import annotations

import argparse

from hiresense.config import (
    JD_FILE,
    RESUME_DIR,
    TOP_N,
    Settings,
    get_settings,
    storage_mode,
)
from hiresense.errors import HireSenseError, LLMConfigError
from hiresense.services.llm_service import (
    build_provider,
    format_stats,
    test_connection,
)
from hiresense.services.screening_service import (
    BatchOutcome,
    extract_jd_keywords,
    retry_failed,
    screen_batch,
)


def build_parser() -> argparse.ArgumentParser:
    """Return the CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="hiresense",
        description="HireSense AI - local-first resume screening with your own Groq key.",
    )
    parser.add_argument(
        "--test-connection",
        action="store_true",
        help="check the API key and model, then exit without screening resumes",
    )
    parser.add_argument(
        "--retry-failed",
        action="store_true",
        help="after the batch, retry only resumes that failed transiently",
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="skip the confirmation prompt (automation only)",
    )
    return parser


def _print_failures(outcome: BatchOutcome) -> None:
    for failure in outcome.failures:
        note = " (can retry)" if failure.retryable else ""
        print(f"  failed: {failure.filename}: {failure.error}{note}")


def main(argv: list[str] | None = None) -> int:
    """Screen every PDF in ``resumes/`` against ``jd.txt`` in local mode."""
    args = build_parser().parse_args(argv)

    try:
        if storage_mode() == "managed":
            print(
                "The unauthenticated local CLI is disabled in managed mode. "
                "Use the Google-authenticated Streamlit workspace."
            )
            return 1

        settings: Settings = get_settings()

        if args.test_connection:
            result = test_connection(settings=settings)
            print(result.message)
            return 0 if result.ok else 1

        if JD_FILE.exists():
            jd_text = JD_FILE.read_text(encoding="utf-8")
        else:
            jd_text = input(
                "Paste the job description (single paste, then Enter):\n"
            )

        pdfs = sorted(RESUME_DIR.glob("*.pdf"))
        if not pdfs:
            print(f"No PDFs found in '{RESUME_DIR}/'")
            return 2

        print(
            "Resume text from these PDFs will be sent to Groq for analysis. "
            "The PDF files themselves are not uploaded."
        )
        if not args.yes:
            answer = input(
                "Type 'yes' to send resume text to Groq and continue: "
            ).strip().lower()
            if answer != "yes":
                print("Cancelled. Nothing was sent to Groq.")
                return 2

        provider = build_provider(settings=settings)
        jd = extract_jd_keywords(jd_text, provider=provider, settings=settings)
        print("\n=== Keywords picked from JD ===")
        print(jd.model_dump_json(indent=2))

        outcome = screen_batch(
            jd,
            pdfs,
            provider=provider,
            settings=settings,
            on_start=lambda path: print(f"Processing {path.name} ..."),
        )
        if outcome.skipped:
            print(
                f"Batch limit is {settings.max_batch_size}; skipped "
                f"{outcome.skipped} resume(s)."
            )

        if args.retry_failed and any(f.retryable for f in outcome.failures):
            print("\nRetrying failed resumes only ...")
            outcome = retry_failed(
                outcome,
                jd,
                provider=provider,
                settings=settings,
                on_start=lambda path: print(f"Retrying {path.name} ..."),
            )

        outcome.results.sort(key=lambda result: result.final_score, reverse=True)

        if outcome.failures:
            print("\n=== RESUMES THAT COULD NOT BE SCREENED ===")
            _print_failures(outcome)

        if not outcome.results:
            print("\nNo candidate could be processed.")
            print(format_stats(provider.stats))
            return 1

        print(f"\n=== TOP {TOP_N} CANDIDATES ===")
        for rank, result in enumerate(outcome.results[:TOP_N], start=1):
            print(f"\n#{rank}  {result.name}  |  Score: {result.final_score}")
            print(
                f"    Experience: {result.experience_years} yrs  |  "
                f"Must-have matched: {result.matched_must_have or '-'}"
            )
            print(f"    Why: {result.reason}")
        print(
            "The unauthenticated CLI does not export candidate data. Use the "
            "Google-authenticated workspace for tenant-scoped CSV exports."
        )
        print(format_stats(provider.stats))
        return 0 if not outcome.failures else 3

    except LLMConfigError as exc:
        print(f"\nConfiguration problem: {exc}")
        return 1
    except HireSenseError as exc:
        print(f"\nError: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
