"""Private local storage for uploaded PDFs.

Files are content-addressed: the SHA-256 of the PDF bytes is the stored file
name, so uploading the same PDF again never creates a second copy. The data
directory is local and is not exposed by any static web server.
"""

from __future__ import annotations

import hashlib
import shutil
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class StoredResume:
    """Result of storing one PDF."""

    relative_path: str
    sha256: str
    size_bytes: int


class StorageError(Exception):
    """Raised when a file cannot be stored or resolved safely."""


class ResumeStorage:
    """Store PDF bytes under ``<data_dir>/uploads`` without duplicates."""

    def __init__(self, data_dir: str | Path) -> None:
        self.data_dir = Path(data_dir).resolve()
        self.uploads_dir = self.data_dir / "uploads"

    def ensure(self) -> None:
        """Create the uploads directory if it does not exist."""
        self.uploads_dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def sha256_file(path: str | Path) -> str:
        """Return the SHA-256 hex digest of a file."""
        digest = hashlib.sha256()
        with Path(path).open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    def store(self, source: str | Path) -> StoredResume:
        """Copy ``source`` into storage, reusing an existing identical blob."""
        source_path = Path(source)
        if not source_path.is_file():
            raise StorageError(f"PDF not found: {source_path}")
        if source_path.suffix.lower() != ".pdf":
            raise StorageError(f"Only PDF files can be stored: {source_path.name}")

        self.ensure()
        digest = self.sha256_file(source_path)
        destination = self.uploads_dir / f"{digest}.pdf"
        size_bytes = source_path.stat().st_size

        if not destination.exists():
            temporary = self.uploads_dir / f"{digest}.pdf.tmp"
            try:
                shutil.copyfile(source_path, temporary)
                temporary.replace(destination)
            finally:
                temporary.unlink(missing_ok=True)

        return StoredResume(
            relative_path=f"uploads/{destination.name}",
            sha256=digest,
            size_bytes=size_bytes,
        )

    def store_bytes(self, data: bytes, *, filename: str = "uploaded.pdf") -> StoredResume:
        """Store PDF bytes directly, reusing an identical existing blob."""
        if not data:
            raise StorageError("The uploaded PDF is empty")
        if not filename.lower().endswith(".pdf"):
            raise StorageError(f"Only PDF files can be stored: {filename}")

        self.ensure()
        digest = hashlib.sha256(data).hexdigest()
        destination = self.uploads_dir / f"{digest}.pdf"
        if not destination.exists():
            temporary = self.uploads_dir / f"{digest}.pdf.tmp"
            try:
                temporary.write_bytes(data)
                temporary.replace(destination)
            finally:
                temporary.unlink(missing_ok=True)

        return StoredResume(
            relative_path=f"uploads/{destination.name}",
            sha256=digest,
            size_bytes=len(data),
        )

    def path_for(self, stored: StoredResume) -> Path:
        """Return the absolute path of a stored resume."""
        return self.resolve(stored.relative_path)

    def resolve(self, relative_path: str) -> Path:
        """Resolve a stored relative path, rejecting traversal attempts."""
        candidate = (self.data_dir / relative_path).resolve()
        if candidate != self.data_dir and not candidate.is_relative_to(
            self.data_dir
        ):
            raise StorageError("Stored path escapes the local data directory")
        return candidate

    def remove(self, relative_path: str) -> bool:
        """Delete one stored blob if it exists."""
        path = self.resolve(relative_path)
        if path.is_file():
            path.unlink()
            return True
        return False

    def clear(self) -> int:
        """Delete every stored upload. Returns the number of files removed."""
        if not self.uploads_dir.is_dir():
            return 0
        removed = 0
        for path in self.uploads_dir.iterdir():
            if path.is_file():
                path.unlink()
                removed += 1
        return removed
