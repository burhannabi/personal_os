"""Pydantic schemas for parsed document chunks and lexical/hybrid search results."""

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class ChunkResponse(BaseModel):
    """Serialized document chunk with section and page provenance."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    document_id: UUID
    document_version_id: UUID
    chunk_index: int
    section: str | None
    page_start: int | None
    page_end: int | None
    content: str
    access_scope: str
    metadata_json: dict[str, Any]
    created_at: datetime


class ChunkListResponse(BaseModel):
    """Paginated list of parsed chunks belonging to a document."""

    items: list[ChunkResponse]
    total: int
    limit: int
    offset: int


class SearchHitResponse(BaseModel):
    """Ranked search match referencing exact chunk and source location."""

    chunk_id: UUID
    document_id: UUID
    document_title: str
    source_type: str
    project_id: UUID | None
    section: str | None
    page_start: int | None
    page_end: int | None
    snippet: str
    score: float
    is_confidential: bool
    current_version: int


class SearchResponse(BaseModel):
    """Search response payload for GET /api/v1/search."""

    query: str
    items: list[SearchHitResponse]
    total: int
