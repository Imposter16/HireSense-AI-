"""Deterministic email and Indian phone extraction.

Regexes are used instead of the LLM because contact formats are predictable
and a wrong phone number is costly. Both helpers return ``""`` when nothing
is found.
"""

from __future__ import annotations

import re

# 10-digit Indian mobile, optionally prefixed with +91 / 91.
# Digit lookarounds prevent matching a slice of a longer number.
PHONE_RE = re.compile(r"(?<!\d)(?:\+?91[\s-]?)?[6-9]\d{4}[\s-]?\d{5}(?!\d)")
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def extract_phone(text: str) -> str:
    """Return the first Indian mobile number as digits (optionally +91)."""
    match = PHONE_RE.search(text)
    if not match:
        return ""
    return re.sub(r"[\s-]", "", match.group())


def extract_email(text: str) -> str:
    """Return the first email address without trailing punctuation."""
    match = EMAIL_RE.search(text)
    if not match:
        return ""
    return match.group().rstrip(".,;:")


# Backwards-compatible aliases for code written against the old script.
regex_phone = extract_phone
regex_email = extract_email
