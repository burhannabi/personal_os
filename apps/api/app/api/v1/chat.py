"""Chat turn initiation and Server-Sent Events (SSE) stream endpoints (/api/v1/chat)."""

from typing import cast
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.ai.ollama_client import OllamaClient
from app.api.deps import get_app_settings, get_current_user
from app.core.config import Settings
from app.core.database import get_db_session
from app.ingestion.vector_store import QdrantMemoryStore, QdrantVectorStore
from app.models.user import User
from app.schemas.conversation import ChatRequest, ChatStartResponse
from app.services.conversation_service import ConversationService, stream_run_sse
from app.services.run_stream_broker import RunStreamBroker

router = APIRouter(prefix="/chat", tags=["chat"])


def _parse_last_event_id(header_val: str | None, query_val: int | None) -> int:
    if query_val is not None and query_val >= 0:
        return query_val
    if header_val is not None:
        try:
            parsed = int(header_val.strip())
            if parsed >= 0:
                return parsed
        except ValueError:
            pass
    return 0


@router.post("", response_model=ChatStartResponse, status_code=201)
async def start_chat_turn(
    payload: ChatRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> ChatStartResponse:
    """Start a conversation turn and enqueue asynchronous SSE response streaming."""
    session_factory: async_sessionmaker[AsyncSession] = request.app.state.session_factory
    broker: RunStreamBroker = request.app.state.run_broker
    service = ConversationService(
        session,
        settings=settings,
        ollama_client=cast(OllamaClient | None, getattr(request.app.state, "ollama_client", None)),
        vector_store=cast(
            QdrantVectorStore | None, getattr(request.app.state, "vector_store", None)
        ),
        memory_store=cast(
            QdrantMemoryStore | None, getattr(request.app.state, "memory_store", None)
        ),
    )
    return await service.start_chat_turn(
        user_id=current_user.id,
        payload=payload,
        session_factory=session_factory,
        broker=broker,
        auto_memory_extraction=current_user.auto_memory_extraction,
    )


@router.get("/stream/{run_id}")
async def stream_chat_run(
    run_id: UUID,
    request: Request,
    last_event_id_query: int | None = Query(default=None, alias="last_event_id", ge=0),
    last_event_id_header: str | None = Header(default=None, alias="Last-Event-ID"),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> StreamingResponse:
    """Stream SSE progress, tokens, citations, and completion for a chat run."""
    service = ConversationService(session)
    await service.assert_run_accessible(run_id=run_id, user_id=current_user.id)

    session_factory: async_sessionmaker[AsyncSession] = request.app.state.session_factory
    broker: RunStreamBroker = request.app.state.run_broker
    after_sequence = _parse_last_event_id(last_event_id_header, last_event_id_query)

    return StreamingResponse(
        stream_run_sse(
            run_id=run_id,
            user_id=current_user.id,
            after_sequence=after_sequence,
            session_factory=session_factory,
            broker=broker,
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
