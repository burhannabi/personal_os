"""Pydantic schemas for conversations, messages, chat turns, and citations."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class CitationRef(BaseModel):
    """Source document reference attached to an assistant message."""

    document_id: str
    title: str
    source_type: str
    version: int = 1
    chunk_id: str | None = None
    section: str | None = None
    page_start: int | None = None
    page_end: int | None = None
    excerpt: str | None = None


class VerificationReport(BaseModel):
    """Deterministic and optional LLM faithfulness check attached to an assistant reply."""

    verified: bool
    confidence: float
    supported_claims: int
    total_claims: int
    cited_documents: list[str] = Field(default_factory=list)
    invalid_citations: list[str] = Field(default_factory=list)
    unsupported_warnings: list[str] = Field(default_factory=list)
    prompt_injection_detected: bool = False
    verification_mode: str = "deterministic"
    retrieval_attempts: int = 1


class ChatRequest(BaseModel):
    """Payload to start a conversational turn."""

    message: str = Field(min_length=1, max_length=8000)
    conversation_id: UUID | None = None
    project_id: UUID | None = None

    @field_validator("message")
    @classmethod
    def strip_message(cls, value: str) -> str:
        """Trim surrounding whitespace and reject blank messages."""
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Message cannot be blank.")
        return cleaned


class MessageResponse(BaseModel):
    """Serialized conversation turn."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    conversation_id: UUID
    role: str
    content: str
    run_id: str | None
    citations_json: list[CitationRef] | None = None
    verification_json: VerificationReport | None = None
    created_at: datetime


class ChatStartResponse(BaseModel):
    """Immediate acknowledgment returned by POST /api/v1/chat."""

    conversation_id: UUID
    run_id: UUID
    user_message: MessageResponse
    status: Literal["running"] = "running"


class ConversationResponse(BaseModel):
    """Conversation thread summary."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    user_id: UUID
    project_id: UUID | None
    title: str
    message_count: int = 0
    created_at: datetime
    updated_at: datetime


class ConversationDetailResponse(ConversationResponse):
    """Conversation thread including full ordered message history."""

    messages: list[MessageResponse]


class ConversationListResponse(BaseModel):
    """Paginated list of conversations."""

    items: list[ConversationResponse]
    total: int
    limit: int
    offset: int


class ConversationUpdateRequest(BaseModel):
    """Patch payload to rename or re-scope a conversation."""

    title: str | None = Field(default=None, min_length=1, max_length=512)
    project_id: UUID | None = None

    @field_validator("title")
    @classmethod
    def strip_title(cls, value: str | None) -> str | None:
        """Trim whitespace when title is supplied."""
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Conversation title cannot be blank.")
        return cleaned
