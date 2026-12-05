"""Tests for PDF text extraction and failure handling."""

from __future__ import annotations

from pathlib import Path

import pytest
from pypdf import PdfWriter

from hiresense.services.pdf_service import (
    EmptyPdfError,
    PdfError,
    PdfLimitError,
    read_pdf,
)
from pdf_factory import make_text_pdf


def test_reads_text_from_valid_pdf(tmp_path: Path) -> None:
    pdf = tmp_path / "resume.pdf"
    pdf.write_bytes(make_text_pdf("Hello HireSense Resume"))

    assert "Hello HireSense" in read_pdf(pdf)


def test_blank_pdf_raises_empty_error(tmp_path: Path) -> None:
    pdf = tmp_path / "blank.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    with pdf.open("wb") as handle:
        writer.write(handle)

    with pytest.raises(EmptyPdfError):
        read_pdf(pdf)


def test_invalid_pdf_raises_pdf_error(tmp_path: Path) -> None:
    pdf = tmp_path / "broken.pdf"
    pdf.write_bytes(b"%PDF-1.4 this is not a real pdf")

    with pytest.raises(PdfError):
        read_pdf(pdf)


def test_missing_file_raises_pdf_error(tmp_path: Path) -> None:
    with pytest.raises(PdfError):
        read_pdf(tmp_path / "missing.pdf")


def test_size_limit_is_enforced(tmp_path: Path) -> None:
    pdf = tmp_path / "resume.pdf"
    pdf.write_bytes(make_text_pdf("Hello HireSense Resume"))

    with pytest.raises(PdfLimitError, match="limit"):
        read_pdf(pdf, max_bytes=10)


def test_page_limit_is_enforced(tmp_path: Path) -> None:
    pdf = tmp_path / "resume.pdf"
    pdf.write_bytes(make_text_pdf("Hello HireSense Resume"))

    with pytest.raises(PdfLimitError, match="pages"):
        read_pdf(pdf, max_pages=0)
