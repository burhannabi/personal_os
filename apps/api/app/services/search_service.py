"""Hybrid search service across PostgreSQL FTS lexical search and Qdrant vectors."""

from datetime import datetime
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.ollama_client import OllamaClient
from app.core.config import Settings
from app.ingestion.vector_store import QdrantVectorStore
from app.schemas.search import SearchHitResponse, SearchResponse
from app.services.retrieval_service import RetrievalMode, RetrievalService


class SearchService:
    """Service executing user-scoped hybrid RRF, lexical, or semantic chunk search."""

    def __init__(
        self,
        session: AsyncSession,
        settings: Settings,
        *,
        ollama_client: OllamaClient | None = None,
        vector_store: QdrantVectorStore | None = None,
    ) -> None:
        self._retrieval = RetrievalService(
            session,
            settings,
            ollama_client=ollama_client,
            vector_store=vector_store,
        )

    async def search(
        self,
        *,
        user_id: UUID,
        query: str,
        mode: RetrievalMode = "hybrid",
        project_id: UUID | None = None,
        source_type: str | None = None,
        include_confidential: bool = True,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        rerank: bool = True,
        limit: int = 10,
    ) -> SearchResponse:
        """Search indexed chunks matching query, metadata, and temporal date filters."""
        result = await self._retrieval.retrieve(
            user_id=user_id,
            query=query,
            mode=mode,
            project_id=project_id,
            source_type=source_type,
            include_confidential=include_confidential,
            date_from=date_from,
            date_to=date_to,
            relaxed_lexical=False,
            rerank=rerank,
            limit=limit,
        )
        items = [
            SearchHitResponse(
                chunk_id=hit.chunk_id,
                document_id=hit.document_id,
                document_title=hit.document_title,
                source_type=hit.source_type,
                project_id=hit.project_id,
                section=hit.section,
                page_start=hit.page_start,
                page_end=hit.page_end,
                snippet=hit.snippet,
                score=hit.score,
                lexical_score=hit.lexical_score,
                semantic_score=hit.semantic_score,
                rerank_score=hit.rerank_score,
                match_sources=hit.match_sources,
                is_confidential=hit.is_confidential,
                current_version=hit.current_version,
            )
            for hit in result.items
        ]
        return SearchResponse(
            query=result.query,
            mode=result.mode_requested,
            mode_used=result.mode_used,
            rerank_mode_used=result.rerank_mode_used,
            lexical_available=result.lexical_available,
            semantic_available=result.semantic_available,
            degraded_reason=result.degraded_reason,
            items=items,
            total=len(items),
        )
