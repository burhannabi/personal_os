"""Repository for append-only audit log persistence and queries."""

from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.audit import AuditLog


class AuditRepository:
    """Data-access operations for audit trail entries."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create_log(
        self,
        *,
        user_id: UUID | None,
        action: str,
        resource_type: str,
        resource_id: str | None = None,
        actor_type: str = "user",
        outcome: str = "success",
        details_json: dict[str, Any] | None = None,
    ) -> AuditLog:
        """Insert a new audit log record."""
        entry = AuditLog(
            user_id=user_id,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            actor_type=actor_type,
            outcome=outcome,
            details_json=details_json,
        )
        self._session.add(entry)
        await self._session.flush()
        return entry

    async def list_logs(
        self,
        *,
        user_id: UUID | None = None,
        action: str | None = None,
        resource_type: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[AuditLog], int]:
        """Query filtered audit log entries ordered newest-first."""
        filters = []
        if user_id is not None:
            filters.append(AuditLog.user_id == user_id)
        if action is not None:
            filters.append(AuditLog.action == action)
        if resource_type is not None:
            filters.append(AuditLog.resource_type == resource_type)

        count_stmt = select(func.count()).select_from(AuditLog).where(*filters)
        total_result = await self._session.execute(count_stmt)
        total = int(total_result.scalar_one())

        items_stmt = (
            select(AuditLog)
            .where(*filters)
            .order_by(AuditLog.timestamp.desc())
            .limit(limit)
            .offset(offset)
        )
        items_result = await self._session.execute(items_stmt)
        items = list(items_result.scalars().all())
        return items, total
