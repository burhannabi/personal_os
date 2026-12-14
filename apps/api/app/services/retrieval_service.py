"""Hybrid RAG retrieval combining PostgreSQL FTS lexical search and Qdrant dense vectors via RRF."""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.ollama_client import OllamaClient, OllamaError, build_ollama_client
from app.core.config import Settings
from app.ingestion.vector_store import (
    QdrantVectorStore,
    VectorHit,
    VectorStoreError,
    build_vector_store,
)
from app.repositories.chunk_repository import ChunkRepository, LexicalHit, build_snippet
from app.retrieval.reranker import (
    RerankInput,
    RerankMode,
    apply_rerank_scores,
    rerank_chunks,
)

RetrievalMode = Literal["hybrid", "lexical", "semantic"]


@dataclass(frozen=True, slots=True)
class RetrievedChunk:
    """Fused search result hydrated and authorized against PostgreSQL."""

    chunk_id: UUID
    document_id: UUID
    document_title: str
    source_type: str
    project_id: UUID | None
    section: str | None
    page_start: int | None
    page_end: int | None
    content: str
    snippet: str
    is_confidential: bool
    current_version: int
    score: float
    lexical_score: float | None
    semantic_score: float | None
    rerank_score: float | None
    match_sources: list[str]


@dataclass(frozen=True, slots=True)
class RetrievalResult:
    """Output from Hybrid/Lexical/Semantic retrieval with channel diagnostics."""

    query: str
    mode_requested: RetrievalMode
    mode_used: str
    rerank_mode_used: str
    lexical_available: bool
    semantic_available: bool
    degraded_reason: str | None
    items: list[RetrievedChunk]


class _Accumulator:
    def __init__(self, chunk_id: UUID) -> None:
        self.chunk_id = chunk_id
        self.lexical_hit: LexicalHit | None = None
        self.vector_hit: VectorHit | None = None
        self.lexical_rank: int | None = None
        self.semantic_rank: int | None = None
        self.match_sources: list[str] = []


class RetrievalService:
    """Executes user-scoped hybrid retrieval with Reciprocal Rank Fusion (RRF)."""

    def __init__(
        self,
        session: AsyncSession,
        settings: Settings,
        *,
        ollama_client: OllamaClient | None = None,
        vector_store: QdrantVectorStore | None = None,
    ) -> None:
        self._chunks = ChunkRepository(session)
        self._settings = settings
        self._ollama = ollama_client or build_ollama_client(settings)
        self._vectors = vector_store or build_vector_store(settings)

    async def _run_lexical(
        self,
        *,
        user_id: UUID,
        query: str,
        project_id: UUID | None,
        source_type: str | None,
        include_confidential: bool,
        date_from: datetime | None,
        date_to: datetime | None,
        relaxed_lexical: bool,
        limit: int,
    ) -> list[LexicalHit]:
        return await self._chunks.search_lexical(
            user_id=user_id,
            query=query,
            project_id=project_id,
            source_type=source_type,
            include_confidential=include_confidential,
            date_from=date_from,
            date_to=date_to,
            relaxed_or=relaxed_lexical,
            limit=limit,
        )

    async def _run_semantic(
        self,
        *,
        user_id: UUID,
        query: str,
        project_id: UUID | None,
        source_type: str | None,
        include_confidential: bool,
        date_from: datetime | None,
        date_to: datetime | None,
        limit: int,
    ) -> tuple[list[VectorHit], bool, str | None]:
        logger = structlog.get_logger(__name__)
        if not self._settings.qdrant_enabled:
            return [], False, "qdrant_disabled"
        if not self._settings.ollama_enabled:
            return [], False, "ollama_disabled"

        try:
            query_vector = await self._ollama.embed_query(query)
            hits = await self._vectors.search_dense(
                user_id=user_id,
                query_vector=query_vector,
                project_id=project_id,
                source_type=source_type,
                include_confidential=include_confidential,
                date_from=date_from,
                date_to=date_to,
                limit=limit,
            )
            return hits, True, None
        except (OllamaError, VectorStoreError) as exc:
            logger.warning("semantic_retrieval_degraded", error=str(exc))
            return [], False, str(exc)[:200]

    async def retrieve(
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
        relaxed_lexical: bool = False,
        rerank: bool = True,
        rerank_mode: RerankMode | None = None,
        limit: int = 10,
    ) -> RetrievalResult:
        """Retrieve ranked chunks across lexical, semantic, or RRF hybrid channels."""
        cleaned = query.strip()
        if not cleaned:
            return RetrievalResult(
                query=cleaned,
                mode_requested=mode,
                mode_used=mode,
                rerank_mode_used="off",
                lexical_available=mode != "semantic",
                semantic_available=False,
                degraded_reason=None,
                items=[],
            )

        run_lex = mode in {"hybrid", "lexical"}
        run_sem = mode in {"hybrid", "semantic"}

        lex_hits: list[LexicalHit] = []
        sem_hits: list[VectorHit] = []
        semantic_available = False
        degraded_reason: str | None = None

        if run_lex:
            lex_limit = max(limit * 2, self._settings.retrieval_lexical_limit)
            lex_hits = await self._run_lexical(
                user_id=user_id,
                query=cleaned,
                project_id=project_id,
                source_type=source_type,
                include_confidential=include_confidential,
                date_from=date_from,
                date_to=date_to,
                relaxed_lexical=relaxed_lexical,
                limit=lex_limit,
            )

        if run_sem:
            sem_limit = max(limit * 2, self._settings.retrieval_dense_limit)
            sem_hits, semantic_available, degraded_reason = await self._run_semantic(
                user_id=user_id,
                query=cleaned,
                project_id=project_id,
                source_type=source_type,
                include_confidential=include_confidential,
                date_from=date_from,
                date_to=date_to,
                limit=sem_limit,
            )

        accumulators: dict[UUID, _Accumulator] = {}
        for rank, lex_hit in enumerate(lex_hits, start=1):
            acc = accumulators.setdefault(lex_hit.chunk.id, _Accumulator(lex_hit.chunk.id))
            acc.lexical_hit = lex_hit
            acc.lexical_rank = rank
            acc.match_sources.append("lexical")

        # Hydrate semantic-only candidates against PostgreSQL so deleted/stale vectors never leak
        missing_ids = [
            sem_hit.chunk_id for sem_hit in sem_hits if sem_hit.chunk_id not in accumulators
        ]
        hydrated_map = await self._chunks.get_hits_by_chunk_ids(
            chunk_ids=missing_ids,
            user_id=user_id,
            project_id=project_id,
            source_type=source_type,
            include_confidential=include_confidential,
            date_from=date_from,
            date_to=date_to,
        )

        valid_sem_rank = 0
        for sem_hit in sem_hits:
            if sem_hit.chunk_id not in accumulators and sem_hit.chunk_id not in hydrated_map:
                continue
            valid_sem_rank += 1
            acc = accumulators.setdefault(sem_hit.chunk_id, _Accumulator(sem_hit.chunk_id))
            acc.vector_hit = sem_hit
            acc.semantic_rank = valid_sem_rank
            if acc.lexical_hit is None:
                acc.lexical_hit = hydrated_map.get(sem_hit.chunk_id)
            acc.match_sources.append("semantic")

        rrf_k = max(1, self._settings.retrieval_rrf_k)
        scored: list[RetrievedChunk] = []
        for acc in accumulators.values():
            sql_hit = acc.lexical_hit
            if sql_hit is None:
                continue

            if mode == "lexical":
                final_score = sql_hit.score
            elif mode == "semantic":
                final_score = round(acc.vector_hit.score, 4) if acc.vector_hit else 0.0
            else:
                rrf_score = 0.0
                if acc.lexical_rank is not None:
                    rrf_score += 1.0 / (rrf_k + acc.lexical_rank)
                if acc.semantic_rank is not None:
                    rrf_score += 1.0 / (rrf_k + acc.semantic_rank)
                final_score = round(rrf_score, 6)

            scored.append(
                RetrievedChunk(
                    chunk_id=sql_hit.chunk.id,
                    document_id=sql_hit.chunk.document_id,
                    document_title=sql_hit.document_title,
                    source_type=sql_hit.source_type,
                    project_id=sql_hit.project_id,
                    section=sql_hit.chunk.section,
                    page_start=sql_hit.chunk.page_start,
                    page_end=sql_hit.chunk.page_end,
                    content=sql_hit.chunk.content,
                    snippet=build_snippet(sql_hit.chunk.content, cleaned),
                    is_confidential=sql_hit.is_confidential,
                    current_version=sql_hit.current_version,
                    score=final_score,
                    lexical_score=sql_hit.score if acc.lexical_rank is not None else None,
                    semantic_score=(
                        round(acc.vector_hit.score, 4) if acc.vector_hit is not None else None
                    ),
                    rerank_score=None,
                    match_sources=acc.match_sources,
                )
            )

        scored.sort(
            key=lambda item: (
                item.score,
                len(item.match_sources),
                item.semantic_score or 0.0,
                item.lexical_score or 0.0,
            ),
            reverse=True,
        )

        effective_rerank: RerankMode = (
            rerank_mode if rerank_mode is not None else self._settings.retrieval_rerank_mode
        )
        if not rerank:
            effective_rerank = "off"

        rerank_mode_used = "off"
        if scored and effective_rerank != "off":
            pool = scored[: max(limit * 2, 12)]
            rerank_inputs = [
                RerankInput(
                    key=str(item.chunk_id),
                    title=item.document_title,
                    section=item.section,
                    content=item.content,
                    base_score=item.score,
                )
                for item in pool
            ]
            reranked_pairs, rerank_mode_used = await rerank_chunks(
                query=cleaned,
                candidates=rerank_inputs,
                mode=effective_rerank,
                ollama_client=self._ollama,
            )
            scored = apply_rerank_scores(pool, reranked_pairs)

        if mode == "hybrid":
            mode_used = "hybrid" if semantic_available else "lexical_fallback"
        else:
            mode_used = mode

        return RetrievalResult(
            query=cleaned,
            mode_requested=mode,
            mode_used=mode_used,
            rerank_mode_used=rerank_mode_used,
            lexical_available=run_lex,
            semantic_available=semantic_available,
            degraded_reason=degraded_reason,
            items=scored[:limit],
        )
