"""Selective LangGraph multi-agent orchestrator with PostgreSQL checkpoints and HITL."""

import asyncio
import re
from collections.abc import Awaitable, Callable, Hashable
from dataclasses import dataclass
from typing import Any, TypedDict
from uuid import UUID

import structlog
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agents.checkpointer import PostgresAgentCheckpointer
from app.agents.verifier import build_retry_query, verify_answer_grounding
from app.ai.model_router import ModelRouter
from app.ai.ollama_client import OllamaClient, OllamaError, scan_and_build_rag_messages
from app.core.config import Settings
from app.ingestion.indexer import drain_outbox
from app.ingestion.vector_store import QdrantMemoryStore, QdrantVectorStore
from app.memory.extractor import extract_memory_candidates
from app.models.document import Document, DocumentVersion
from app.models.memory import Memory
from app.models.project import Project
from app.repositories.conversation_repository import ConversationRepository
from app.repositories.document_repository import DocumentRepository
from app.repositories.memory_repository import MemoryRepository
from app.schemas.action import ActionType, PermissionTier
from app.security.prompt_guard import sanitize_retrieved_text
from app.services.action_service import ActionService
from app.services.memory_service import MemoryService
from app.services.retrieval_service import RetrievalResult, RetrievalService, RetrievedChunk
from app.services.run_stream_broker import RunStreamBroker

_WORD_RE = re.compile(r"[a-zA-Z0-9]{2,}")
_TOKEN_RE = re.compile(r"\S+\s*")

_ACTION_CREATE_TASK_RE = re.compile(
    r"^(?:please\s+|can\s+you\s+|could\s+you\s+)?"
    r"(?:create|add|make|schedule)\s+(?:a\s+)?(?:new\s+)?(?:project\s+)?task(?:\s+(?:to|for|about))?\s*:?\s*(?P<title>.+)$",
    re.IGNORECASE,
)
_ACTION_REMIND_RE = re.compile(
    r"^(?:please\s+)?remind\s+me\s+(?:to\s+)?(?P<title>.+)$",
    re.IGNORECASE,
)
_ACTION_GITHUB_RE = re.compile(
    r"^(?:please\s+|can\s+you\s+)?"
    r"(?:draft|create|prepare|open)\s+(?:a\s+)?github\s+issue(?:\s+(?:for|about|to))?\s*:?\s*(?P<title>.+)$",
    re.IGNORECASE,
)
_ACTION_EMAIL_RE = re.compile(
    r"^(?:please\s+|can\s+you\s+)?"
    r"(?:draft|prepare|write)\s+(?:an?\s+)?email(?:\s+(?:to|about|for))?\s*:?\s*(?P<title>.+)$",
    re.IGNORECASE,
)
_ACTION_MEMORY_RE = re.compile(
    r"^(?:please\s+)?(?:save|add|store)\s+(?:this\s+)?(?:as\s+a\s+)?memory\s*:?\s*(?P<title>.+)$",
    re.IGNORECASE,
)

_TIMELINE_RE = re.compile(
    r"\b(?:what\s+changed|timeline|history\s+of|evolved|over\s+the\s+last|between\s+\w+\s+and|superseded|original\s+plan)\b",
    re.IGNORECASE,
)
_GRAPH_RE = re.compile(
    r"\b(?:related\s+projects?|knowledge\s+graph|connected\s+to|dependencies|relationships?\s+between)\b",
    re.IGNORECASE,
)
_MEMORY_LOOKUP_RE = re.compile(
    r"\b(?:what\s+do\s+you\s+remember|do\s+you\s+recall|my\s+preferences?|what\s+(?:database|editor|framework|tool)\s+do\s+(?:i|we))\b",
    re.IGNORECASE,
)
_DOC_SCOPE_HINTS_RE = re.compile(
    r"\b(?:document|documents|pdf|file|files|spec|specs|doc|docs|repo|repository|library|uploaded)\b",
    re.IGNORECASE,
)


EventEmitter = Callable[[str, dict[str, Any]], Awaitable[None]]


class OrchestratorState(TypedDict, total=False):
    """Typed LangGraph execution state persisted across PostgreSQL checkpoints."""

    user_id: str
    conversation_id: str
    run_id: str
    project_id: str | None
    user_message_id: str | None
    question: str
    auto_memory_extraction: bool

    intent: str
    execution_plan: list[str]
    completed_specialists: list[str]
    action_requested: bool

    history_turns: list[dict[str, str]]
    captured_memories: dict[str, Any] | None
    retrieved_memories: list[dict[str, Any]]
    retrieved_chunks: list[dict[str, Any]]
    timeline_events: list[dict[str, Any]]
    graph_context: list[dict[str, Any]]
    citations: list[dict[str, Any]]
    total_docs: int
    semantic_used: bool
    prompt_injection_detected: bool
    retrieval_attempts: int
    needs_additional_retrieval: bool

    answer_text: str
    used_ollama: bool
    verification: dict[str, Any]

    proposed_action: dict[str, Any] | None
    approval_status: str
    approval_decision_note: str | None


@dataclass(slots=True)
class OrchestratorDeps:
    """Runtime services injected into LangGraph nodes without entering serializable state."""

    session_factory: async_sessionmaker[AsyncSession]
    broker: RunStreamBroker
    settings: Settings
    model_router: ModelRouter
    ollama_client: OllamaClient
    vector_store: QdrantVectorStore
    memory_store: QdrantMemoryStore
    emit_event: EventEmitter


@dataclass(frozen=True, slots=True)
class ActionDraft:
    """Structured action blueprint produced by the Planning Agent."""

    title: str
    action_type: ActionType
    permission_tier: PermissionTier
    target_tool: str
    payload: dict[str, Any]
    rationale: str


def extract_action_draft(question: str) -> ActionDraft | None:
    """Detect whether the user asked to prepare or execute an actionable task/draft."""
    cleaned = " ".join(question.split()).strip().rstrip("?.")
    if not cleaned:
        return None

    m_task = _ACTION_CREATE_TASK_RE.match(cleaned) or _ACTION_REMIND_RE.match(cleaned)
    if m_task:
        raw_title = m_task.group("title").strip(" .")
        priority = (
            "high"
            if any(k in raw_title.lower() for k in ("urgent", "asap", "critical"))
            else "medium"
        )
        title = raw_title[:1].upper() + raw_title[1:] if raw_title else "Follow-up task"
        return ActionDraft(
            title=title[:512],
            action_type="create_task",
            permission_tier="write",
            target_tool="internal.tasks",
            payload={"title": title[:512], "description": cleaned, "priority": priority},
            rationale=f"Planned workspace task from user prompt: '{cleaned[:180]}'",
        )

    m_gh = _ACTION_GITHUB_RE.match(cleaned)
    if m_gh:
        raw_title = m_gh.group("title").strip(" .")
        title = raw_title[:1].upper() + raw_title[1:] if raw_title else "Draft GitHub Issue"
        return ActionDraft(
            title=title[:512],
            action_type="draft_github_issue",
            permission_tier="prepare",
            target_tool="mcp.github.create_issue",
            payload={"issue_title": title[:512], "body_outline": cleaned},
            rationale=(
                "Prepared GitHub issue draft requiring human review before external creation."
            ),
        )

    m_email = _ACTION_EMAIL_RE.match(cleaned)
    if m_email:
        raw_title = m_email.group("title").strip(" .")
        return ActionDraft(
            title=f"Email draft: {raw_title[:200]}",
            action_type="draft_email",
            permission_tier="prepare",
            target_tool="mcp.email.draft",
            payload={"subject": raw_title[:200], "context": cleaned},
            rationale="Prepared email draft awaiting human approval.",
        )

    m_mem = _ACTION_MEMORY_RE.match(cleaned)
    if m_mem:
        raw_fact = m_mem.group("title").strip(" .")
        return ActionDraft(
            title=raw_fact[:250],
            action_type="create_memory",
            permission_tier="write",
            target_tool="internal.memories",
            payload={"content": raw_fact, "memory_type": "semantic"},
            rationale="User requested persisting an explicit long-term memory entry.",
        )

    return None


def classify_intent_and_plan(question: str) -> tuple[str, list[str], ActionDraft | None]:
    """Selectively classify prompt intent and determine the minimal required agent list."""
    draft = extract_action_draft(question)
    if draft is not None:
        return "action_request", ["memory", "research", "planning"], draft

    if _TIMELINE_RE.search(question):
        return "timeline_query", ["memory", "timeline", "research"], None

    if _GRAPH_RE.search(question):
        return "graph_discovery", ["memory", "research", "graph"], None

    if _MEMORY_LOOKUP_RE.search(question):
        if _DOC_SCOPE_HINTS_RE.search(question):
            return "memory_lookup", ["memory", "research"], None
        return "memory_lookup", ["memory"], None

    return "research_qa", ["memory", "research"], None


def _chunk_from_dict(raw: dict[str, Any]) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=UUID(str(raw["chunk_id"])),
        document_id=UUID(str(raw["document_id"])),
        document_title=str(raw["document_title"]),
        source_type=str(raw["source_type"]),
        project_id=UUID(str(raw["project_id"])) if raw.get("project_id") else None,
        section=raw.get("section"),
        page_start=raw.get("page_start"),
        page_end=raw.get("page_end"),
        content=str(raw.get("content") or raw.get("snippet") or ""),
        snippet=str(raw.get("snippet") or ""),
        is_confidential=bool(raw.get("is_confidential", False)),
        current_version=int(raw["current_version"]),
        score=float(raw.get("score") or 0.0),
        lexical_score=(
            float(raw["lexical_score"]) if raw.get("lexical_score") is not None else None
        ),
        semantic_score=(
            float(raw["semantic_score"]) if raw.get("semantic_score") is not None else None
        ),
        rerank_score=(float(raw["rerank_score"]) if raw.get("rerank_score") is not None else None),
        match_sources=[str(s) for s in (raw.get("match_sources") or [])],
    )


def _chunk_to_dict(hit: RetrievedChunk) -> dict[str, Any]:
    return {
        "chunk_id": str(hit.chunk_id),
        "document_id": str(hit.document_id),
        "document_title": hit.document_title,
        "source_type": hit.source_type,
        "project_id": str(hit.project_id) if hit.project_id else None,
        "section": hit.section,
        "page_start": hit.page_start,
        "page_end": hit.page_end,
        "content": hit.content,
        "snippet": hit.snippet,
        "is_confidential": hit.is_confidential,
        "current_version": hit.current_version,
        "score": hit.score,
        "lexical_score": hit.lexical_score,
        "semantic_score": hit.semantic_score,
        "rerank_score": hit.rerank_score,
        "match_sources": hit.match_sources,
    }


def _format_citation_location(citation: dict[str, Any]) -> str:
    parts: list[str] = []
    if citation.get("section"):
        parts.append(f"Section: {citation['section']}")
    if citation.get("page_start") is not None:
        p_end = citation.get("page_end")
        page_lbl = (
            f"p. {citation['page_start']}"
            if p_end is None or p_end == citation["page_start"]
            else f"pp. {citation['page_start']}–{p_end}"
        )
        parts.append(page_lbl)
    return f" ({', '.join(parts)})" if parts else ""


def _build_orchestrated_fallback_answer(
    *,
    question: str,
    scope_desc: str,
    total_docs: int,
    matched_citations: list[dict[str, Any]],
    chunk_hits: list[RetrievedChunk],
    retrieved_memories: list[dict[str, Any]],
    timeline_events: list[dict[str, Any]],
    graph_context: list[dict[str, Any]],
    proposed_action: dict[str, Any] | None,
    semantic_used: bool,
) -> str:
    sections: list[str] = []

    if proposed_action is not None:
        sections.append(
            f"**Prepared HITL Action ({proposed_action['action_type']})**: "
            f"**{proposed_action['title']}** via `{proposed_action['target_tool']}` "
            f"(status: pending approval). Approve or reject in Workspace or Action Center."
        )

    if retrieved_memories:
        mem_lines = [
            f"- [{m.get('memory_type', 'semantic')}] {m.get('content', '')}"
            for m in retrieved_memories
        ]
        sections.append("**Remembered Context**:\n" + "\n".join(mem_lines))

    if timeline_events:
        tl_lines = [
            f"- **{ev.get('timestamp', '')}** · ({ev.get('kind', 'event')}) {ev.get('summary', '')}"
            for ev in timeline_events[:8]
        ]
        sections.append("**Chronological Timeline**:\n" + "\n".join(tl_lines))

    if graph_context:
        g_lines = [
            f"- {item.get('source', '')} ({item.get('relation', '')}) -> {item.get('target', '')}"
            for item in graph_context[:8]
        ]
        sections.append("**Related Workspace Graph**:\n" + "\n".join(g_lines))

    if chunk_hits:
        evidence_lines = [
            f"- **{c['title']}**{_format_citation_location(c)}: {c.get('excerpt') or ''}"
            for c in matched_citations
        ]
        retrieval_mode_label = (
            "Hybrid RRF (Qdrant + PostgreSQL FTS)" if semantic_used else "PostgreSQL FTS"
        )
        sections.append(
            f"**Retrieved Knowledge Excerpts ({retrieval_mode_label})**:\n"
            + "\n".join(evidence_lines)
        )
        return (
            f'Evidence retrieved for "{question}" ({scope_desc}):\n\n'
            + "\n\n".join(sections)
            + "\n\nStart local Ollama (`ollama serve`) and ensure your configured chat model is "
            "pulled to enable synthesized conversational answers grounded in these citations."
        )

    if proposed_action is not None:
        return "\n\n".join(sections)

    if retrieved_memories or timeline_events or graph_context:
        return (
            f'Memory context retrieved for "{question}" ({scope_desc}):\n\n'
            + "\n\n".join(sections)
            + "\n\nStart local Ollama (`ollama serve`) with a chat model pulled "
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


def build_orchestrator_graph(
    *,
    checkpointer: BaseCheckpointSaver[str],
    deps: OrchestratorDeps | None = None,
) -> Any:
    """Compile the selective multi-agent LangGraph StateGraph with persistent checkpointer."""

    def _next_specialist(state: OrchestratorState) -> str:
        plan = state.get("execution_plan") or []
        completed = set(state.get("completed_specialists") or [])
        for step_name in ("memory", "research", "timeline", "graph", "planning"):
            if step_name in plan and step_name not in completed:
                return step_name
        return "synthesize"

    async def orchestrator_plan_node(state: OrchestratorState) -> dict[str, Any]:
        assert deps is not None, "OrchestratorDeps required during live graph execution"  # noqa: S101
        question = state["question"]
        user_id = UUID(state["user_id"])
        conversation_id = UUID(state["conversation_id"])
        run_id = UUID(state["run_id"])
        project_id = UUID(state["project_id"]) if state.get("project_id") else None
        user_message_id = UUID(state["user_message_id"]) if state.get("user_message_id") else None

        intent, execution_plan, _ = classify_intent_and_plan(question)

        # Optional LLM classification refinement when explicitly enabled
        if (
            deps.settings.orchestrator_llm_routing_enabled
            and deps.settings.ollama_enabled
            and intent == "research_qa"
        ):
            classifier_client = deps.model_router.client_for(
                "classification", base_client=deps.ollama_client
            )
            try:
                cls_parts: list[str] = []
                async for delta in classifier_client.stream_chat(
                    [
                        {
                            "role": "system",
                            "content": (
                                "Classify query intent into one token: "
                                "research_qa, memory_lookup, timeline_query, graph_discovery."
                            ),
                        },
                        {"role": "user", "content": question},
                    ]
                ):
                    cls_parts.append(delta)
                raw_cls = "".join(cls_parts)
                cls_low = raw_cls.strip().lower()
                if "timeline_query" in cls_low:
                    intent, execution_plan = "timeline_query", ["memory", "timeline", "research"]
                elif "graph_discovery" in cls_low:
                    intent, execution_plan = "graph_discovery", ["memory", "research", "graph"]
                elif "memory_lookup" in cls_low:
                    intent, execution_plan = "memory_lookup", ["memory"]
            except OllamaError:
                pass

        await deps.emit_event(
            "step",
            {
                "step": "intent_classification",
                "label": f"Orchestrator ({intent}): {', '.join(execution_plan)}",
                "status": "completed",
                "intent": intent,
                "execution_plan": execution_plan,
            },
        )

        # Persist classified plan onto ChatRun and load conversation history + optional auto-memory
        history_turns: list[dict[str, str]] = []
        captured_memories_payload: dict[str, Any] | None = None

        async with deps.session_factory() as session:
            conv_repo = ConversationRepository(session)
            run = await conv_repo.get_run_for_user(run_id=run_id, user_id=user_id)
            if run is not None:
                run.intent = intent
                run.execution_plan_json = execution_plan

            thread = await conv_repo.get_by_id_for_user(
                conversation_id=conversation_id,
                user_id=user_id,
                with_messages=True,
            )
            if thread is not None and thread.messages:
                prior = [
                    m
                    for m in thread.messages
                    if not (m.role == "user" and str(m.run_id) == str(run_id))
                ]
                history_turns = [{"role": m.role, "content": m.content} for m in prior[-6:]]
            await session.commit()

        if state.get("auto_memory_extraction", True) and intent != "action_request":
            try:
                candidates = await extract_memory_candidates(
                    text=question,
                    has_project=project_id is not None,
                    use_llm=(
                        deps.settings.memory_llm_extraction_enabled and deps.settings.ollama_enabled
                    ),
                    ollama_client=deps.model_router.client_for(
                        "memory_extraction", base_client=deps.ollama_client
                    ),
                )
                if candidates:
                    async with deps.session_factory() as mem_session:
                        mem_service = MemoryService(
                            mem_session,
                            deps.settings,
                            ollama_client=deps.ollama_client,
                            vector_store=deps.vector_store,
                            memory_store=deps.memory_store,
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
                            await mem_session.commit()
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
                            session_factory=deps.session_factory,
                            settings=deps.settings,
                            lock=deps.broker.outbox_lock,
                            ollama_client=deps.ollama_client,
                            vector_store=deps.vector_store,
                            memory_store=deps.memory_store,
                        )
            except Exception as exc:
                structlog.get_logger(__name__).warning(
                    "orchestrator_auto_memory_extraction_skipped",
                    error=str(exc),
                )

        return {
            "intent": intent,
            "execution_plan": execution_plan,
            "completed_specialists": [],
            "action_requested": intent == "action_request",
            "history_turns": history_turns,
            "captured_memories": captured_memories_payload,
            "retrieved_memories": [],
            "retrieved_chunks": [],
            "timeline_events": [],
            "graph_context": [],
            "citations": [],
            "total_docs": 0,
            "semantic_used": False,
            "prompt_injection_detected": False,
            "retrieval_attempts": 1,
            "needs_additional_retrieval": False,
        }

    async def retrieve_memory_node(state: OrchestratorState) -> dict[str, Any]:
        assert deps is not None  # noqa: S101
        user_id = UUID(state["user_id"])
        project_id = UUID(state["project_id"]) if state.get("project_id") else None

        async with deps.session_factory() as read_session:
            mem_repo = MemoryRepository(read_session)
            active_memories = await mem_repo.search_active_for_chat(
                user_id=user_id,
                query=state["question"],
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

        completed = list(state.get("completed_specialists") or []) + ["memory"]
        plan = state.get("execution_plan") or []
        if "research" not in plan:
            await deps.emit_event(
                "step",
                {
                    "step": "context_lookup",
                    "label": (
                        f"Loaded {len(retrieved_memories)} long-term memories"
                        if retrieved_memories
                        else "Checked Long-Term Memory (0 relevant facts)"
                    ),
                    "status": "completed",
                    "matched_documents": 0,
                },
            )
        return {
            "retrieved_memories": retrieved_memories,
            "completed_specialists": completed,
        }

    async def research_sources_node(state: OrchestratorState) -> dict[str, Any]:
        assert deps is not None  # noqa: S101
        user_id = UUID(state["user_id"])
        project_id = UUID(state["project_id"]) if state.get("project_id") else None
        question = state["question"]

        async with deps.session_factory() as read_session:
            retrieval = RetrievalService(
                read_session,
                deps.settings,
                ollama_client=deps.ollama_client,
                vector_store=deps.vector_store,
            )
            retrieval_result: RetrievalResult = await retrieval.retrieve(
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
        attempts = 1
        semantic_used = retrieval_result.semantic_available

        # Bounded adaptive additional retrieval when initial evidence is sparse
        if len(chunk_hits) < 2 and deps.settings.retrieval_max_retries > 0:
            retry_query = build_retry_query(question)
            if retry_query is not None:
                async with deps.session_factory() as retry_session:
                    retry_retrieval = RetrievalService(
                        retry_session,
                        deps.settings,
                        ollama_client=deps.ollama_client,
                        vector_store=deps.vector_store,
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
                    attempts = 2
                    chunk_hits = (chunk_hits + added)[:5]
                    semantic_used = semantic_used or retry_result.semantic_available
                    await deps.emit_event(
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

        retrieved_memories = state.get("retrieved_memories") or []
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

        await deps.emit_event(
            "step",
            {
                "step": "context_lookup",
                "label": lookup_label,
                "status": "completed",
                "matched_documents": len(matched_citations),
            },
        )

        return {
            "retrieved_chunks": [_chunk_to_dict(c) for c in chunk_hits],
            "citations": matched_citations,
            "total_docs": total_docs,
            "semantic_used": semantic_used,
            "prompt_injection_detected": prompt_injection_detected,
            "retrieval_attempts": attempts,
            "completed_specialists": list(state.get("completed_specialists") or []) + ["research"],
        }

    async def retrieve_timeline_node(state: OrchestratorState) -> dict[str, Any]:
        assert deps is not None  # noqa: S101
        user_id = UUID(state["user_id"])
        project_id = UUID(state["project_id"]) if state.get("project_id") else None

        events: list[dict[str, Any]] = []
        async with deps.session_factory() as read_session:
            mem_stmt = select(Memory).where(
                Memory.user_id == user_id,
                Memory.is_confidential.is_(False),
                Memory.status.in_(["active", "superseded"]),
            )
            if project_id is not None:
                mem_stmt = mem_stmt.where(Memory.project_id == project_id)
            mem_rows = (
                await read_session.scalars(mem_stmt.order_by(Memory.valid_from.desc()).limit(10))
            ).all()

            for mem in mem_rows:
                status_tag = "superseded" if mem.status == "superseded" else "active"
                summary = f"({status_tag}) {mem.content}"
                if mem.valid_until is not None:
                    summary += f" [replaced at {mem.valid_until.date().isoformat()}]"
                events.append(
                    {
                        "timestamp": mem.valid_from.isoformat(),
                        "kind": f"memory.{mem.memory_type}",
                        "summary": summary,
                    }
                )

            doc_stmt = (
                select(Document, DocumentVersion)
                .join(DocumentVersion, DocumentVersion.document_id == Document.id)
                .where(Document.user_id == user_id, Document.deleted_at.is_(None))
            )
            if project_id is not None:
                doc_stmt = doc_stmt.where(Document.project_id == project_id)
            doc_rows = (
                await read_session.execute(
                    doc_stmt.order_by(DocumentVersion.created_at.desc()).limit(8)
                )
            ).all()
            for doc, ver in doc_rows:
                events.append(
                    {
                        "timestamp": ver.created_at.isoformat(),
                        "kind": "document.version",
                        "summary": f"{doc.title} (v{ver.version}, {doc.index_status})",
                    }
                )

        events.sort(key=lambda item: item["timestamp"], reverse=True)
        await deps.emit_event(
            "step",
            {
                "step": "timeline_retrieval",
                "label": f"Timeline Agent traced {len(events)} historical events",
                "status": "completed",
            },
        )
        return {
            "timeline_events": events[:12],
            "completed_specialists": list(state.get("completed_specialists") or []) + ["timeline"],
        }

    async def explore_graph_node(state: OrchestratorState) -> dict[str, Any]:
        assert deps is not None  # noqa: S101
        user_id = UUID(state["user_id"])

        edges: list[dict[str, Any]] = []
        async with deps.session_factory() as read_session:
            projects = (
                await read_session.scalars(
                    select(Project).where(Project.user_id == user_id).limit(10)
                )
            ).all()
            proj_map = {p.id: p.name for p in projects}

            mems = (
                await read_session.scalars(
                    select(Memory)
                    .where(
                        Memory.user_id == user_id,
                        Memory.status == "active",
                        Memory.is_confidential.is_(False),
                    )
                    .limit(15)
                )
            ).all()
            for mem in mems:
                edges.append(
                    {
                        "source": proj_map.get(mem.project_id, mem.subject)
                        if mem.project_id
                        else mem.subject,
                        "relation": mem.predicate,
                        "target": mem.object,
                    }
                )

        await deps.emit_event(
            "step",
            {
                "step": "knowledge_graph",
                "label": f"Graph Discovery mapped {len(edges)} entity relations",
                "status": "completed",
            },
        )
        return {
            "graph_context": edges[:12],
            "completed_specialists": list(state.get("completed_specialists") or []) + ["graph"],
        }

    async def plan_action_node(state: OrchestratorState) -> dict[str, Any]:
        assert deps is not None  # noqa: S101
        user_id = UUID(state["user_id"])
        conversation_id = UUID(state["conversation_id"])
        run_id = UUID(state["run_id"])
        project_id = UUID(state["project_id"]) if state.get("project_id") else None

        draft = extract_action_draft(state["question"])
        serialized_action: dict[str, Any] | None = None
        if draft is not None:
            async with deps.session_factory() as session:
                svc = ActionService(
                    session,
                    deps.settings,
                    session_factory=deps.session_factory,
                    ollama_client=deps.ollama_client,
                    vector_store=deps.vector_store,
                    memory_store=deps.memory_store,
                )
                action = await svc.propose_action(
                    user_id=user_id,
                    title=draft.title,
                    action_type=draft.action_type,
                    permission_tier=draft.permission_tier,
                    target_tool=draft.target_tool,
                    payload=draft.payload,
                    rationale=draft.rationale,
                    project_id=project_id,
                    conversation_id=conversation_id,
                    run_id=run_id,
                )
                await session.commit()
                await session.refresh(action)
                serialized_action = {
                    "id": str(action.id),
                    "title": action.title,
                    "action_type": action.action_type,
                    "permission_tier": action.permission_tier,
                    "status": action.status,
                    "target_tool": action.target_tool,
                    "payload_json": action.payload_json,
                    "rationale": action.rationale,
                    "project_id": str(action.project_id) if action.project_id else None,
                    "run_id": str(action.run_id) if action.run_id else None,
                    "created_at": action.created_at.isoformat(),
                }

            await deps.emit_event(
                "step",
                {
                    "step": "plan_action",
                    "label": f"Planning Agent proposed action: {draft.title}",
                    "status": "completed",
                },
            )

        return {
            "proposed_action": serialized_action,
            "approval_status": "pending" if serialized_action else "not_required",
            "completed_specialists": list(state.get("completed_specialists") or []) + ["planning"],
        }

    async def synthesize_answer_node(state: OrchestratorState) -> dict[str, Any]:
        assert deps is not None  # noqa: S101
        question = state["question"]
        project_id = state.get("project_id")
        scope_desc = "selected project workspace" if project_id else "full Knowledge Library"
        matched_citations = list(state.get("citations") or [])
        chunk_hits = [_chunk_from_dict(c) for c in (state.get("retrieved_chunks") or [])]
        retrieved_memories = list(state.get("retrieved_memories") or [])
        timeline_events = list(state.get("timeline_events") or [])
        graph_context = list(state.get("graph_context") or [])
        proposed_action = state.get("proposed_action")
        history_turns = list(state.get("history_turns") or [])
        prompt_injection_detected = bool(state.get("prompt_injection_detected", False))

        await deps.emit_event(
            "step",
            {
                "step": "response_generation",
                "label": (
                    f"Generating response ({deps.model_router.get_model('reasoning')})"
                    if deps.settings.ollama_enabled
                    else "Streaming workspace response"
                ),
                "status": "in_progress",
            },
        )

        # Fold timeline or graph highlights concisely into extra memory context for LLM synthesis
        combined_memories = list(retrieved_memories)
        for ev in timeline_events[:4]:
            combined_memories.append(
                {
                    "memory_type": "timeline",
                    "content": f"{ev['timestamp']}: {ev['summary']}",
                }
            )
        for rel in graph_context[:4]:
            combined_memories.append(
                {
                    "memory_type": "graph",
                    "content": f"{rel['source']} {rel['relation']} {rel['target']}",
                }
            )
        if proposed_action is not None:
            combined_memories.append(
                {
                    "memory_type": "action",
                    "content": (
                        f"Prepared pending approval action '{proposed_action['title']}' "
                        f"({proposed_action['action_type']} via {proposed_action['target_tool']})."
                    ),
                }
            )

        answer_text = ""
        used_ollama = False
        reasoning_client = deps.model_router.client_for("reasoning", base_client=deps.ollama_client)

        if deps.settings.ollama_enabled:
            messages, llm_scan_flagged = scan_and_build_rag_messages(
                question=question,
                evidence_items=matched_citations,
                memory_items=combined_memories,
                history=history_turns,
                scope_desc=scope_desc,
            )
            prompt_injection_detected = prompt_injection_detected or llm_scan_flagged
            streamed_parts: list[str] = []
            try:
                buffer = ""
                async for delta in reasoning_client.stream_chat(messages):
                    streamed_parts.append(delta)
                    buffer += delta
                    if len(buffer) >= 16:
                        await deps.emit_event("token", {"delta": buffer})
                        buffer = ""
                if buffer:
                    await deps.emit_event("token", {"delta": buffer})
                if streamed_parts:
                    answer_text = "".join(streamed_parts)
                    used_ollama = True
            except OllamaError:
                if streamed_parts:
                    answer_text = "".join(streamed_parts)
                    used_ollama = True

        if not used_ollama:
            answer_text = _build_orchestrated_fallback_answer(
                question=question,
                scope_desc=scope_desc,
                total_docs=int(state.get("total_docs") or 0),
                matched_citations=matched_citations,
                chunk_hits=chunk_hits,
                retrieved_memories=retrieved_memories,
                timeline_events=timeline_events,
                graph_context=graph_context,
                proposed_action=proposed_action,
                semantic_used=bool(state.get("semantic_used", False)),
            )
            tokens = _TOKEN_RE.findall(answer_text) or [answer_text]
            buffer = ""
            for idx, piece in enumerate(tokens, start=1):
                buffer += piece
                if idx % 4 == 0 or idx == len(tokens):
                    await deps.emit_event("token", {"delta": buffer})
                    buffer = ""
                    await asyncio.sleep(0.01)

        if matched_citations:
            await deps.emit_event("citations", {"citations": matched_citations})

        return {
            "answer_text": answer_text,
            "used_ollama": used_ollama,
            "prompt_injection_detected": prompt_injection_detected,
        }

    async def verify_sources_node(state: OrchestratorState) -> dict[str, Any]:
        assert deps is not None  # noqa: S101
        chunk_hits = [_chunk_from_dict(c) for c in (state.get("retrieved_chunks") or [])]
        matched_citations = list(state.get("citations") or [])
        retrieved_memories = list(state.get("retrieved_memories") or [])
        used_ollama = bool(state.get("used_ollama", False))

        verification_report = await verify_answer_grounding(
            question=state["question"],
            answer_text=state.get("answer_text") or "",
            citations=matched_citations,
            retrieved_chunks=chunk_hits,
            retrieved_memories=retrieved_memories,
            prompt_injection_detected=bool(state.get("prompt_injection_detected", False)),
            retrieval_attempts=int(state.get("retrieval_attempts") or 1),
            llm_verification_enabled=deps.settings.verification_llm_enabled,
            ollama_client=(
                deps.model_router.client_for("verification", base_client=deps.ollama_client)
                if used_ollama
                else None
            ),
        )
        verification_payload = verification_report.model_dump()

        await deps.emit_event(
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
        await deps.emit_event("verification", {"verification": verification_payload})
        if state.get("captured_memories") is not None:
            await deps.emit_event("memories", dict(state["captured_memories"] or {}))

        return {"verification": verification_payload}

    def _route_after_verify(state: OrchestratorState) -> str:
        if state.get("action_requested") and state.get("proposed_action") is not None:
            return "human_approval"
        return END

    async def human_approval_node(state: OrchestratorState) -> dict[str, Any]:
        proposed = state.get("proposed_action")
        decision_data = interrupt({"action": proposed})
        decision = str(decision_data.get("decision", "rejected")).lower()
        note = decision_data.get("note")
        return {
            "approval_status": "approved" if decision == "approved" else "rejected",
            "approval_decision_note": str(note) if note else None,
        }

    graph = StateGraph(OrchestratorState)
    graph.add_node("orchestrator_plan", orchestrator_plan_node)
    graph.add_node("memory", retrieve_memory_node)
    graph.add_node("research", research_sources_node)
    graph.add_node("timeline", retrieve_timeline_node)
    graph.add_node("graph", explore_graph_node)
    graph.add_node("planning", plan_action_node)
    graph.add_node("synthesize", synthesize_answer_node)
    graph.add_node("verify_sources", verify_sources_node)
    graph.add_node("human_approval", human_approval_node)

    specialist_routes: dict[Hashable, str] = {
        "memory": "memory",
        "research": "research",
        "timeline": "timeline",
        "graph": "graph",
        "planning": "planning",
        "synthesize": "synthesize",
    }
    approval_routes: dict[Hashable, str] = {
        "human_approval": "human_approval",
        END: END,
    }

    graph.add_edge(START, "orchestrator_plan")
    graph.add_conditional_edges("orchestrator_plan", _next_specialist, specialist_routes)
    graph.add_conditional_edges("memory", _next_specialist, specialist_routes)
    graph.add_conditional_edges("research", _next_specialist, specialist_routes)
    graph.add_conditional_edges("timeline", _next_specialist, specialist_routes)
    graph.add_conditional_edges("graph", _next_specialist, specialist_routes)
    graph.add_conditional_edges("planning", _next_specialist, specialist_routes)
    graph.add_edge("synthesize", "verify_sources")
    graph.add_conditional_edges("verify_sources", _route_after_verify, approval_routes)
    graph.add_edge("human_approval", END)

    return graph.compile(checkpointer=checkpointer)


async def resume_run_checkpoint(
    *,
    run_id: UUID,
    decision: str,
    note: str | None,
    session_factory: async_sessionmaker[AsyncSession],
) -> str | None:
    """Resume an interrupted LangGraph thread cleanly inside PostgreSQL checkpoints."""
    checkpointer = PostgresAgentCheckpointer(session_factory)
    thread_config = {"configurable": {"thread_id": str(run_id)}}
    existing = await checkpointer.aget_tuple(thread_config)  # type: ignore[arg-type]
    if existing is None:
        return None

    compiled = build_orchestrator_graph(checkpointer=checkpointer, deps=None)
    resumed: dict[str, Any] = await compiled.ainvoke(
        Command(resume={"decision": decision, "note": note}),
        config=thread_config,
    )
    return str(resumed.get("approval_status") or decision)
