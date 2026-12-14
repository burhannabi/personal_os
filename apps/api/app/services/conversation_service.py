"""Conversational workspace business logic and SSE run execution shell."""

import asyncio
import json
import re
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.exceptions import NotFoundError
from app.models.conversation import Conversation
from app.repositories.chunk_repository import ChunkRepository, build_snippet
from app.repositories.conversation_repository import ConversationRepository
from app.repositories.document_repository import DocumentRepository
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
)
from app.services.audit_service import AuditService
from app.services.run_stream_broker import RunStreamBroker

_TOKEN_RE = re.compile(r"\S+\s*")
_WORD_RE = re.compile(r"[a-z0-9]{3,}")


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
    return MessageResponse(
        id=msg.id,
        conversation_id=msg.conversation_id,
        role=msg.role,
        content=msg.content,
        run_id=msg.run_id,
        citations_json=citations,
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


async def execute_phase1_chat_run(
    *,
    run_id: UUID,
    user_id: UUID,
    conversation_id: UUID,
    project_id: UUID | None,
    question: str,
    session_factory: async_sessionmaker[AsyncSession],
    broker: RunStreamBroker,
) -> None:
    """Execute Phase 1 context-aware response shell and stream ordered SSE events."""
    logger = structlog.get_logger(__name__)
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
        await next_event(
            "step",
            {
                "step": "intent_classification",
                "label": "Analyzing question and workspace scope",
                "status": "completed",
            },
        )

        # Look up matching chunks via PostgreSQL FTS and fall back to document metadata
        async with session_factory() as read_session:
            chunk_repo = ChunkRepository(read_session)
            doc_repo = DocumentRepository(read_session)
            chunk_hits = await chunk_repo.search_lexical(
                user_id=user_id,
                query=question,
                project_id=project_id,
                relaxed_or=True,
                limit=5,
            )
            docs_rows, total_docs = await doc_repo.list_for_user(
                user_id=user_id,
                project_id=project_id,
                limit=50,
                offset=0,
            )

        matched_citations: list[dict[str, Any]] = []
        if chunk_hits:
            for hit in chunk_hits:
                matched_citations.append(
                    {
                        "document_id": str(hit.chunk.document_id),
                        "title": hit.document_title,
                        "source_type": hit.source_type,
                        "version": hit.current_version,
                        "chunk_id": str(hit.chunk.id),
                        "section": hit.chunk.section,
                        "page_start": hit.chunk.page_start,
                        "page_end": hit.chunk.page_end,
                        "excerpt": build_snippet(hit.chunk.content, question, max_len=220),
                    }
                )
        else:
            keywords = set(_WORD_RE.findall(question.lower()))
            for doc, version in docs_rows:
                title_words = set(_WORD_RE.findall(doc.title.lower()))
                if keywords & title_words or project_id is not None:
                    matched_citations.append(
                        {
                            "document_id": str(doc.id),
                            "title": doc.title,
                            "source_type": doc.source_type,
                            "version": version,
                        }
                    )
                if len(matched_citations) >= 5:
                    break

        await next_event(
            "step",
            {
                "step": "context_lookup",
                "label": (
                    f"Lexical retrieval matched {len(chunk_hits)} chunks across {total_docs} docs"
                    if chunk_hits
                    else f"Checked Knowledge Library ({total_docs} candidate docs)"
                ),
                "status": "completed",
                "matched_documents": len(matched_citations),
            },
        )

        await next_event(
            "step",
            {
                "step": "response_generation",
                "label": "Streaming workspace response",
                "status": "in_progress",
            },
        )

        scope_desc = "selected project workspace" if project_id else "full Knowledge Library"
        if chunk_hits:
            evidence_lines: list[str] = []
            for c in matched_citations:
                loc_parts: list[str] = []
                if c.get("section"):
                    loc_parts.append(f"Section: {c['section']}")
                if c.get("page_start") is not None:
                    p_end = c.get("page_end")
                    page_label = (
                        f"p. {c['page_start']}"
                        if p_end is None or p_end == c["page_start"]
                        else f"pp. {c['page_start']}–{p_end}"
                    )
                    loc_parts.append(page_label)
                loc = f" ({', '.join(loc_parts)})" if loc_parts else ""
                excerpt = c.get("excerpt") or ""
                evidence_lines.append(f"- **{c['title']}**{loc}: {excerpt}")
            evidence_block = "\n".join(evidence_lines)
            answer_text = (
                f'Evidence retrieved for "{question}" ({scope_desc}):\n\n'
                f"**Retrieved Knowledge Excerpts (PostgreSQL FTS)**:\n{evidence_block}\n\n"
                "Semantic vector retrieval (Qdrant) and local Ollama answer synthesis "
                "will build on these exact section/page citations in the next slice."
            )
        elif matched_citations:
            doc_bullets = "\n".join(
                f"- **{c['title']}** ({c['source_type']}, v{c['version']})"
                for c in matched_citations
            )
            answer_text = (
                f'Received your prompt: "{question}"\n\n'
                f"**Workspace Status**: Your turn has been persisted in PostgreSQL "
                f"and scoped to your {scope_desc} ({total_docs} documents available).\n\n"
                f"**Matching Knowledge Library Documents**:\n{doc_bullets}\n\n"
                "Full semantic vector retrieval (Qdrant) and local Ollama synthesis "
                "activate in the next Phase 2 slice."
            )
        else:
            answer_text = (
                f'Received your prompt: "{question}"\n\n'
                f"**Workspace Status**: Your turn has been persisted in PostgreSQL "
                f"and scoped to your {scope_desc} ({total_docs} documents currently uploaded).\n\n"
                "Upload project documents in the Knowledge Library to index searchable chunks. "
                "Semantic vector retrieval (Qdrant) and local Ollama synthesis "
                "activate in the next Phase 2 slice."
            )

        # Stream answer cleanly in small word chunks
        tokens = _TOKEN_RE.findall(answer_text) or [answer_text]
        buffer = ""
        for idx, piece in enumerate(tokens, start=1):
            buffer += piece
            if idx % 4 == 0 or idx == len(tokens):
                await next_event("token", {"delta": buffer})
                buffer = ""
                await asyncio.sleep(0.01)

        if matched_citations:
            await next_event("citations", {"citations": matched_citations})

        # Persist assistant turn & finalize ChatRun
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
            )
            run = await conv_repo.get_run_for_user(run_id=run_id, user_id=user_id)
            if run is not None:
                run.assistant_message_id = assistant_msg.id
                run.status = "completed"
                run.completed_at = datetime.now(UTC)
            await write_session.commit()
            assistant_msg_id = str(assistant_msg.id)

        await next_event(
            "done",
            {
                "run_id": str(run_id),
                "conversation_id": str(conversation_id),
                "assistant_message_id": assistant_msg_id,
                "status": "completed",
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


class ConversationService:
    """Service coordinating conversation threads, chat turn initiation, and SSE streaming."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._repo = ConversationRepository(session)
        self._projects = ProjectRepository(session)
        self._audit = AuditService(session)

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
            execute_phase1_chat_run(
                run_id=run_id,
                user_id=user_id,
                conversation_id=conversation.id,
                project_id=conversation.project_id,
                question=payload.message,
                session_factory=session_factory,
                broker=broker,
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
