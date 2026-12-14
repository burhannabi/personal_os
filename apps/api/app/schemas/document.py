"""Pydantic schemas for document ingestion metadata, versioning, and listing."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class DocumentVersionResponse(BaseModel):
    """Immutable document version snapshot."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    version: int
    content_hash: str
    is_current: bool
    created_at: datetime


class DocumentResponse(BaseModel):
    """Canonical document summary returned by library and upload endpoints."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    user_id: UUID
    project_id: UUID | None
    title: str
    source_type: str
    content_hash: str
    file_size_bytes: int
    mime_type: str
    index_status: str
    is_confidential: bool
    current_version: int = 1
    created_at: datetime
    updated_at: datetime


class DocumentDetailResponse(DocumentResponse):
    """Document details including full version history."""

    versions: list[DocumentVersionResponse]


class DocumentListResponse(BaseModel):
    """Paginated document library listing."""

    items: list[DocumentResponse]
    total: int
    limit: int
    offset: int


class DocumentUpdateRequest(BaseModel):
    """Patch payload for updating document title, project assignment, or confidentiality."""

    title: str | None = Field(default=None, min_length=1, max_length=512)
    project_id: UUID | None = None
    is_confidential: bool | None = None

    @field_validator("title")
    @classmethod
    def strip_title(cls, value: str | None) -> str | None:
        """Trim surrounding whitespace when title is provided."""
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Document title cannot be blank.")
        return cleaned
