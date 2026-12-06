"""Private local and S3-compatible storage for uploaded PDFs.

Files are content-addressed: the SHA-256 of the PDF bytes is the stored file
name. Local files are isolated under the configured workspace directory, and
managed objects use an authenticated workspace-specific key prefix.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

from hiresense.config import ManagedStorageConfig, StorageConfigurationError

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

    def __init__(
        self, data_dir: str | Path, *, workspace_id: str | None = None
    ) -> None:
        if not isinstance(workspace_id, str) or not workspace_id.strip():
            raise StorageConfigurationError(
                "Local resume storage requires an explicit workspace "
                "identity."
            )
        self.workspace_id = workspace_id.strip()
        self.data_dir = Path(data_dir).resolve()
        self.uploads_dir = self.data_dir / "uploads"

    def ensure(self) -> None:
        """Create the uploads directory if it does not exist."""
        self.uploads_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            os.chmod(self.uploads_dir, 0o700)
        except OSError:
            pass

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
                try:
                    os.chmod(temporary, 0o600)
                except OSError:
                    pass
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
                try:
                    os.chmod(temporary, 0o600)
                except OSError:
                    pass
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

    def exists(self, relative_path: str) -> bool:
        path = self.resolve(relative_path)
        return not path.is_symlink() and path.is_file()

    def read_bytes(self, relative_path: str) -> bytes:
        path = self.resolve(relative_path)
        if path.is_symlink() or not path.is_file():
            raise StorageError("The stored PDF is unavailable.")
        return path.read_bytes()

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

    def count(self) -> int:
        """Count stored PDFs without exposing their contents."""
        if not self.uploads_dir.is_dir():
            return 0
        return sum(
            1
            for path in self.uploads_dir.iterdir()
            if path.is_file() and path.suffix.lower() == ".pdf"
        )


class S3ResumeStorage:
    """Private S3-compatible object storage under a verified workspace prefix."""

    def __init__(
        self,
        settings: ManagedStorageConfig,
        workspace_id: str,
        *,
        client=None,
    ) -> None:
        if (
            len(workspace_id) != 64
            or any(char not in "0123456789abcdef" for char in workspace_id)
        ):
            raise StorageConfigurationError("Invalid workspace identifier.")
        self.settings = settings
        self.workspace_id = workspace_id
        self.prefix = f"{workspace_id}/uploads/"
        if client is None:
            try:
                import boto3
                from botocore.config import Config

                client = boto3.client(
                    "s3",
                    endpoint_url=settings.s3_endpoint_url,
                    region_name=settings.s3_region,
                    aws_access_key_id=settings.s3_access_key_id,
                    aws_secret_access_key=settings.s3_secret_access_key,
                    aws_session_token=settings.s3_session_token,
                    config=Config(
                        signature_version="s3v4",
                        s3={"addressing_style": "path"},
                    ),
                    verify=True,
                )
            except Exception:  # noqa: BLE001 - never echo credentials
                raise StorageConfigurationError(
                    "The private object-storage client could not be created."
                ) from None
        self._client = client

    def ensure(self) -> None:
        """Validate private-bucket access without exposing SDK errors."""
        if not self.settings.s3_bucket:
            raise StorageConfigurationError(
                "A private S3-compatible bucket must be configured."
            )
        try:
            self._client.head_bucket(Bucket=self.settings.s3_bucket)
        except Exception:  # noqa: BLE001 - never expose object-store details
            raise StorageConfigurationError(
                "The configured private object-storage bucket is unavailable "
                "or inaccessible."
            ) from None

    def count(self) -> int:
        """Count only objects under this identity's private upload prefix."""
        total = 0
        try:
            paginator = self._client.get_paginator("list_objects_v2")
            for page in paginator.paginate(
                Bucket=self.settings.s3_bucket,
                Prefix=self.prefix,
            ):
                for item in page.get("Contents", []):
                    self._authorize_key(item["Key"])
                    total += 1
            return total
        except Exception:  # noqa: BLE001 - never expose object-store details
            raise StorageError(
                "Private object storage could not count workspace resumes."
            ) from None

    def _authorize_key(self, key: str) -> None:
        basename = key.removeprefix(self.prefix) if isinstance(key, str) else ""
        if (
            not isinstance(key, str)
            or not key.startswith(self.prefix)
            or "/" in basename
            or "\\" in basename
            or not re.fullmatch(r"[0-9a-f]{64}\.pdf", basename)
        ):
            raise StorageError("Resume object is outside this workspace.")

    def store(self, source: str | Path) -> StoredResume:
        """Upload one local input PDF into the caller's private prefix."""
        path = Path(source)
        if not path.is_file():
            raise StorageError(f"PDF not found: {path.name}")
        if path.suffix.lower() != ".pdf":
            raise StorageError("Only PDF files can be stored.")
        return self.store_bytes(path.read_bytes(), filename=path.name)

    def store_bytes(
        self, data: bytes, *, filename: str = "uploaded.pdf"
    ) -> StoredResume:
        """Upload bytes privately, keyed by their content digest."""
        if not data:
            raise StorageError("The uploaded PDF is empty.")
        if not filename.lower().endswith(".pdf"):
            raise StorageError("Only PDF files can be stored.")
        digest = hashlib.sha256(data).hexdigest()
        key = f"{self.prefix}{digest}.pdf"
        try:
            self._client.put_object(
                Bucket=self.settings.s3_bucket,
                Key=key,
                Body=data,
                ContentType="application/pdf",
                Metadata={"sha256": digest, "workspace-id": self.workspace_id},
                ServerSideEncryption="AES256",
            )
        except Exception:  # noqa: BLE001 - SDK errors may contain endpoints
            raise StorageError(
                "The resume could not be stored in private object storage."
            ) from None
        return StoredResume(key, digest, len(data))

    def path_for(self, stored: StoredResume) -> Path:
        """Cloud objects intentionally have no filesystem or public URL path."""
        self._authorize_key(stored.relative_path)
        raise StorageError(
            "Private object storage does not expose filesystem paths."
        )

    def resolve(self, relative_path: str) -> Path:
        """Reject filesystem resolution for private remote objects."""
        self._authorize_key(relative_path)
        raise StorageError(
            "Private object storage does not expose filesystem paths."
        )

    def exists(self, relative_path: str) -> bool:
        self._authorize_key(relative_path)
        try:
            self._client.head_object(
                Bucket=self.settings.s3_bucket,
                Key=relative_path,
            )
            return True
        except Exception as exc:  # noqa: BLE001 - never log SDK response
            response = getattr(exc, "response", {})
            code = response.get("Error", {}).get("Code")
            status = response.get("ResponseMetadata", {}).get("HTTPStatusCode")
            if code in {"404", "NoSuchKey", "NotFound"} or status == 404:
                return False
            raise StorageError(
                "Private object storage could not verify the resume."
            ) from None

    def read_bytes(self, relative_path: str) -> bytes:
        """Read an object only after checking its workspace-specific key."""
        self._authorize_key(relative_path)
        try:
            response = self._client.get_object(
                Bucket=self.settings.s3_bucket,
                Key=relative_path,
            )
            body = response["Body"]
            try:
                return bytes(body.read())
            finally:
                body.close()
        except Exception:  # noqa: BLE001 - never expose object-store details
            raise StorageError(
                "The private resume object could not be read."
            ) from None

    def remove(self, relative_path: str) -> bool:
        """Delete only an object beneath this identity's prefix."""
        self._authorize_key(relative_path)
        try:
            self._client.delete_object(
                Bucket=self.settings.s3_bucket,
                Key=relative_path,
            )
            return True
        except Exception:  # noqa: BLE001 - never expose object-store details
            raise StorageError(
                "The private resume object could not be removed."
            ) from None

    def clear(self) -> int:
        """Delete only objects beneath this identity's private prefix."""
        removed = 0
        try:
            paginator = self._client.get_paginator("list_objects_v2")
            for page in paginator.paginate(
                Bucket=self.settings.s3_bucket,
                Prefix=self.prefix,
            ):
                objects = page.get("Contents", [])
                for start in range(0, len(objects), 1000):
                    batch = objects[start : start + 1000]
                    if not batch:
                        continue
                    for item in batch:
                        self._authorize_key(item["Key"])
                    self._client.delete_objects(
                        Bucket=self.settings.s3_bucket,
                        Delete={
                            "Objects": [
                                {"Key": item["Key"]} for item in batch
                            ],
                            "Quiet": True,
                        },
                    )
                    removed += len(batch)
            return removed
        except Exception:  # noqa: BLE001 - never expose object-store details
            raise StorageError(
                "The workspace's private objects could not be cleared."
            ) from None
