"""Duplicate detection tests with synthetic resumes only."""

from __future__ import annotations

from pathlib import Path

from hiresense.schemas.records import DuplicateDecision
from hiresense.store import HireSenseStore
from pdf_factory import make_text_pdf

PDF_BYTES = make_text_pdf("Jane Doe Java SQL professional experience resume text")


def make_store(tmp_path: Path) -> HireSenseStore:
    return HireSenseStore(tmp_path / "data", workspace_id="a" * 64)


def add_candidate(
    store: HireSenseStore,
    tmp_path: Path,
    *,
    name: str,
    email: str,
    phone: str,
    pdf_name: str,
    content: bytes = PDF_BYTES,
):
    pdf = tmp_path / pdf_name
    pdf.write_bytes(content)
    return store.add_candidate_from_pdf(
        name=name, email=email, phone=phone, pdf_path=pdf
    )


def test_exact_file_duplicate_is_detected_and_stored_once(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    first = add_candidate(
        store,
        tmp_path,
        name="Jane Doe",
        email="jane@example.com",
        phone="9876543210",
        pdf_name="jane-a.pdf",
    )
    second = add_candidate(
        store,
        tmp_path,
        name="Jane D.",
        email="other@example.com",
        phone="9123456780",
        pdf_name="jane-copy.pdf",
    )

    assert first.duplicates.matches == []
    assert [match.candidate_id for match in second.duplicates.matches] == [
        first.candidate.id
    ]
    assert "file" in second.duplicates.matches[0].kinds
    assert second.duplicates.requires_manual_review is False
    uploads = list((store.data_dir / "uploads").iterdir())
    assert len(uploads) == 1
    assert first.file.sha256 == second.file.sha256
    assert first.file.stored_path == second.file.stored_path


def test_probable_duplicate_by_normalized_email(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    first = add_candidate(
        store,
        tmp_path,
        name="Jane Doe",
        email="Jane@Example.com",
        phone="",
        pdf_name="a.pdf",
    )
    second = add_candidate(
        store,
        tmp_path,
        name="J. Doe",
        email="  jane@example.com ",
        phone="",
        pdf_name="b.pdf",
        content=make_text_pdf("Different resume text for the same person here"),
    )

    kinds = {match.candidate_id: match.kinds for match in second.duplicates.matches}
    assert kinds == {first.candidate.id: ["email"]}
    assert second.duplicates.requires_manual_review is False


def test_probable_duplicate_by_normalized_phone(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    first = add_candidate(
        store,
        tmp_path,
        name="Jane",
        email="",
        phone="+91 98765 43210",
        pdf_name="a.pdf",
    )
    second = add_candidate(
        store,
        tmp_path,
        name="Jane",
        email="",
        phone="9876543210",
        pdf_name="b.pdf",
        content=make_text_pdf("Another resume version with the same phone number"),
    )

    kinds = {match.candidate_id: match.kinds for match in second.duplicates.matches}
    assert kinds == {first.candidate.id: ["phone"]}


def test_name_only_is_not_treated_as_a_duplicate(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    add_candidate(
        store,
        tmp_path,
        name="Jane Doe",
        email="jane@example.com",
        phone="9876543210",
        pdf_name="a.pdf",
    )
    second = add_candidate(
        store,
        tmp_path,
        name="Jane Doe",
        email="different@example.com",
        phone="9123456780",
        pdf_name="b.pdf",
        content=make_text_pdf("A different person who happens to share a name"),
    )

    assert second.duplicates.matches == []
    assert second.duplicates.requires_manual_review is False


def test_missing_contacts_require_manual_review(tmp_path: Path) -> None:
    store = make_store(tmp_path)

    intake = add_candidate(
        store,
        tmp_path,
        name="Jane Doe",
        email="",
        phone="",
        pdf_name="a.pdf",
    )

    assert intake.duplicates.matches == []
    assert intake.duplicates.requires_manual_review is True
    assert "No email or phone" in intake.duplicates.manual_review_reasons[0]


def test_shared_email_requires_manual_review(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    add_candidate(
        store,
        tmp_path,
        name="Jane A",
        email="shared@example.com",
        phone="",
        pdf_name="a.pdf",
    )
    add_candidate(
        store,
        tmp_path,
        name="Jane B",
        email="shared@example.com",
        phone="",
        pdf_name="b.pdf",
        content=make_text_pdf("Second person using a shared company email"),
    )
    third = add_candidate(
        store,
        tmp_path,
        name="Jane C",
        email="shared@example.com",
        phone="",
        pdf_name="c.pdf",
        content=make_text_pdf("Third person using the same shared company email"),
    )

    assert len(third.duplicates.matches) == 2
    assert third.duplicates.requires_manual_review is True
    assert any(
        "shared by more than one" in reason
        for reason in third.duplicates.manual_review_reasons
    )


def test_email_and_phone_pointing_to_different_candidates_needs_review(
    tmp_path: Path,
) -> None:
    store = make_store(tmp_path)
    first = add_candidate(
        store,
        tmp_path,
        name="Alpha",
        email="alpha@example.com",
        phone="9111111111",
        pdf_name="a.pdf",
    )
    second = add_candidate(
        store,
        tmp_path,
        name="Beta",
        email="beta@example.com",
        phone="9876543210",
        pdf_name="b.pdf",
        content=make_text_pdf("Beta resume with distinct contact details"),
    )
    third = add_candidate(
        store,
        tmp_path,
        name="Gamma",
        email="alpha@example.com",
        phone="9876543210",
        pdf_name="c.pdf",
        content=make_text_pdf("Gamma resume combining two sets of contacts"),
    )

    matched = {match.candidate_id for match in third.duplicates.matches}
    assert matched == {first.candidate.id, second.candidate.id}
    assert third.duplicates.requires_manual_review is True
    assert any(
        "different existing candidates" in reason
        for reason in third.duplicates.manual_review_reasons
    )


def test_ignored_duplicate_is_not_reported_again(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    first = add_candidate(
        store,
        tmp_path,
        name="Jane",
        email="jane@example.com",
        phone="",
        pdf_name="a.pdf",
    )
    second = add_candidate(
        store,
        tmp_path,
        name="Jane",
        email="jane@example.com",
        phone="",
        pdf_name="b.pdf",
        content=make_text_pdf("Duplicate candidate with the same email address"),
    )

    store.decide_duplicate(
        second.candidate.id, first.candidate.id, DuplicateDecision.IGNORED
    )

    assert store.duplicates.report(second.candidate).matches == []
    assert store.duplicates.report(first.candidate).matches == []


def test_linked_decision_is_stored_and_suppresses_match(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    first = add_candidate(
        store,
        tmp_path,
        name="Jane",
        email="jane@example.com",
        phone="",
        pdf_name="a.pdf",
    )
    second = add_candidate(
        store,
        tmp_path,
        name="Jane",
        email="jane@example.com",
        phone="",
        pdf_name="b.pdf",
        content=make_text_pdf("Another copy of the same candidate resume file"),
    )

    decision = store.decide_duplicate(
        second.candidate.id, first.candidate.id, DuplicateDecision.LINKED
    )

    assert decision.decision is DuplicateDecision.LINKED
    assert store.duplicates.report(second.candidate).matches == []
