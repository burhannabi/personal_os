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

from app.agents.verifier import build_retry_query, verify_answer_grounding
from app.ai.ollama_client import (
    OllamaClient,
    OllamaError,
    build_ollama_client,
    scan_and_build_rag_messages,
)
from app.core.config import Settings, get_settings
from app.core.exceptions import NotFoundError
from app.ingestion.indexer import drain_outbox
from app.ingestion.vector_store import (
    QdrantMemoryStore,
    QdrantVectorStore,
    build_memory_vector_store,
    build_vector_store,
)
from app.memory.extractor import extract_memory_candidates
from app.models.conversation import Conversation
from app.repositories.conversation_repository import ConversationRepository
from app.repositories.document_repository import DocumentRepository
from app.repositories.memory_repository import MemoryRepository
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
from app.security.prompt_guard import sanitize_retrieved_text
from app.services.audit_service import AuditService
from app.services.memory_service import MemoryService
from app.services.retrieval_service import RetrievalResult, RetrievalService, RetrievedChunk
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


def _format_citation_location(citation: dict[str, Any]) -> str:
    loc_parts: list[str] = []
    if citation.get("section"):
        loc_parts.append(f"Section: {citation['section']}")
    if citation.get("page_start") is not None:
        p_end = citation.get("page_end")
        page_label = (
            f"p. {citation['page_start']}"
            if p_end is None or p_end == citation["page_start"]
            else f"pp. {citation['page_start']}–{p_end}"
        )
        loc_parts.append(page_label)
    return f" ({', '.join(loc_parts)})" if loc_parts else ""


def _build_structured_fallback_answer(
    *,
    question: str,
    scope_desc: str,
    total_docs: int,
    matched_citations: list[dict[str, Any]],
    chunk_hits: list[RetrievedChunk],
    retrieved_memories: list[dict[str, Any]],
    semantic_used: bool,
) -> str:
    mem_block = ""
    if retrieved_memories:
        mem_lines = [
            f"- [{m.get('memory_type', 'semantic')}] {m.get('content', '')}"
            for m in retrieved_memories
        ]
        mem_block = "**Remembered Context**:\n" + "\n".join(mem_lines) + "\n\n"

    if chunk_hits:
        evidence_lines = [
            f"- **{c['title']}**{_format_citation_location(c)}: {c.get('excerpt') or ''}"
            for c in matched_citations
        ]
        evidence_block = "\n".join(evidence_lines)
        retrieval_mode_label = (
            "Hybrid RRF (Qdrant + PostgreSQL FTS)" if semantic_used else "PostgreSQL FTS"
        )
        return (
            f'Evidence retrieved for "{question}" ({scope_desc}):\n\n'
            f"{mem_block}"
            f"**Retrieved Knowledge Excerpts ({retrieval_mode_label})**:\n{evidence_block}\n\n"
            "Start local Ollama (`ollama serve`) and ensure your configured chat model is pulled "
            "to enable synthesized conversational answers grounded in these citations."
        )
    if retrieved_memories:
        return (
            f'Memory context retrieved for "{question}" ({scope_desc}):\n\n'
            f"{mem_block}"
            "Start local Ollama (`ollama serve`) with a chat model pulled "
            "for streamed LLM synthesis."
        )
    if matched_citations:
        doc_bullets = "\n".join(
            f"- **{c['title']}** ({c['source_type']}, v{c['version']})" for c in matched_citations
        )
        return (
            f'Received your prompt: "{question}"\n\n'
            f"**Workspace Status**: Your turn has been persisted in PostgreSQL "
            f"and scoped to your {scope_desc} ({total_docs} documents available).\n\n"
            f"**Matching Knowledge Library Documents**:\n{doc_bullets}\n\n"
            "Start local Ollama (`ollama serve`) with a chat model pulled "
            "for streamed LLM synthesis."
        )
    return (
        f'Received your prompt: "{question}"\n\n'
        f"**Workspace Status**: Your turn has been persisted in PostgreSQL "
        f"and scoped to your {scope_desc} ({total_docs} documents currently uploaded).\n\n"
        "Upload project documents in the Knowledge Library to index searchable chunks and "
        "enable Hybrid RAG synthesis with local Ollama."
    )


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
    """Execute Hybrid RAG + Memory retrieval, Ollama synthesis, extraction & verification."""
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
        await next_event(
            "step",
            {
                "step": "intent_classification",
                "label": "Analyzing question and workspace scope",
                "status": "completed",
            },
        )

        # Extract durable memories when auto-capture enabled and fetch active memories + chunks
        retrieval_result: RetrievalResult
        history_turns: list[dict[str, str]] = []
        retrieved_memories: list[dict[str, Any]] = []
        captured_memories_payload: dict[str, Any] | None = None

        if auto_memory_extraction:
            try:
                candidates = await extract_memory_candidates(
                    text=question,
                    has_project=project_id is not None,
                    use_llm=(
                        effective_settings.memory_llm_extraction_enabled
                        and effective_settings.ollama_enabled
                    ),
                    ollama_client=effective_ollama,
                )
                if candidates:
                    async with session_factory() as mem_write_session:
                        mem_service = MemoryService(
                            mem_write_session,
                            effective_settings,
                            ollama_client=effective_ollama,
                            vector_store=effective_vectors,
                            memory_store=effective_memory_store,
                        )
                        (
                            saved_mems,
                            m_created,
                            m_updated,
                            m_superseded,
                        ) = await mem_service.ingest_candidates(
                            user_id=user_id,
                            candidates=candidates,
                            project_id=project_id,
                            source_type="conversation",
                            message_id=user_message_id,
                            evidence_location="AI Workspace conversation",
                            excerpt=question,
                        )
                        if m_created + m_updated + m_superseded > 0:
                            await mem_write_session.commit()
                            captured_memories_payload = {
                                "created": m_created,
                                "updated": m_updated,
                                "superseded": m_superseded,
                                "items": [
                                    {
                                        "id": str(m.id),
                                        "memory_type": m.memory_type,
                                        "content": m.content,
                                        "status": m.status,
                                    }
                                    for m in saved_mems
                                ],
                            }
                    if captured_memories_payload is not None:
                        await drain_outbox(
                            session_factory=session_factory,
                            settings=effective_settings,
                            lock=broker.outbox_lock,
                            ollama_client=effective_ollama,
                            vector_store=effective_vectors,
                            memory_store=effective_memory_store,
                        )
            except Exception as exc:
                logger.warning("chat_auto_memory_extraction_skipped", error=str(exc))

        async with session_factory() as read_session:
            conv_repo = ConversationRepository(read_session)
            thread = await conv_repo.get_by_id_for_user(
                conversation_id=conversation_id,
                user_id=user_id,
                with_messages=True,
            )
            if thread is not None and thread.messages:
                # Exclude current triggering turn if already the latest message
                prior = [
                    m
                    for m in thread.messages
                    if not (m.role == "user" and str(m.run_id) == str(run_id))
                ]
                history_turns = [{"role": m.role, "content": m.content} for m in prior[-6:]]

            mem_repo = MemoryRepository(read_session)
            active_memories = await mem_repo.search_active_for_chat(
                user_id=user_id,
                query=question,
                project_id=project_id,
                include_confidential=False,
                limit=6,
            )
            retrieved_memories = [
                {
                    "id": str(m.id),
                    "memory_type": m.memory_type,
                    "content": m.content,
                    "confidence": m.confidence,
                }
                for m in active_memories
            ]

            retrieval = RetrievalService(
                read_session,
                effective_settings,
                ollama_client=effective_ollama,
                vector_store=effective_vectors,
            )
            retrieval_result = await retrieval.retrieve(
                user_id=user_id,
                query=question,
                mode="hybrid",
                project_id=project_id,
                relaxed_lexical=True,
                limit=5,
            )
            doc_repo = DocumentRepository(read_session)
            docs_rows, total_docs = await doc_repo.list_for_user(
                user_id=user_id,
                project_id=project_id,
                limit=50,
                offset=0,
            )

        chunk_hits = list(retrieval_result.items)
        retrieval_attempts = 1
        semantic_used = retrieval_result.semantic_available

        # Bounded additional retrieval retry if initial pass returned sparse coverage
        if len(chunk_hits) < 2 and effective_settings.retrieval_max_retries > 0:
            retry_query = build_retry_query(question)
            if retry_query is not None:
                async with session_factory() as retry_session:
                    retry_retrieval = RetrievalService(
                        retry_session,
                        effective_settings,
                        ollama_client=effective_ollama,
                        vector_store=effective_vectors,
                    )
                    retry_result = await retry_retrieval.retrieve(
                        user_id=user_id,
                        query=retry_query,
                        mode="hybrid",
                        project_id=project_id,
                        relaxed_lexical=True,
                        limit=5,
                    )
                seen_ids = {c.chunk_id for c in chunk_hits}
                added = [c for c in retry_result.items if c.chunk_id not in seen_ids]
                if added:
                    retrieval_attempts = 2
                    chunk_hits = (chunk_hits + added)[:5]
                    semantic_used = semantic_used or retry_result.semantic_available
                    await next_event(
                        "step",
                        {
                            "step": "additional_retrieval",
                            "label": (
                                f"Expanded retrieval pass added {len(added)} supporting chunks"
                            ),
                            "status": "completed",
                            "matched_documents": len(chunk_hits),
                        },
                    )

        prompt_injection_detected = False
        matched_citations: list[dict[str, Any]] = []
        if chunk_hits:
            for hit in chunk_hits:
                scan = sanitize_retrieved_text(hit.snippet)
                if scan.injection_detected:
                    prompt_injection_detected = True
                matched_citations.append(
                    {
                        "document_id": str(hit.document_id),
                        "title": hit.document_title,
                        "source_type": hit.source_type,
                        "version": hit.current_version,
                        "chunk_id": str(hit.chunk_id),
                        "section": hit.section,
                        "page_start": hit.page_start,
                        "page_end": hit.page_end,
                        "excerpt": hit.snippet,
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

        mem_prefix = f"Loaded {len(retrieved_memories)} memories + " if retrieved_memories else ""
        if chunk_hits and semantic_used:
            lookup_label = (
                f"{mem_prefix}Hybrid RAG matched {len(chunk_hits)} chunks (lexical + Qdrant RRF)"
            )
        elif chunk_hits:
            lookup_label = (
                f"{mem_prefix}Lexical retrieval matched {len(chunk_hits)} chunks "
                f"across {total_docs} docs"
            )
        elif retrieved_memories:
            lookup_label = f"Loaded {len(retrieved_memories)} long-term memories"
        else:
            lookup_label = f"Checked Knowledge Library ({total_docs} candidate docs)"

        await next_event(
            "step",
            {
                "step": "context_lookup",
                "label": lookup_label,
                "status": "completed",
                "matched_documents": len(matched_citations),
            },
        )

        scope_desc = "selected project workspace" if project_id else "full Knowledge Library"
        await next_event(
            "step",
            {
                "step": "response_generation",
                "label": (
                    f"Generating response ({effective_settings.ollama_chat_model})"
                    if effective_settings.ollama_enabled
                    else "Streaming workspace response"
                ),
                "status": "in_progress",
            },
        )

        answer_text = ""
        used_ollama = False
        if effective_settings.ollama_enabled:
            messages, llm_scan_flagged = scan_and_build_rag_messages(
                question=question,
                evidence_items=matched_citations,
                memory_items=retrieved_memories,
                history=history_turns,
                scope_desc=scope_desc,
            )
            prompt_injection_detected = prompt_injection_detected or llm_scan_flagged
            streamed_parts: list[str] = []
            try:
                buffer = ""
                async for delta in effective_ollama.stream_chat(messages):
                    streamed_parts.append(delta)
                    buffer += delta
                    if len(buffer) >= 16:
                        await next_event("token", {"delta": buffer})
                        buffer = ""
                if buffer:
                    await next_event("token", {"delta": buffer})
                if streamed_parts:
                    answer_text = "".join(streamed_parts)
                    used_ollama = True
            except OllamaError as exc:
                logger.warning("ollama_generation_fallback", error=str(exc))
                if streamed_parts:
                    answer_text = "".join(streamed_parts)
                    used_ollama = True

        if not used_ollama:
            answer_text = _build_structured_fallback_answer(
                question=question,
                scope_desc=scope_desc,
                total_docs=total_docs,
                matched_citations=matched_citations,
                chunk_hits=chunk_hits,
                retrieved_memories=retrieved_memories,
                semantic_used=semantic_used,
            )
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

        # Agent 8 Verification Gate (deterministic citation & claim grounding check)
        verification_report = await verify_answer_grounding(
            question=question,
            answer_text=answer_text,
            citations=matched_citations,
            retrieved_chunks=chunk_hits,
            retrieved_memories=retrieved_memories,
            prompt_injection_detected=prompt_injection_detected,
            retrieval_attempts=retrieval_attempts,
            llm_verification_enabled=effective_settings.verification_llm_enabled,
            ollama_client=effective_ollama if used_ollama else None,
        )
        verification_payload = verification_report.model_dump()
        await next_event(
            "step",
            {
                "step": "verify_sources",
                "label": (
                    f"Verified citations ({len(verification_report.cited_documents)} sources)"
                    if verification_report.verified
                    else "Completed source check (limited evidence)"
                ),
                "status": "completed",
            },
        )
        await next_event("verification", {"verification": verification_payload})
        if captured_memories_payload is not None:
            await next_event("memories", captured_memories_payload)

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
