"""Long-term structured Memory Center API routes (/api/v1/memories)."""

from datetime import datetime
from typing import cast
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.ai.ollama_client import OllamaClient
from app.api.deps import get_app_settings, get_current_user
from app.core.config import Settings
from app.core.database import get_db_session
from app.ingestion.vector_store import QdrantMemoryStore, QdrantVectorStore
from app.models.user import User
from app.schemas.memory import (
    MemoryCreateRequest,
    MemoryExportResponse,
    MemoryExtractRequest,
    MemoryExtractResponse,
    MemoryListResponse,
    MemoryMergeRequest,
    MemoryResponse,
    MemorySettingsResponse,
    MemorySettingsUpdateRequest,
    MemoryStatus,
    MemoryType,
    MemoryUpdateRequest,
)
from app.services.memory_service import MemoryService
from app.services.run_stream_broker import RunStreamBroker

router = APIRouter(prefix="/memories", tags=["memories"])


def _build_memory_service(
    session: AsyncSession,
    settings: Settings,
    request: Request,
) -> MemoryService:
    return MemoryService(
        session,
        settings,
        ollama_client=cast(OllamaClient | None, getattr(request.app.state, "ollama_client", None)),
        vector_store=cast(
            QdrantVectorStore | None, getattr(request.app.state, "vector_store", None)
        ),
        memory_store=cast(
            QdrantMemoryStore | None, getattr(request.app.state, "memory_store", None)
        ),
    )


@router.get("/settings", response_model=MemorySettingsResponse)
async def get_memory_settings(
    request: Request,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> MemorySettingsResponse:
    """Return user automatic memory extraction policy."""
    service = _build_memory_service(session, settings, request)
    return await service.get_settings(user=current_user)


@router.patch("/settings", response_model=MemorySettingsResponse)
async def update_memory_settings(
    payload: MemorySettingsUpdateRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> MemorySettingsResponse:
    """Toggle automatic memory extraction on or off."""
    service = _build_memory_service(session, settings, request)
    return await service.update_settings(
        user_id=current_user.id,
        auto_memory_extraction=payload.auto_memory_extraction,
    )


@router.get("/export", response_model=MemoryExportResponse)
async def export_memories(
    request: Request,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> MemoryExportResponse:
    """Export all user-owned memories with full source provenance as JSON."""
    service = _build_memory_service(session, settings, request)
    return await service.export_memories(user_id=current_user.id)


@router.get("", response_model=MemoryListResponse)
async def list_memories(
    request: Request,
    memory_type: MemoryType | None = Query(default=None),
    status_filter: MemoryStatus | None = Query(default=None, alias="status"),
    project_id: UUID | None = Query(default=None),
    include_confidential: bool = Query(default=True),
    q: str | None = Query(default=None, max_length=200),
    valid_at: datetime | None = Query(default=None),
    limit: int = Query(default=30, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> MemoryListResponse:
    """List user-owned structured memories filtered by type, status, project, and text."""
    service = _build_memory_service(session, settings, request)
    return await service.list_memories(
        user_id=current_user.id,
        memory_type=memory_type,
        status=status_filter,
        project_id=project_id,
        include_confidential=include_confidential,
        query_text=q,
        valid_at=valid_at,
        limit=limit,
        offset=offset,
    )


@router.post("", response_model=MemoryResponse, status_code=status.HTTP_201_CREATED)
async def create_memory(
    payload: MemoryCreateRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> MemoryResponse:
    """Manually create a structured memory and supersede conflicting active predicates."""
    session_factory: async_sessionmaker[AsyncSession] = request.app.state.session_factory
    broker: RunStreamBroker = request.app.state.run_broker
    service = _build_memory_service(session, settings, request)
    return await service.create_manual_memory(
        user_id=current_user.id,
        payload=payload,
        session_factory=session_factory,
        broker=broker,
    )


@router.post("/extract", response_model=MemoryExtractResponse, status_code=status.HTTP_201_CREATED)
async def extract_memories(
    payload: MemoryExtractRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> MemoryExtractResponse:
    """Extract structured candidate memories from text and resolve duplicates/conflicts."""
    session_factory: async_sessionmaker[AsyncSession] = request.app.state.session_factory
    broker: RunStreamBroker = request.app.state.run_broker
    service = _build_memory_service(session, settings, request)
    return await service.extract_from_text(
        user_id=current_user.id,
        payload=payload,
        session_factory=session_factory,
        broker=broker,
    )


@router.post("/merge", response_model=MemoryResponse)
async def merge_memories(
    payload: MemoryMergeRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> MemoryResponse:
    """Consolidate multiple memories into one canonical memory while keeping all provenance."""
    session_factory: async_sessionmaker[AsyncSession] = request.app.state.session_factory
    broker: RunStreamBroker = request.app.state.run_broker
    service = _build_memory_service(session, settings, request)
    return await service.merge_memories(
        user_id=current_user.id,
        payload=payload,
        session_factory=session_factory,
        broker=broker,
    )


@router.patch("/{memory_id}", response_model=MemoryResponse)
async def update_memory(
    memory_id: UUID,
    payload: MemoryUpdateRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> MemoryResponse:
    """Edit content, approve pending status, toggle confidentiality, or archive a memory."""
    session_factory: async_sessionmaker[AsyncSession] = request.app.state.session_factory
    broker: RunStreamBroker = request.app.state.run_broker
    service = _build_memory_service(session, settings, request)
    return await service.update_memory(
        memory_id=memory_id,
        user_id=current_user.id,
        payload=payload,
        session_factory=session_factory,
        broker=broker,
    )


@router.delete("/{memory_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_memory(
    memory_id: UUID,
    request: Request,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> Response:
    """Delete a specific memory item and enqueue cascading Qdrant vector removal."""
    session_factory: async_sessionmaker[AsyncSession] = request.app.state.session_factory
    broker: RunStreamBroker = request.app.state.run_broker
    service = _build_memory_service(session, settings, request)
    await service.delete_memory(
        memory_id=memory_id,
        user_id=current_user.id,
        session_factory=session_factory,
        broker=broker,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("", status_code=status.HTTP_204_NO_CONTENT)
async def purge_all_memories(
    request: Request,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> Response:
    """Execute full user memory purge across PostgreSQL and Qdrant."""
    session_factory: async_sessionmaker[AsyncSession] = request.app.state.session_factory
    broker: RunStreamBroker = request.app.state.run_broker
    service = _build_memory_service(session, settings, request)
    await service.purge_all_memories(
        user_id=current_user.id,
        session_factory=session_factory,
        broker=broker,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
