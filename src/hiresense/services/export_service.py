"""CSV export for ranked screening results."""

from __future__ import annotations

import csv
import io
from pathlib import Path
from typing import Iterable, Sequence

from hiresense.schemas.candidate import ScreeningResult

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


def rankings_csv_text(rows: Iterable) -> str:
    """Return ranking rows as UTF-8-ready CSV text, including the header.

    ``csv.writer`` handles commas, double quotes and newlines inside any
    field, so text values cannot corrupt the file.
    """
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=RANKING_CSV_FIELDS)
    writer.writeheader()
    for row in rows:
        writer.writerow(_ranking_row(row))
    return buffer.getvalue()


def export_rankings_csv(rows: Iterable, path: str | Path) -> Path:
    """Write a ranking CSV as UTF-8 and return the path.

    The file is written atomically, and the header is written even when there
    are no rows.
    """
    output_path = Path(path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = output_path.with_name(output_path.name + ".tmp")

    with temp_path.open("w", newline="", encoding="utf-8") as handle:
        handle.write(rankings_csv_text(rows))

    temp_path.replace(output_path)
    return output_path


def export_results_csv(
    results: Sequence[ScreeningResult], path: str | Path
) -> Path:
    """Write results to ``path`` and return it.

    The header is written even when ``results`` is empty, and the file is
    replaced atomically so a crash cannot destroy the previous export.
    """
    output_path = Path(path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = output_path.with_name(output_path.name + ".tmp")

    with temp_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS)
        writer.writeheader()
        for result in results:
            # Explicit columns keep the CSV stable when the result model gains
            # fields that are not meant to be exported (employment history).
            writer.writerow(
                {field: getattr(result, field) for field in CSV_FIELDS}
            )

    temp_path.replace(output_path)
    return output_path
