"""Test configuration: make the ``src`` layout importable."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


@pytest.fixture(autouse=True)
def isolate_local_test_storage(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("HIRESENSE_LOCAL_DEV", "1")
    monkeypatch.setenv("HIRESENSE_STORAGE_MODE", "sqlite-test")
    monkeypatch.setenv(
        "HIRESENSE_DATA_DIR", str(tmp_path / "hiresense-test-data")
    )
