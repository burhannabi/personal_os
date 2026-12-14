"""Repository for Conversation, Message, ChatRun, and ChatRunEvent persistence."""

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.conversation import ChatRun, ChatRunEvent, Conversation, Message


class ConversationRepository:
    """Data-access operations for conversations, messages, and SSE execution runs."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create_conversation(
        self,
        *,
        user_id: UUID,
        project_id: UUID | None,
        title: str,
    ) -> Conversation:
        """Insert a new conversation thread."""
        conversation = Conversation(
            user_id=user_id,
            project_id=project_id,
            title=title,
        )
        self._session.add(conversation)
        await self._session.flush()
        await self._session.refresh(conversation)
        return conversation

    async def get_by_id_for_user(
        self,
        *,
        conversation_id: UUID,
        user_id: UUID,
        with_messages: bool = False,
    ) -> Conversation | None:
        """Fetch a user-owned conversation, optionally loading its message history."""
        stmt = (
            select(Conversation)
            .execution_options(populate_existing=True)
            .where(Conversation.id == conversation_id, Conversation.user_id == user_id)
        )
        if with_messages:
            stmt = stmt.options(selectinload(Conversation.messages))
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def count_messages(self, *, conversation_id: UUID) -> int:
        """Count messages inside a conversation."""
        stmt = (
            select(func.count())
            .select_from(Message)
            .where(Message.conversation_id == conversation_id)
        )
        result = await self._session.execute(stmt)
        return int(result.scalar_one())

    async def list_for_user(
        self,
        *,
        user_id: UUID,
        project_id: UUID | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[tuple[Conversation, int]], int]:
        """List conversations owned by user_id ordered by most recently updated."""
        filters = [Conversation.user_id == user_id]
        if project_id is not None:
            filters.append(Conversation.project_id == project_id)

        count_stmt = select(func.count()).select_from(Conversation).where(*filters)
        total = int((await self._session.execute(count_stmt)).scalar_one())

        msg_counts = (
            select(
                Message.conversation_id,
                func.count(Message.id).label("msg_count"),
            )
            .group_by(Message.conversation_id)
            .subquery()
        )
        stmt = (
            select(Conversation, func.coalesce(msg_counts.c.msg_count, 0))
            .outerjoin(msg_counts, Conversation.id == msg_counts.c.conversation_id)
            .where(*filters)
            .order_by(Conversation.updated_at.desc(), Conversation.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        rows = [(row[0], int(row[1])) for row in (await self._session.execute(stmt)).all()]
        return rows, total

    async def add_message(
        self,
        *,
        conversation: Conversation,
        role: str,
        content: str,
        run_id: str | None = None,
        citations_json: list[dict[str, Any]] | None = None,
        verification_json: dict[str, Any] | None = None,
    ) -> Message:
        """Append a message and touch parent conversation's updated_at timestamp."""
        message = Message(
            conversation_id=conversation.id,
            role=role,
            content=content,
            run_id=run_id,
            citations_json=citations_json,
            verification_json=verification_json,
        )
        self._session.add(message)
        conversation.updated_at = datetime.now(UTC)
        await self._session.flush()
        await self._session.refresh(message)
        return message

    async def delete_conversation(self, conversation: Conversation) -> None:
        """Delete a conversation and cascade messages/runs."""
        await self._session.delete(conversation)
        await self._session.flush()

    async def create_run(
        self,
        *,
        run_id: UUID,
        user_id: UUID,
        conversation_id: UUID,
        user_message_id: UUID,
    ) -> ChatRun:
        """Create an active ChatRun record."""
        run = ChatRun(
            id=run_id,
            user_id=user_id,
            conversation_id=conversation_id,
            user_message_id=user_message_id,
            status="running",
        )
        self._session.add(run)
        await self._session.flush()
        return run

    async def get_run_for_user(self, *, run_id: UUID, user_id: UUID) -> ChatRun | None:
        """Fetch a user-owned ChatRun."""
        stmt = (
            select(ChatRun)
            .execution_options(populate_existing=True)
            .where(ChatRun.id == run_id, ChatRun.user_id == user_id)
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def append_run_event(
        self,
        *,
        run_id: UUID,
        sequence: int,
        event_type: str,
        payload: dict[str, Any],
    ) -> ChatRunEvent:
        """Persist an ordered SSE event for replay and streaming."""
        event = ChatRunEvent(
            run_id=run_id,
            sequence=sequence,
            event_type=event_type,
            payload_json=payload,
        )
        self._session.add(event)
        await self._session.flush()
        return event

    async def list_run_events_after(
        self,
        *,
        run_id: UUID,
        after_sequence: int = 0,
    ) -> list[ChatRunEvent]:
        """Fetch persisted events strictly after the given sequence number."""
        stmt = (
            select(ChatRunEvent)
            .where(ChatRunEvent.run_id == run_id, ChatRunEvent.sequence > after_sequence)
            .order_by(ChatRunEvent.sequence.asc())
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())
