"""Audit log response schemas."""

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class AuditLogResponse(BaseModel):
    """Serialized audit trail record."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    user_id: UUID | None
    action: str
    resource_type: str
    resource_id: str | None
    actor_type: str
    outcome: str
    details_json: dict[str, Any] | None
    timestamp: datetime


class AuditLogListResponse(BaseModel):
    """Paginated audit trail listing."""

    items: list[AuditLogResponse]
    total: int
    limit: int
    offset: int
