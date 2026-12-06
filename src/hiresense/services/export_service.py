"""CSV export for ranked screening results."""

from __future__ import annotations

import csv
import io
from pathlib import Path
from typing import Iterable, Sequence

CSV_FIELDS: tuple[str, ...] = (
    "file",
    "name",
    "phone",
    "email",
    "experience_years",
    "keyword_score",
    "llm_score",
    "final_score",
    "matched_must_have",
    "matched_nice_to_have",
    "reason",
)


RANKING_CSV_FIELDS: tuple[str, ...] = (
    "candidate_name",
    "email",
    "phone",
    "experience_years",
    "keyword_score",
    "llm_score",
    "final_score",
    "matched_skills",
    "missing_skills",
    "review_status",
    "explanation",
)


def _ranking_row(row) -> dict[str, object]:
    """Map one ranking record to the exported columns.

    Only reviewable candidate and score fields are exported. Resume text,
    file paths, API keys and duplicate internals are deliberately excluded.
    """
    return {
        "candidate_name": row.candidate.name,
        "email": row.candidate.email,
        "phone": row.candidate.phone,
        "experience_years": row.screening.experience_years,
        "keyword_score": row.screening.keyword_score,
        "llm_score": row.screening.llm_score,
        "final_score": row.screening.final_score,
        "matched_skills": ", ".join(row.matched_must_have),
        "missing_skills": ", ".join(row.missing_must_have),
        "review_status": row.candidate.review_status.value,
        "explanation": row.screening.reason,
    }


def _authorized_rankings(rows: Iterable, store) -> list:
    """Re-resolve exported rows through the caller's workspace repositories."""
    from hiresense.services.ranking_service import RankingService

    canonical_by_job: dict[int, dict[tuple[int, int, int, int], object]] = {}
    authorized = []
    for row in rows:
        try:
            job_id = row.job.id
            key = (
                job_id,
                row.candidate.id,
                row.screening.id,
                row.resume_file.id,
            )
        except AttributeError as exc:
            raise PermissionError(
                "Only workspace-owned ranking records can be exported."
            ) from exc

        if job_id not in canonical_by_job:
            canonical_by_job[job_id] = {
                (
                    canonical.job.id,
                    canonical.candidate.id,
                    canonical.screening.id,
                    canonical.resume_file.id,
                ): canonical
                for canonical in RankingService.from_store(store).rankings(
                    job_id
                )
            }
        canonical_row = canonical_by_job[job_id].get(key)
        if canonical_row is None:
            raise PermissionError(
                "A ranking row is not part of this workspace."
            )
        authorized.append(canonical_row)
    return authorized


def rankings_csv_text(rows: Iterable, *, store) -> str:
    """Return ranking rows as UTF-8-ready CSV text, including the header.

    ``csv.writer`` handles commas, double quotes and newlines inside any
    field, so text values cannot corrupt the file. Rows are reloaded from the
    supplied workspace before serialization; callers cannot export rows
    copied from another workspace.
    """
    rows = _authorized_rankings(rows, store)
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=RANKING_CSV_FIELDS)
    writer.writeheader()
    for row in rows:
        writer.writerow(_ranking_row(row))
    return buffer.getvalue()


def export_rankings_csv(
    rows: Iterable, path: str | Path, *, store
) -> Path:
    """Write a ranking CSV as UTF-8 and return the path.

    The file is written atomically, and the header is written even when there
    are no rows. Authorization completes before the output file is created.
    """
    text = rankings_csv_text(rows, store=store)
    output_path = Path(path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = output_path.with_name(output_path.name + ".tmp")

    with temp_path.open("w", newline="", encoding="utf-8") as handle:
        handle.write(text)

    temp_path.replace(output_path)
    return output_path


def export_results_csv(
    screening_ids: Sequence[int], path: str | Path, *, store
) -> Path:
    """Export persisted screening IDs after reloading them from ``store``.

    Every screening, job, candidate and resume-file record is resolved through
    the supplied workspace's repositories before the CSV file is created.
    Raw transient ``ScreeningResult`` objects are intentionally not accepted.
    """
    rows = []
    for screening_id in screening_ids:
        if type(screening_id) is not int:
            raise PermissionError(
                "Only persisted workspace screening IDs can be exported."
            )
        screening = store.screenings.get(screening_id)
        if screening is None:
            raise PermissionError(
                "A screening result is not in this workspace."
            )
        job = store.jobs.get(screening.job_id)
        candidate = store.candidates.get(screening.candidate_id)
        resume_file = store.files.get(screening.resume_file_id)
        if (
            job is None
            or candidate is None
            or resume_file is None
            or resume_file.candidate_id != candidate.id
        ):
            raise PermissionError(
                "A screening result is not fully owned by this workspace."
            )
        rows.append(
            {
                "file": resume_file.original_filename,
                "name": candidate.name,
                "phone": candidate.phone,
                "email": candidate.email,
                "experience_years": screening.experience_years,
                "keyword_score": screening.keyword_score,
                "llm_score": screening.llm_score,
                "final_score": screening.final_score,
                "matched_must_have": ", ".join(
                    screening.matched_must_have
                ),
                "matched_nice_to_have": ", ".join(
                    screening.matched_nice_to_have
                ),
                "reason": screening.reason,
            }
        )

    output_path = Path(path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = output_path.with_name(output_path.name + ".tmp")

    with temp_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)

    temp_path.replace(output_path)
    return output_path
