"""Pydantic schemas for long-term structured Memory Center APIs."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

MemoryType = Literal["episodic", "semantic", "procedural", "project"]
MemoryStatus = Literal["pending", "active", "superseded", "archived", "disabled"]
RetentionPolicy = Literal["retain", "session", "30_days", "90_days", "365_days"]


class MemoryEvidenceResponse(BaseModel):
    """Provenance record answering why Personal AI OS remembers a fact."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    memory_id: UUID
    source_id: UUID | None = None
    document_id: UUID | None = None
    chunk_id: UUID | None = None
    message_id: UUID | None = None
    evidence_location: str | None = None
    excerpt: str | None = None
    created_at: datetime


class MemoryResponse(BaseModel):
    """Serialized long-term memory item including provenance evidence."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    user_id: UUID
    project_id: UUID | None = None
    memory_type: str
    subject: str
    predicate: str
    object: str
    content: str
    confidence: float
    status: str
    source_type: str
    valid_from: datetime
    valid_until: datetime | None = None
    superseded_by: UUID | None = None
    consolidated_from_json: list[str] | None = None
    is_confidential: bool
    retention_policy: str
    last_verified_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
    evidence: list[MemoryEvidenceResponse] = Field(default_factory=list)


class MemoryListResponse(BaseModel):
    """Paginated list of memories."""

    items: list[MemoryResponse]
    total: int
    limit: int
    offset: int


class MemoryCreateRequest(BaseModel):
    """Payload to manually store a structured memory item."""

    memory_type: MemoryType = "semantic"
    subject: str = Field(min_length=1, max_length=255)
    predicate: str = Field(min_length=1, max_length=255)
    object: str = Field(min_length=1, max_length=512)
    content: str | None = Field(default=None, max_length=4000)
    project_id: UUID | None = None
    confidence: float = Field(default=0.95, ge=0.0, le=1.0)
    is_confidential: bool = False
    retention_policy: RetentionPolicy = "retain"
    evidence_location: str | None = Field(default="Manual entry", max_length=512)
    excerpt: str | None = Field(default=None, max_length=2000)

    @field_validator("subject", "predicate", "object")
    @classmethod
    def trim_non_empty(cls, value: str) -> str:
        """Trim surrounding whitespace and reject blank values."""
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Field cannot be blank.")
        return cleaned


class MemoryUpdateRequest(BaseModel):
    """Payload to edit, approve, disable, mark confidential, or reassign a memory."""

    memory_type: MemoryType | None = None
    subject: str | None = Field(default=None, min_length=1, max_length=255)
    predicate: str | None = Field(default=None, min_length=1, max_length=255)
    object: str | None = Field(default=None, min_length=1, max_length=512)
    content: str | None = Field(default=None, min_length=1, max_length=4000)
    status: MemoryStatus | None = None
    project_id: UUID | None = None
    is_confidential: bool | None = None
    retention_policy: RetentionPolicy | None = None
    mark_verified: bool = False


class MemoryExtractRequest(BaseModel):
    """Payload to extract structured memories from text or conversation turn."""

    text: str = Field(min_length=1, max_length=16000)
    project_id: UUID | None = None
    source_type: str = Field(default="manual", max_length=64)
    document_id: UUID | None = None
    chunk_id: UUID | None = None
    message_id: UUID | None = None
    evidence_location: str | None = Field(default="Manual extraction", max_length=512)


class MemoryExtractResponse(BaseModel):
    """Summary returned after extraction and conflict/supersession resolution."""

    created_count: int
    updated_count: int
    superseded_count: int
    items: list[MemoryResponse]


class MemoryMergeRequest(BaseModel):
    """Consolidate multiple memories into one canonical memory retaining all evidence."""

    memory_ids: list[UUID] = Field(min_length=2, max_length=50)
    merged_content: str | None = Field(default=None, min_length=1, max_length=4000)
    memory_type: MemoryType | None = None


class MemorySettingsResponse(BaseModel):
    """User-level privacy and automatic memory extraction policy."""

    auto_memory_extraction: bool


class MemorySettingsUpdateRequest(BaseModel):
    """Update automatic memory extraction policy."""

    auto_memory_extraction: bool


class MemoryExportResponse(BaseModel):
    """Full JSON export of user memories and provenance evidence."""

    exported_at: datetime
    total: int
    memories: list[MemoryResponse]
