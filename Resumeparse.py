"""Deprecated entry point kept for backwards compatibility.

The implementation now lives in :mod:`hiresense`. Prefer ``uv run hiresense``
or ``uv run python -m hiresense``.
"""

from __future__ import annotations

import sys
from pathlib import Path

try:
    from hiresense.cli import main
except ModuleNotFoundError:  # running the file directly from a fresh checkout
    sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))
    from hiresense.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
