"""Lexical search service across indexed document chunks."""

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.chunk_repository import ChunkRepository, build_snippet
from app.schemas.search import SearchHitResponse, SearchResponse


class SearchService:
    """Service executing user-scoped PostgreSQL FTS + exact-token search."""

    def __init__(self, session: AsyncSession) -> None:
        self._chunks = ChunkRepository(session)

    async def search(
        self,
        *,
        user_id: UUID,
        query: str,
        project_id: UUID | None = None,
        source_type: str | None = None,
        include_confidential: bool = True,
        limit: int = 10,
    ) -> SearchResponse:
        """Search indexed chunks matching query and metadata filters."""
        hits = await self._chunks.search_lexical(
            user_id=user_id,
            query=query,
            project_id=project_id,
            source_type=source_type,
            include_confidential=include_confidential,
            limit=limit,
        )
        items = [
            SearchHitResponse(
                chunk_id=hit.chunk.id,
                document_id=hit.chunk.document_id,
                document_title=hit.document_title,
                source_type=hit.source_type,
                project_id=hit.project_id,
                section=hit.chunk.section,
                page_start=hit.chunk.page_start,
                page_end=hit.chunk.page_end,
                snippet=build_snippet(hit.chunk.content, query),
                score=hit.score,
                is_confidential=hit.is_confidential,
                current_version=hit.current_version,
            )
            for hit in hits
        ]
        return SearchResponse(query=query, items=items, total=len(items))
