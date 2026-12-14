"""Knowledge search endpoints (/api/v1/search)."""

from typing import cast
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.ollama_client import OllamaClient
from app.api.deps import get_app_settings, get_current_user
from app.core.config import Settings
from app.core.database import get_db_session
from app.ingestion.vector_store import QdrantVectorStore
from app.models.user import User
from app.schemas.search import SearchResponse
from app.services.retrieval_service import RetrievalMode
from app.services.search_service import SearchService

router = APIRouter(prefix="/search", tags=["search"])


@router.get("", response_model=SearchResponse)
async def search_knowledge(
    request: Request,
    q: str = Query(min_length=1, max_length=500),
    mode: RetrievalMode = Query(default="hybrid"),
    project_id: UUID | None = Query(default=None),
    source_type: str | None = Query(default=None),
    include_confidential: bool = Query(default=True),
    limit: int = Query(default=10, ge=1, le=50),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> SearchResponse:
    """Search indexed document chunks using Hybrid RRF, Lexical FTS, or Semantic vectors."""
    ollama_client = cast(
        OllamaClient | None,
        getattr(request.app.state, "ollama_client", None),
    )
    vector_store = cast(
        QdrantVectorStore | None,
        getattr(request.app.state, "vector_store", None),
    )
    service = SearchService(
        session,
        settings,
        ollama_client=ollama_client,
        vector_store=vector_store,
    )
    return await service.search(
        user_id=current_user.id,
        query=q,
        mode=mode,
        project_id=project_id,
        source_type=source_type,
        include_confidential=include_confidential,
        limit=limit,
    )
