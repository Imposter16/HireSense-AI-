"""Tests for CSV export, including the empty-result case."""

from __future__ import annotations

import csv
from pathlib import Path

from hiresense.schemas.candidate import ScreeningResult
from hiresense.services.export_service import CSV_FIELDS, export_results_csv


def make_result(**overrides: object) -> ScreeningResult:
    values: dict[str, object] = {
        "file": "resume.pdf",
        "name": "Jane Doe",
        "phone": "9876543210",
        "email": "jane@example.com",
        "experience_years": 2.0,
        "keyword_score": 85.0,
        "llm_score": 70,
        "final_score": 80.5,
        "matched_must_have": "Java, SQL",
        "matched_nice_to_have": "Docker",
        "reason": "Relevant backend experience.",
    }
    values.update(overrides)
    return ScreeningResult(**values)  # type: ignore[arg-type]


def test_empty_results_write_header_only(tmp_path: Path) -> None:
    output = tmp_path / "results.csv"

    export_results_csv([], output)

    rows = list(csv.reader(output.open(encoding="utf-8")))
    assert rows == [list(CSV_FIELDS)]


def test_result_columns_and_values(tmp_path: Path) -> None:
    output = tmp_path / "results.csv"

    export_results_csv([make_result()], output)

    with output.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))

    assert len(rows) == 1
    assert list(rows[0]) == list(CSV_FIELDS)
    assert rows[0]["name"] == "Jane Doe"
    assert rows[0]["final_score"] == "80.5"


def test_export_replaces_previous_file(tmp_path: Path) -> None:
    output = tmp_path / "results.csv"
    output.write_text("stale", encoding="utf-8")

    export_results_csv([], output)

    assert output.read_text(encoding="utf-8").startswith("file,name,")
