"""Local filesystem storage with streaming SHA-256 hashing and path traversal guards."""

import hashlib
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID, uuid4

from fastapi import UploadFile

from app.core.exceptions import NotFoundError, PayloadTooLargeError, ValidationError

SOURCE_TYPE_BY_EXTENSION: dict[str, str] = {
    ".pdf": "pdf",
    ".docx": "docx",
    ".txt": "txt",
    ".md": "markdown",
    ".csv": "csv",
    ".json": "json",
    ".html": "html",
    ".htm": "html",
    ".pptx": "pptx",
}

DEFAULT_MIME_BY_EXTENSION: dict[str, str] = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".csv": "text/csv",
    ".json": "application/json",
    ".html": "text/html",
    ".htm": "text/html",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
}

_CHUNK_BYTES = 65_536


@dataclass(frozen=True, slots=True)
class StoredFileResult:
    """Metadata produced after streaming an uploaded file to disk."""

    storage_uri: str
    content_hash: str
    file_size_bytes: int
    source_type: str
    mime_type: str
    original_filename: str


class LocalStorageService:
    """Manages local document blobs safely inside a single allowlisted root directory."""

    def __init__(self, base_dir: str | Path, max_upload_bytes: int) -> None:
        self._base_dir = Path(base_dir).resolve()
        self._max_upload_bytes = max_upload_bytes

    def validate_extension(self, filename: str | None) -> tuple[str, str]:
        """Extract clean basename and validate extension against allowlist."""
        if not filename:
            raise ValidationError("Uploaded file must include a filename.")
        clean_name = Path(filename).name.strip()
        if not clean_name:
            raise ValidationError("Uploaded file must include a valid filename.")
        ext = Path(clean_name).suffix.lower()
        if ext not in SOURCE_TYPE_BY_EXTENSION:
            supported = ", ".join(sorted(SOURCE_TYPE_BY_EXTENSION))
            raise ValidationError(
                f"Unsupported file type '{ext or 'none'}'. Supported types: {supported}."
            )
        return clean_name, ext

    async def store_upload(
        self,
        *,
        upload_file: UploadFile,
        user_id: UUID,
        document_id: UUID,
        version: int,
    ) -> StoredFileResult:
        """Stream upload to disk while computing SHA-256 hash and enforcing byte limits."""
        clean_name, ext = self.validate_extension(upload_file.filename)
        relative_path = Path(str(user_id)) / str(document_id) / f"v{version}_{uuid4().hex}{ext}"
        target_path = (self._base_dir / relative_path).resolve()
        if not target_path.is_relative_to(self._base_dir):
            raise ValidationError("Invalid storage target path.")

        target_path.parent.mkdir(parents=True, exist_ok=True)
        hasher = hashlib.sha256()
        total_bytes = 0

        try:
            with target_path.open("wb") as handle:
                while chunk := await upload_file.read(_CHUNK_BYTES):
                    total_bytes += len(chunk)
                    if total_bytes > self._max_upload_bytes:
                        raise PayloadTooLargeError(
                            f"File exceeds maximum allowed size of {self._max_upload_bytes} bytes."
                        )
                    hasher.update(chunk)
                    handle.write(chunk)

            if total_bytes == 0:
                raise ValidationError("Uploaded file cannot be empty.")
        except Exception:
            target_path.unlink(missing_ok=True)
            raise

        mime_type = upload_file.content_type or DEFAULT_MIME_BY_EXTENSION[ext]
        return StoredFileResult(
            storage_uri=relative_path.as_posix(),
            content_hash=hasher.hexdigest(),
            file_size_bytes=total_bytes,
            source_type=SOURCE_TYPE_BY_EXTENSION[ext],
            mime_type=mime_type,
            original_filename=clean_name,
        )

    def resolve_safe_path(self, storage_uri: str) -> Path:
        """Resolve a stored relative URI and verify containment within base_dir."""
        candidate = (self._base_dir / storage_uri).resolve()
        if not candidate.is_relative_to(self._base_dir):
            raise NotFoundError("Document file path is invalid.")
        if not candidate.is_file():
            raise NotFoundError("Stored document content could not be located on disk.")
        return candidate

    def delete_file(self, storage_uri: str) -> None:
        """Idempotently delete a stored document blob if present inside base_dir."""
        candidate = (self._base_dir / storage_uri).resolve()
        if candidate.is_relative_to(self._base_dir):
            candidate.unlink(missing_ok=True)
