"""Audit logging service with automatic secret redaction."""

from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.audit import AuditLog
from app.repositories.audit_repository import AuditRepository

_SENSITIVE_KEYS = ("password", "token", "secret", "authorization", "api_key")


def _sanitize_details(details: dict[str, Any] | None) -> dict[str, Any] | None:
    """Redact potentially sensitive keys before storing audit payloads."""
    if details is None:
        return None
    sanitized: dict[str, Any] = {}
    for key, value in details.items():
        lowered = key.lower()
        if any(marker in lowered for marker in _SENSITIVE_KEYS):
            sanitized[key] = "[REDACTED]"
        elif isinstance(value, dict):
            sanitized[key] = _sanitize_details(value)
        else:
            sanitized[key] = value
    return sanitized


class AuditService:
    """Service coordinating audit record creation and scoped querying."""

    def __init__(self, session: AsyncSession) -> None:
        self._repo = AuditRepository(session)

    async def record_event(
        self,
        *,
        user_id: UUID | None,
        action: str,
        resource_type: str,
        resource_id: str | None = None,
        actor_type: str = "user",
        outcome: str = "success",
        details: dict[str, Any] | None = None,
    ) -> AuditLog:
        """Persist a sanitized audit event."""
        return await self._repo.create_log(
            user_id=user_id,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            actor_type=actor_type,
            outcome=outcome,
            details_json=_sanitize_details(details),
        )

    async def list_events(
        self,
        *,
        user_id: UUID | None = None,
        action: str | None = None,
        resource_type: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[AuditLog], int]:
        """List audit events matching the provided filters."""
        return await self._repo.list_logs(
            user_id=user_id,
            action=action,
            resource_type=resource_type,
            limit=limit,
            offset=offset,
        )
