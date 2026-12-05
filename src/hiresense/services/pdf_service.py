"""PDF text extraction with explicit, user-safe failure modes."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path

from pypdf import PdfReader


class PdfError(Exception):
    """Raised when a PDF cannot be opened, decrypted or parsed."""


class EmptyPdfError(PdfError):
    """Raised when a PDF contains no extractable text (for example a scan)."""


class PdfLimitError(PdfError):
    """Raised when a PDF exceeds the configured size or page limit."""


def _mb(size_bytes: int) -> str:
    return f"{size_bytes / (1024 * 1024):.1f} MB"


def count_pages(path: str | Path) -> int | None:
    """Return the page count for metadata, or ``None`` if unreadable."""
    try:
        return len(PdfReader(str(path)).pages)
    except Exception:  # noqa: BLE001 - metadata must never block intake
        return None


def _extract_text(reader: PdfReader, label: str, max_pages: int | None) -> str:
    """Decrypt, validate and extract text from an open PDF reader."""
    if reader.is_encrypted:
        # Many resumes are "encrypted" with an empty owner password.
        try:
            reader.decrypt("")
        except Exception as exc:  # noqa: BLE001 - normalised below
            raise PdfError(f"Encrypted PDF cannot be read: {label}") from exc
        if reader.is_encrypted:
            raise PdfError(f"Encrypted PDF cannot be read: {label}")

    pages = reader.pages
    if len(pages) == 0:
        raise EmptyPdfError(f"PDF has no pages: {label}")
    if max_pages is not None and len(pages) > max_pages:
        raise PdfLimitError(
            f"PDF has {len(pages)} pages but the limit is {max_pages}: {label}"
        )

    text = "\n".join((page.extract_text() or "") for page in pages).strip()
    if not text:
        raise EmptyPdfError(f"No readable text in PDF (scanned?): {label}")
    return text


def read_pdf(
    path: str | Path,
    *,
    max_bytes: int | None = None,
    max_pages: int | None = None,
) -> str:
    """Extract and return the text of every page of ``path``.

    Args:
        path: PDF to read.
        max_bytes: optional file size limit, checked before parsing.
        max_pages: optional page-count limit, checked before extraction.

    Raises:
        PdfLimitError: the file is larger than ``max_bytes`` or longer than
            ``max_pages``.
        PdfError: the file is missing, encrypted, or not a readable PDF.
        EmptyPdfError: the file is readable but has no extractable text.

    Error messages include only the path, never document contents.
    """
    pdf_path = Path(path)
    if not pdf_path.is_file():
        raise PdfError(f"PDF not found: {pdf_path}")

    if max_bytes is not None:
        size = pdf_path.stat().st_size
        if size > max_bytes:
            raise PdfLimitError(
                f"PDF is {_mb(size)} but the limit is {_mb(max_bytes)}: "
                f"{pdf_path.name}"
            )

    try:
        reader = PdfReader(str(pdf_path))
        return _extract_text(reader, str(pdf_path), max_pages)
    except PdfError:
        raise
    except Exception as exc:  # noqa: BLE001 - pypdf has many error types
        raise PdfError(f"Could not read PDF: {pdf_path}") from exc


def read_pdf_bytes(
    data: bytes,
    *,
    filename: str = "uploaded.pdf",
    max_bytes: int | None = None,
    max_pages: int | None = None,
) -> str:
    """Extract text from PDF bytes without writing a temporary file.

    Used by the Streamlit upload screen so PDFs can be validated before they
    are stored or sent to the provider. Raises the same errors as
    :func:`read_pdf`, and messages contain only ``filename``.
    """
    label = filename or "uploaded.pdf"
    if max_bytes is not None and len(data) > max_bytes:
        raise PdfLimitError(
            f"PDF is {_mb(len(data))} but the limit is {_mb(max_bytes)}: "
            f"{label}"
        )
    if not data:
        raise EmptyPdfError(f"The PDF is empty: {label}")

    try:
        reader = PdfReader(BytesIO(data))
        return _extract_text(reader, label, max_pages)
    except PdfError:
        raise
    except Exception as exc:  # noqa: BLE001 - pypdf has many error types
        raise PdfError(f"Could not read PDF: {label}") from exc
