"""Knowledge search endpoints (/api/v1/search)."""

from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.database import get_db_session
from app.models.user import User
from app.schemas.search import SearchResponse
from app.services.search_service import SearchService

router = APIRouter(prefix="/search", tags=["search"])


@router.get("", response_model=SearchResponse)
async def search_knowledge(
    q: str = Query(min_length=1, max_length=500),
    project_id: UUID | None = Query(default=None),
    source_type: str | None = Query(default=None),
    include_confidential: bool = Query(default=True),
    limit: int = Query(default=10, ge=1, le=50),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> SearchResponse:
    """Search indexed document chunks using PostgreSQL FTS and exact matching."""
    service = SearchService(session)
    return await service.search(
        user_id=current_user.id,
        query=q,
        project_id=project_id,
        source_type=source_type,
        include_confidential=include_confidential,
        limit=limit,
    )
