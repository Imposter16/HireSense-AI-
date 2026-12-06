"""Duplicate detection for resumes.

Detection rules:

* **Exact file duplicate:** same SHA-256 of the PDF bytes.
* **Probable same candidate:** normalized email and/or phone match.
* Names are never used to merge or match candidates.
* Missing or shared contact details are flagged for manual review.
* An HR "linked" or "ignored" decision suppresses the match on later reports.
"""

from __future__ import annotations

import hashlib
import re

from hiresense.repositories import (
    CandidateRepository,
    DuplicateDecisionRepository,
    ResumeFileRepository,
)
from hiresense.schemas.records import (
    CandidateRecord,
    DuplicateMatch,
    DuplicateReport,
)

_KIND_LABELS = {
    "file": "Same PDF file",
    "email": "Same email address",
    "phone": "Same phone number",
}


def fingerprint_text(text: str) -> str:
    """Return a SHA-256 hex digest of whitespace-normalised resume text."""
    normalised = re.sub(r"\s+", " ", text).strip().lower()
    return hashlib.sha256(normalised.encode("utf-8")).hexdigest()


def group_duplicates(texts: dict[str, str]) -> dict[str, list[str]]:
    """Group identifiers whose texts share a fingerprint.

    Returns only groups with more than one member, keyed by fingerprint.
    """
    groups: dict[str, list[str]] = {}
    for identifier, text in texts.items():
        groups.setdefault(fingerprint_text(text), []).append(identifier)
    return {digest: ids for digest, ids in groups.items() if len(ids) > 1}


class DuplicateService:
    """Build duplicate reports from stored candidates and file hashes."""

    def __init__(
        self,
        files: ResumeFileRepository,
        candidates: CandidateRepository,
        decisions: DuplicateDecisionRepository,
    ) -> None:
        self._files = files
        self._candidates = candidates
        self._decisions = decisions

    def report(
        self, candidate: CandidateRecord, *, sha256: str | None = None
    ) -> DuplicateReport:
        """Return duplicate matches and manual-review flags for a candidate."""
        owned_candidate = self._candidates.get(candidate.id)
        if owned_candidate is None:
            raise PermissionError("The candidate is not in this workspace.")
        candidate = owned_candidate

        kinds: dict[int, set[str]] = {}

        email_matches = (
            self._candidates.find_by_email(candidate.email)
            if candidate.email
            else []
        )
        phone_matches = (
            self._candidates.find_by_phone(candidate.phone)
            if candidate.phone
            else []
        )
        for other in email_matches:
            if other.id != candidate.id:
                kinds.setdefault(other.id, set()).add("email")
        for other in phone_matches:
            if other.id != candidate.id:
                kinds.setdefault(other.id, set()).add("phone")

        if sha256:
            for file_record in self._files.find_by_sha(sha256):
                if file_record.candidate_id != candidate.id:
                    kinds.setdefault(file_record.candidate_id, set()).add("file")

        manual_reasons: list[str] = []
        if not candidate.email and not candidate.phone:
            manual_reasons.append(
                "No email or phone was found, so this candidate cannot be "
                "matched automatically. Review manually."
            )

        email_ids = {
            other.id for other in email_matches if other.id != candidate.id
        }
        phone_ids = {
            other.id for other in phone_matches if other.id != candidate.id
        }
        if len(email_ids) > 1:
            manual_reasons.append(
                "This email address is shared by more than one existing "
                "candidate. Review manually."
            )
        if len(phone_ids) > 1:
            manual_reasons.append(
                "This phone number is shared by more than one existing "
                "candidate. Review manually."
            )
        if email_ids and phone_ids and email_ids != phone_ids:
            manual_reasons.append(
                "The email and phone point to different existing candidates. "
                "Review manually."
            )

        decided = self._decisions.decided_candidate_ids(candidate.id)
        matches = [
            DuplicateMatch(
                candidate_id=other_id,
                kinds=sorted(other_kinds),
                reason=", ".join(
                    _KIND_LABELS[kind] for kind in sorted(other_kinds)
                ),
            )
            for other_id, other_kinds in sorted(kinds.items())
            if other_id not in decided
        ]

        return DuplicateReport(
            candidate_id=candidate.id,
            matches=matches,
            requires_manual_review=bool(manual_reasons),
            manual_review_reasons=manual_reasons,
        )
