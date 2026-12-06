"""Immutable, fictional data for the managed-mode read-only demo."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class DemoJob:
    title: str
    description: str
    status: str


@dataclass(frozen=True, slots=True)
class DemoCandidate:
    name: str
    email: str
    role: str
    score: int
    status: str


DEMO_JOB = DemoJob(
    title="Sample Platform Engineer",
    description="Fictional role for demonstrating the HireSense interface.",
    status="Open",
)

DEMO_CANDIDATES = (
    DemoCandidate(
        name="Casey Example",
        email="casey@example.invalid",
        role="Platform Engineer",
        score=86,
        status="Shortlisted",
    ),
    DemoCandidate(
        name="Taylor Sample",
        email="taylor@example.invalid",
        role="Backend Engineer",
        score=73,
        status="Needs review",
    ),
    DemoCandidate(
        name="Jordan Fiction",
        email="jordan@example.invalid",
        role="Site Reliability Engineer",
        score=61,
        status="Needs review",
    ),
)
