"""Repository for persisting and claiming transactional outbox events."""

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.outbox import OutboxEvent


class OutboxRepository:
    """Writes and claims outbox events inside PostgreSQL transactions."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def enqueue(
        self,
        *,
        aggregate_type: str,
        aggregate_id: str,
        event_type: str,
        payload: dict[str, Any],
    ) -> OutboxEvent:
        """Add a pending OutboxEvent to the current transaction."""
        event = OutboxEvent(
            aggregate_type=aggregate_type,
            aggregate_id=aggregate_id,
            event_type=event_type,
            payload_json=payload,
            status="pending",
        )
        self._session.add(event)
        await self._session.flush()
        return event

    async def claim_due_events(self, *, batch_size: int = 10) -> list[OutboxEvent]:
        """Claim pending or retry-due outbox events using SKIP LOCKED."""
        now = datetime.now(UTC)
        stmt = (
            select(OutboxEvent)
            .where(
                OutboxEvent.status.in_(("pending", "failed")),
                or_(OutboxEvent.next_retry_at.is_(None), OutboxEvent.next_retry_at <= now),
            )
            .order_by(OutboxEvent.created_at.asc())
            .limit(batch_size)
            .with_for_update(skip_locked=True)
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def mark_processed(self, event: OutboxEvent) -> None:
        """Mark an outbox event as processed."""
        event.status = "processed"
        event.processed_at = datetime.now(UTC)
        await self._session.flush()

    async def mark_failed(self, event: OutboxEvent, *, max_retries: int = 3) -> None:
        """Increment retry counter and schedule backoff or move to dead_letter."""
        event.retry_count += 1
        if event.retry_count >= max_retries:
            event.status = "dead_letter"
            event.next_retry_at = None
        else:
            event.status = "failed"
            backoff_seconds = 15 * (2 ** (event.retry_count - 1))
            event.next_retry_at = datetime.now(UTC) + timedelta(seconds=backoff_seconds)
        await self._session.flush()
