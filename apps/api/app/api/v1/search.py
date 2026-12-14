"""Knowledge search endpoints (/api/v1/search)."""

from datetime import UTC, date, datetime, time
from typing import cast
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.ollama_client import OllamaClient
from app.api.deps import get_app_settings, get_current_user
from app.core.config import Settings
from app.core.database import get_db_session
from app.core.exceptions import AppError
from app.ingestion.vector_store import QdrantVectorStore
from app.models.user import User
from app.schemas.search import SearchResponse
from app.services.retrieval_service import RetrievalMode
from app.services.search_service import SearchService

router = APIRouter(prefix="/search", tags=["search"])


def _parse_date_bound(raw: str | None, *, end_of_day: bool) -> datetime | None:
    if raw is None or not raw.strip():
        return None
    cleaned = raw.strip()
    try:
        if len(cleaned) == 10 and "T" not in cleaned:
            parsed_date = date.fromisoformat(cleaned)
            bound_time = time.max if end_of_day else time.min
            return datetime.combine(parsed_date, bound_time, tzinfo=UTC)
        parsed_dt = datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
        if parsed_dt.tzinfo is None:
            return parsed_dt.replace(tzinfo=UTC)
        return parsed_dt.astimezone(UTC)
    except ValueError as exc:
        raise AppError(
            status_code=422,
            code="validation_error",
            message=f"Invalid date parameter '{cleaned}'. Use YYYY-MM-DD or ISO-8601 format.",
        ) from exc


@router.get("", response_model=SearchResponse)
async def search_knowledge(
    request: Request,
    q: str = Query(min_length=1, max_length=500),
    mode: RetrievalMode = Query(default="hybrid"),
    project_id: UUID | None = Query(default=None),
    source_type: str | None = Query(default=None),
    include_confidential: bool = Query(default=True),
    date_from: str | None = Query(default=None),
    date_to: str | None = Query(default=None),
    rerank: bool = Query(default=True),
    limit: int = Query(default=10, ge=1, le=50),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> SearchResponse:
    """Search indexed document chunks using Hybrid RRF, Lexical FTS, or Semantic vectors."""
    parsed_from = _parse_date_bound(date_from, end_of_day=False)
    parsed_to = _parse_date_bound(date_to, end_of_day=True)
    if parsed_from is not None and parsed_to is not None and parsed_from > parsed_to:
        raise AppError(
            status_code=422,
            code="validation_error",
            message="date_from cannot be after date_to.",
        )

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
        date_from=parsed_from,
        date_to=parsed_to,
        rerank=rerank,
        limit=limit,
    )
