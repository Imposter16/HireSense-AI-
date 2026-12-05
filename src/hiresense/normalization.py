"""Normalisation helpers shared by storage and duplicate detection."""

from __future__ import annotations

import re


def normalize_email(value: str | None) -> str:
    """Return a lowercase, trimmed email address."""
    return (value or "").strip().lower()


def normalize_phone(value: str | None) -> str:
    """Return digits only, reducing Indian numbers to their last 10 digits.

    ``+91 98765 43210``, ``919876543210`` and ``09876543210`` all normalise to
    ``9876543210`` so formatting differences do not hide a probable duplicate.
    Non-Indian numbers keep their digits.
    """
    digits = re.sub(r"\D", "", value or "")
    if len(digits) == 12 and digits.startswith("91"):
        return digits[-10:]
    if len(digits) == 11 and digits.startswith("0"):
        return digits[-10:]
    return digits
