"""Tests for deterministic email and phone extraction."""

from __future__ import annotations

import pytest

from hiresense.services.contact_service import extract_email, extract_phone


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Call +91 98765 43210 now", "+919876543210"),
        ("Mobile: 9876543210", "9876543210"),
        ("Alternate 91-98765-43210", "919876543210"),
        ("No number here", ""),
    ],
)
def test_extract_phone(text: str, expected: str) -> None:
    assert extract_phone(text) == expected


def test_phone_does_not_match_inside_longer_number() -> None:
    assert extract_phone("Reference id 919876543210999") == ""


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Reach me at jane.doe@example.com", "jane.doe@example.com"),
        ("Mail a.b+x@example.co.in.", "a.b+x@example.co.in"),
        ("No email here", ""),
    ],
)
def test_extract_email(text: str, expected: str) -> None:
    assert extract_email(text) == expected
