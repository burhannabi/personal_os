"""Conversational workspace business logic and SSE run execution shell."""

import asyncio
import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agents.checkpointer import PostgresAgentCheckpointer
from app.agents.orchestrator import OrchestratorDeps, build_orchestrator_graph
from app.ai.model_router import ModelRouter
from app.ai.ollama_client import OllamaClient, build_ollama_client
from app.core.config import Settings, get_settings
from app.core.exceptions import NotFoundError
from app.ingestion.vector_store import (
    QdrantMemoryStore,
    QdrantVectorStore,
    build_memory_vector_store,
    build_vector_store,
)
from app.models.conversation import Conversation
from app.repositories.conversation_repository import ConversationRepository
from app.repositories.project_repository import ProjectRepository
from app.schemas.conversation import (
    ChatRequest,
    ChatStartResponse,
    CitationRef,
    ConversationDetailResponse,
    ConversationListResponse,
    ConversationResponse,
    ConversationUpdateRequest,
    MessageResponse,
    VerificationReport,
)
from app.services.audit_service import AuditService
from app.services.run_stream_broker import RunStreamBroker


def _derive_title(message: str) -> str:
    """Create a concise thread title from the user's opening prompt."""
    single_line = " ".join(message.split())
    if len(single_line) <= 72:
        return single_line
    return f"{single_line[:69].rstrip()}..."


def _format_sse(sequence: int, event_type: str, payload: dict[str, Any]) -> str:
    """Serialize a standard SSE event frame."""
    return f"id: {sequence}\nevent: {event_type}\ndata: {json.dumps(payload)}\n\n"


def _to_message_response(msg: Any) -> MessageResponse:
    citations = (
        [CitationRef.model_validate(item) for item in msg.citations_json]
        if msg.citations_json
        else None
    )
    verification = (
        VerificationReport.model_validate(msg.verification_json)
        if getattr(msg, "verification_json", None)
        else None
    )
    return MessageResponse(
        id=msg.id,
        conversation_id=msg.conversation_id,
        role=msg.role,
        content=msg.content,
        run_id=msg.run_id,
        citations_json=citations,
        verification_json=verification,
        created_at=msg.created_at,
    )


def _to_conversation_response(
    conversation: Conversation,
    message_count: int,
) -> ConversationResponse:
    return ConversationResponse(
        id=conversation.id,
        user_id=conversation.user_id,
        project_id=conversation.project_id,
        title=conversation.title,
        message_count=message_count,
        created_at=conversation.created_at,
        updated_at=conversation.updated_at,
    )


async def _emit_event(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    broker: RunStreamBroker,
    run_id: UUID,
    sequence: int,
    event_type: str,
    payload: dict[str, Any],
) -> None:
    """Persist an ordered event in its own short transaction and wake live streams."""
    async with session_factory() as session:
        repo = ConversationRepository(session)
        await repo.append_run_event(
            run_id=run_id,
            sequence=sequence,
            event_type=event_type,
            payload=payload,
        )
        await session.commit()
    await broker.notify(run_id)


async def execute_chat_run(
    *,
    run_id: UUID,
    user_id: UUID,
    conversation_id: UUID,
    project_id: UUID | None,
    question: str,
    user_message_id: UUID | None = None,
    auto_memory_extraction: bool = True,
    session_factory: async_sessionmaker[AsyncSession],
    broker: RunStreamBroker,
    settings: Settings | None = None,
    ollama_client: OllamaClient | None = None,
    vector_store: QdrantVectorStore | None = None,
    memory_store: QdrantMemoryStore | None = None,
) -> None:
    """Execute selective LangGraph multi-agent workflow, SSE streaming & HITL interrupts."""
    logger = structlog.get_logger(__name__)
    effective_settings = settings or get_settings()
    effective_ollama = ollama_client or build_ollama_client(effective_settings)
    effective_vectors = vector_store or build_vector_store(effective_settings)
    effective_memory_store = memory_store or build_memory_vector_store(effective_settings)
    seq = 0

    async def next_event(event_type: str, payload: dict[str, Any]) -> None:
        nonlocal seq
        seq += 1
        await _emit_event(
            session_factory=session_factory,
            broker=broker,
            run_id=run_id,
            sequence=seq,
            event_type=event_type,
            payload=payload,
        )

    try:
        checkpointer = PostgresAgentCheckpointer(session_factory)
        deps = OrchestratorDeps(
            session_factory=session_factory,
            broker=broker,
            settings=effective_settings,
            model_router=ModelRouter(effective_settings),
            ollama_client=effective_ollama,
            vector_store=effective_vectors,
            memory_store=effective_memory_store,
            emit_event=next_event,
        )
        compiled_graph = build_orchestrator_graph(checkpointer=checkpointer, deps=deps)
        result: dict[str, Any] = await compiled_graph.ainvoke(
            {
                "user_id": str(user_id),
                "conversation_id": str(conversation_id),
                "run_id": str(run_id),
                "project_id": str(project_id) if project_id else None,
                "user_message_id": str(user_message_id) if user_message_id else None,
                "question": question,
                "auto_memory_extraction": auto_memory_extraction,
            },
            config={"configurable": {"thread_id": str(run_id)}},
        )

        answer_text = str(result.get("answer_text") or "")
        matched_citations = list(result.get("citations") or [])
        verification_payload = dict(result.get("verification") or {}) or None
        prompt_injection_detected = bool(result.get("prompt_injection_detected", False))
        proposed_action = result.get("proposed_action")
        is_interrupted = bool(result.get("__interrupt__"))

        if is_interrupted and isinstance(proposed_action, dict):
            await next_event("interrupt", {"action": proposed_action})

        run_status = "awaiting_approval" if is_interrupted else "completed"

        # Persist assistant turn & finalize ChatRun state
        async with session_factory() as write_session:
            conv_repo = ConversationRepository(write_session)
            conversation = await conv_repo.get_by_id_for_user(
                conversation_id=conversation_id,
                user_id=user_id,
            )
            if conversation is None:
                raise NotFoundError("Conversation no longer exists.")

            assistant_msg = await conv_repo.add_message(
                conversation=conversation,
                role="assistant",
                content=answer_text,
                run_id=str(run_id),
                citations_json=matched_citations or None,
                verification_json=verification_payload,
            )
            if prompt_injection_detected:
                await AuditService(write_session).record_event(
                    user_id=user_id,
                    action="chat.prompt_injection_flagged",
                    resource_type="conversation",
                    resource_id=str(conversation_id),
                    details={"run_id": str(run_id)},
                )
            run = await conv_repo.get_run_for_user(run_id=run_id, user_id=user_id)
            if run is not None:
                run.assistant_message_id = assistant_msg.id
                run.status = run_status
                run.completed_at = None if is_interrupted else datetime.now(UTC)
            await write_session.commit()
            assistant_msg_id = str(assistant_msg.id)

        await next_event(
            "done",
            {
                "run_id": str(run_id),
                "conversation_id": str(conversation_id),
                "assistant_message_id": assistant_msg_id,
                "status": run_status,
            },
        )
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.exception("chat_run_failed", run_id=str(run_id), exc_info=exc)
        async with session_factory() as err_session:
            conv_repo = ConversationRepository(err_session)
            run = await conv_repo.get_run_for_user(run_id=run_id, user_id=user_id)
            if run is not None:
                run.status = "failed"
                run.error_message = str(exc)
                run.completed_at = datetime.now(UTC)
                await err_session.commit()
        await next_event(
            "error",
            {"code": "run_failed", "message": "Chat execution failed."},
        )


execute_phase1_chat_run = execute_chat_run


class ConversationService:
    """Service coordinating conversation threads, chat turn initiation, and SSE streaming."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        settings: Settings | None = None,
        ollama_client: OllamaClient | None = None,
        vector_store: QdrantVectorStore | None = None,
        memory_store: QdrantMemoryStore | None = None,
    ) -> None:
        self._session = session
        self._repo = ConversationRepository(session)
        self._projects = ProjectRepository(session)
        self._audit = AuditService(session)
        self._settings = settings
        self._ollama_client = ollama_client
        self._vector_store = vector_store
        self._memory_store = memory_store

    async def _verify_project(self, *, project_id: UUID | None, user_id: UUID) -> None:
        if project_id is None:
            return
        project = await self._projects.get_by_id_for_user(project_id=project_id, user_id=user_id)
        if project is None:
            raise NotFoundError("Target project was not found.")

    async def start_chat_turn(
        self,
        *,
        user_id: UUID,
        payload: ChatRequest,
        session_factory: async_sessionmaker[AsyncSession],
        broker: RunStreamBroker,
        auto_memory_extraction: bool = True,
    ) -> ChatStartResponse:
        """Persist user turn + ChatRun and schedule background SSE response streaming."""
        if payload.conversation_id is not None:
            conversation = await self._repo.get_by_id_for_user(
                conversation_id=payload.conversation_id,
                user_id=user_id,
            )
            if conversation is None:
                raise NotFoundError("Conversation not found.")
        else:
            await self._verify_project(project_id=payload.project_id, user_id=user_id)
            conversation = await self._repo.create_conversation(
                user_id=user_id,
                project_id=payload.project_id,
                title=_derive_title(payload.message),
            )

        run_id = uuid4()
        user_message = await self._repo.add_message(
            conversation=conversation,
            role="user",
            content=payload.message,
            run_id=str(run_id),
        )
        await self._repo.create_run(
            run_id=run_id,
            user_id=user_id,
            conversation_id=conversation.id,
            user_message_id=user_message.id,
        )
        await self._audit.record_event(
            user_id=user_id,
            action="chat.turn_start",
            resource_type="conversation",
            resource_id=str(conversation.id),
            details={"run_id": str(run_id)},
        )
        await self._session.commit()

        broker.spawn(
            execute_chat_run(
                run_id=run_id,
                user_id=user_id,
                conversation_id=conversation.id,
                project_id=conversation.project_id,
                question=payload.message,
                user_message_id=user_message.id,
                auto_memory_extraction=auto_memory_extraction,
                session_factory=session_factory,
                broker=broker,
                settings=self._settings,
                ollama_client=self._ollama_client,
                vector_store=self._vector_store,
                memory_store=self._memory_store,
            )
        )

        return ChatStartResponse(
            conversation_id=conversation.id,
            run_id=run_id,
            user_message=_to_message_response(user_message),
            status="running",
        )

    async def list_conversations(
        self,
        *,
        user_id: UUID,
        project_id: UUID | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> ConversationListResponse:
        """List conversations owned by user_id."""
        rows, total = await self._repo.list_for_user(
            user_id=user_id,
            project_id=project_id,
            limit=limit,
            offset=offset,
        )
        return ConversationListResponse(
            items=[_to_conversation_response(conv, count) for conv, count in rows],
            total=total,
            limit=limit,
            offset=offset,
        )

    async def get_conversation(
        self,
        *,
        conversation_id: UUID,
        user_id: UUID,
    ) -> ConversationDetailResponse:
        """Fetch conversation metadata and ordered message history."""
        conversation = await self._repo.get_by_id_for_user(
            conversation_id=conversation_id,
            user_id=user_id,
            with_messages=True,
        )
        if conversation is None:
            raise NotFoundError("Conversation not found.")
        return ConversationDetailResponse(
            id=conversation.id,
            user_id=conversation.user_id,
            project_id=conversation.project_id,
            title=conversation.title,
            message_count=len(conversation.messages),
            created_at=conversation.created_at,
            updated_at=conversation.updated_at,
            messages=[_to_message_response(m) for m in conversation.messages],
        )

    async def update_conversation(
        self,
        *,
        conversation_id: UUID,
        user_id: UUID,
        payload: ConversationUpdateRequest,
    ) -> ConversationDetailResponse:
        """Rename or re-scope a conversation thread."""
        conversation = await self._repo.get_by_id_for_user(
            conversation_id=conversation_id,
            user_id=user_id,
            with_messages=True,
        )
        if conversation is None:
            raise NotFoundError("Conversation not found.")

        fields = payload.model_fields_set
        if "project_id" in fields:
            await self._verify_project(project_id=payload.project_id, user_id=user_id)
            conversation.project_id = payload.project_id
        if "title" in fields and payload.title is not None:
            conversation.title = payload.title

        await self._session.commit()
        refreshed = await self._repo.get_by_id_for_user(
            conversation_id=conversation_id,
            user_id=user_id,
            with_messages=True,
        )
        if refreshed is None:
            raise NotFoundError("Conversation not found.")
        return ConversationDetailResponse(
            id=refreshed.id,
            user_id=refreshed.user_id,
            project_id=refreshed.project_id,
            title=refreshed.title,
            message_count=len(refreshed.messages),
            created_at=refreshed.created_at,
            updated_at=refreshed.updated_at,
            messages=[_to_message_response(m) for m in refreshed.messages],
        )

    async def delete_conversation(self, *, conversation_id: UUID, user_id: UUID) -> None:
        """Delete a user-owned conversation and its messages/runs."""
        conversation = await self._repo.get_by_id_for_user(
            conversation_id=conversation_id,
            user_id=user_id,
        )
        if conversation is None:
            raise NotFoundError("Conversation not found.")

        title = conversation.title
        await self._repo.delete_conversation(conversation)
        await self._audit.record_event(
            user_id=user_id,
            action="conversation.delete",
            resource_type="conversation",
            resource_id=str(conversation_id),
            details={"title": title},
        )
        await self._session.commit()

    async def assert_run_accessible(self, *, run_id: UUID, user_id: UUID) -> None:
        """Verify caller owns the target ChatRun before opening an SSE stream."""
        run = await self._repo.get_run_for_user(run_id=run_id, user_id=user_id)
        if run is None:
            raise NotFoundError("Chat execution run not found.")


async def stream_run_sse(
    *,
    run_id: UUID,
    user_id: UUID,
    after_sequence: int,
    session_factory: async_sessionmaker[AsyncSession],
    broker: RunStreamBroker,
) -> AsyncIterator[str]:
    """Yield SSE frames with Last-Event-ID replay until run reaches terminal state."""
    cursor = max(0, after_sequence)
    while True:
        async with session_factory() as session:
            repo = ConversationRepository(session)
            run = await repo.get_run_for_user(run_id=run_id, user_id=user_id)
            if run is None:
                yield _format_sse(
                    cursor + 1,
                    "error",
                    {"code": "not_found", "message": "Chat run not found."},
                )
                return
            events = await repo.list_run_events_after(run_id=run_id, after_sequence=cursor)
            run_status = run.status

        terminal_emitted = False
        for ev in events:
            cursor = ev.sequence
            yield _format_sse(ev.sequence, ev.event_type, ev.payload_json)
            if ev.event_type in {"done", "error"}:
                terminal_emitted = True

        if terminal_emitted or run_status in {"completed", "failed"}:
            return

        notified = await broker.wait_for_update(run_id, wait_seconds=15.0)
        if not notified:
            yield ": keepalive\n\n"
