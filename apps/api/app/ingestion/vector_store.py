"""Qdrant vector store integration for semantic chunk storage, filtering, and lifecycle sync."""

from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from qdrant_client import AsyncQdrantClient, models

from app.core.config import Settings
from app.models.document import Chunk


class VectorStoreError(Exception):
    """Raised when vector storage or similarity search encounters an operational error."""


@dataclass(frozen=True, slots=True)
class QdrantHealth:
    """Snapshot of Qdrant connectivity and chunk collection status."""

    enabled: bool
    reachable: bool
    collection_name: str
    collection_exists: bool
    points_count: int | None = None
    vector_size: int | None = None
    error: str | None = None


@dataclass(frozen=True, slots=True)
class VectorHit:
    """Dense vector similarity search hit returned from Qdrant."""

    chunk_id: UUID
    document_id: UUID
    document_version_id: UUID | None
    document_title: str
    source_type: str
    project_id: UUID | None
    section: str | None
    page_start: int | None
    page_end: int | None
    content: str
    is_confidential: bool
    current_version: int
    score: float


def format_chunk_for_embedding(
    *,
    document_title: str,
    section: str | None,
    content: str,
) -> str:
    """Format chunk text with document title and section heading for higher-signal embeddings."""
    header_parts = [f"Title: {document_title}"]
    if section:
        header_parts.append(f"Section: {section}")
    return "\n".join(header_parts) + "\n\n" + content


def _extract_vector_size(vectors_cfg: Any) -> int | None:
    if isinstance(vectors_cfg, models.VectorParams):
        return int(vectors_cfg.size)
    if isinstance(vectors_cfg, dict) and vectors_cfg:
        first = next(iter(vectors_cfg.values()))
        if isinstance(first, models.VectorParams):
            return int(first.size)
    return None


def _parse_optional_uuid(raw: Any) -> UUID | None:
    if not raw or not isinstance(raw, str):
        return None
    try:
        return UUID(raw)
    except ValueError:
        return None


def _document_filter(document_id: UUID) -> models.Filter:
    return models.Filter(
        must=[
            models.FieldCondition(
                key="document_id",
                match=models.MatchValue(value=str(document_id)),
            )
        ]
    )


class QdrantVectorStore:
    """Async Qdrant client wrapper enforcing user isolation, scope sync, and cascading deletes."""

    def __init__(
        self,
        *,
        url: str,
        collection_name: str,
        api_key: str | None = None,
        enabled: bool = True,
        timeout_seconds: float = 5.0,
        client: AsyncQdrantClient | None = None,
    ) -> None:
        self._url = url
        self._collection_name = collection_name
        self._api_key = api_key
        self._enabled = enabled
        self._timeout_seconds = timeout_seconds
        self._injected_client = client

    @asynccontextmanager
    async def _use_client(self) -> AsyncIterator[AsyncQdrantClient]:
        if self._injected_client is not None:
            yield self._injected_client
            return

        owned = AsyncQdrantClient(
            url=self._url,
            api_key=self._api_key or None,
            timeout=max(1, int(round(self._timeout_seconds))),
        )
        try:
            yield owned
        finally:
            await owned.close()

    async def health(self) -> QdrantHealth:
        """Probe Qdrant reachability and inspect chunk collection statistics safely."""
        if not self._enabled:
            return QdrantHealth(
                enabled=False,
                reachable=False,
                collection_name=self._collection_name,
                collection_exists=False,
                error="qdrant_disabled",
            )

        try:
            async with self._use_client() as client:
                exists = await client.collection_exists(self._collection_name)
                if not exists:
                    return QdrantHealth(
                        enabled=True,
                        reachable=True,
                        collection_name=self._collection_name,
                        collection_exists=False,
                        points_count=0,
                    )
                info = await client.get_collection(self._collection_name)
                return QdrantHealth(
                    enabled=True,
                    reachable=True,
                    collection_name=self._collection_name,
                    collection_exists=True,
                    points_count=info.points_count or 0,
                    vector_size=_extract_vector_size(info.config.params.vectors),
                )
        except Exception as exc:
            return QdrantHealth(
                enabled=True,
                reachable=False,
                collection_name=self._collection_name,
                collection_exists=False,
                error=str(exc),
            )

    async def ensure_collection(self, vector_size: int) -> None:
        """Ensure Qdrant collection and payload keyword indexes exist with matching dimensions."""
        if not self._enabled:
            return
        if vector_size <= 0:
            raise VectorStoreError(f"Invalid vector size: {vector_size}")

        try:
            async with self._use_client() as client:
                exists = await client.collection_exists(self._collection_name)
                if exists:
                    info = await client.get_collection(self._collection_name)
                    existing_size = _extract_vector_size(info.config.params.vectors)
                    if existing_size is not None and existing_size != vector_size:
                        raise VectorStoreError(
                            f"Qdrant collection '{self._collection_name}' expects dimension "
                            f"{existing_size}, got {vector_size}."
                        )
                    return

                await client.create_collection(
                    collection_name=self._collection_name,
                    vectors_config=models.VectorParams(
                        size=vector_size,
                        distance=models.Distance.COSINE,
                    ),
                )
                for field_name in (
                    "user_id",
                    "document_id",
                    "project_id",
                    "source_type",
                    "access_scope",
                    "chunk_id",
                ):
                    await client.create_payload_index(
                        collection_name=self._collection_name,
                        field_name=field_name,
                        field_schema=models.PayloadSchemaType.KEYWORD,
                    )
                await client.create_payload_index(
                    collection_name=self._collection_name,
                    field_name="created_at_ts",
                    field_schema=models.PayloadSchemaType.FLOAT,
                )
        except VectorStoreError:
            raise
        except Exception as exc:
            raise VectorStoreError(f"Failed to ensure Qdrant collection: {exc}") from exc

    async def delete_document_vectors(self, document_id: UUID) -> None:
        """Remove all Qdrant vector points associated with document_id."""
        if not self._enabled:
            return
        try:
            async with self._use_client() as client:
                if not await client.collection_exists(self._collection_name):
                    return
                await client.delete(
                    collection_name=self._collection_name,
                    points_selector=models.FilterSelector(filter=_document_filter(document_id)),
                    wait=True,
                )
        except Exception as exc:
            raise VectorStoreError(f"Failed deleting Qdrant vectors: {exc}") from exc

    async def upsert_document_chunks(
        self,
        *,
        document_id: UUID,
        document_version_id: UUID,
        user_id: UUID,
        project_id: UUID | None,
        document_title: str,
        source_type: str,
        access_scope: str,
        is_confidential: bool,
        current_version: int,
        document_created_at: datetime | None = None,
        chunks: Sequence[Chunk],
        vectors: Sequence[Sequence[float]],
        batch_size: int = 128,
    ) -> int:
        """Replace Qdrant points for document_id atomically per indexing pass."""
        if not self._enabled:
            return 0
        if len(chunks) != len(vectors):
            raise VectorStoreError("Chunk and vector counts do not match.")

        await self.delete_document_vectors(document_id)
        if not chunks:
            return 0

        vector_size = len(vectors[0])
        await self.ensure_collection(vector_size)

        doc_ts: float | None = None
        if document_created_at is not None:
            aware = (
                document_created_at.replace(tzinfo=UTC)
                if document_created_at.tzinfo is None
                else document_created_at.astimezone(UTC)
            )
            doc_ts = aware.timestamp()

        points: list[models.PointStruct] = []
        for chunk, vec in zip(chunks, vectors, strict=True):
            chunk_ts = doc_ts
            if chunk_ts is None and chunk.created_at is not None:
                aware_c = (
                    chunk.created_at.replace(tzinfo=UTC)
                    if chunk.created_at.tzinfo is None
                    else chunk.created_at.astimezone(UTC)
                )
                chunk_ts = aware_c.timestamp()
            payload: dict[str, Any] = {
                "chunk_id": str(chunk.id),
                "document_id": str(document_id),
                "document_version_id": str(document_version_id),
                "user_id": str(user_id),
                "project_id": str(project_id) if project_id else None,
                "document_title": document_title,
                "source_type": source_type,
                "access_scope": access_scope,
                "is_confidential": is_confidential,
                "current_version": current_version,
                "created_at_ts": chunk_ts,
                "section": chunk.section,
                "page_start": chunk.page_start,
                "page_end": chunk.page_end,
                "chunk_index": chunk.chunk_index,
                "content": chunk.content,
            }
            points.append(
                models.PointStruct(
                    id=str(chunk.id),
                    vector=[float(v) for v in vec],
                    payload=payload,
                )
            )

        try:
            async with self._use_client() as client:
                for start in range(0, len(points), batch_size):
                    await client.upsert(
                        collection_name=self._collection_name,
                        points=points[start : start + batch_size],
                        wait=True,
                    )
        except Exception as exc:
            raise VectorStoreError(f"Failed upserting Qdrant points: {exc}") from exc

        return len(points)

    async def update_document_scope(
        self,
        *,
        document_id: UUID,
        access_scope: str,
        project_id: UUID | None,
        is_confidential: bool,
        document_title: str | None = None,
    ) -> None:
        """Synchronize access_scope, project_id, confidentiality, and title payload in Qdrant."""
        if not self._enabled:
            return
        payload: dict[str, Any] = {
            "access_scope": access_scope,
            "project_id": str(project_id) if project_id else None,
            "is_confidential": is_confidential,
        }
        if document_title is not None:
            payload["document_title"] = document_title

        try:
            async with self._use_client() as client:
                if not await client.collection_exists(self._collection_name):
                    return
                await client.set_payload(
                    collection_name=self._collection_name,
                    payload=payload,
                    points=_document_filter(document_id),
                    wait=True,
                )
        except Exception as exc:
            raise VectorStoreError(f"Failed updating Qdrant payload scope: {exc}") from exc

    async def search_dense(
        self,
        *,
        user_id: UUID,
        query_vector: Sequence[float],
        project_id: UUID | None = None,
        source_type: str | None = None,
        include_confidential: bool = True,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        limit: int = 20,
    ) -> list[VectorHit]:
        """Execute user-isolated cosine similarity search with metadata & temporal filters."""
        if not self._enabled or not query_vector:
            return []

        must_conditions: list[models.Condition] = [
            models.FieldCondition(
                key="user_id",
                match=models.MatchValue(value=str(user_id)),
            )
        ]
        if project_id is not None:
            must_conditions.append(
                models.FieldCondition(
                    key="project_id",
                    match=models.MatchValue(value=str(project_id)),
                )
            )
        if source_type:
            must_conditions.append(
                models.FieldCondition(
                    key="source_type",
                    match=models.MatchValue(value=source_type),
                )
            )
        if date_from is not None or date_to is not None:
            gte_ts = (
                (date_from.replace(tzinfo=UTC) if date_from.tzinfo is None else date_from)
                .astimezone(UTC)
                .timestamp()
                if date_from is not None
                else None
            )
            lte_ts = (
                (date_to.replace(tzinfo=UTC) if date_to.tzinfo is None else date_to)
                .astimezone(UTC)
                .timestamp()
                if date_to is not None
                else None
            )
            must_conditions.append(
                models.FieldCondition(
                    key="created_at_ts",
                    range=models.Range(gte=gte_ts, lte=lte_ts),
                )
            )

        must_not_conditions: list[models.Condition] = []
        if not include_confidential:
            must_not_conditions.append(
                models.FieldCondition(
                    key="access_scope",
                    match=models.MatchValue(value="confidential"),
                )
            )

        query_filter = models.Filter(
            must=must_conditions,
            must_not=must_not_conditions or None,
        )

        try:
            async with self._use_client() as client:
                if not await client.collection_exists(self._collection_name):
                    return []
                response = await client.query_points(
                    collection_name=self._collection_name,
                    query=[float(v) for v in query_vector],
                    query_filter=query_filter,
                    limit=limit,
                    with_payload=True,
                )
        except Exception as exc:
            raise VectorStoreError(f"Qdrant semantic search failed: {exc}") from exc

        hits: list[VectorHit] = []
        for point in response.points:
            payload = point.payload or {}
            chunk_id = _parse_optional_uuid(payload.get("chunk_id") or str(point.id))
            document_id = _parse_optional_uuid(payload.get("document_id"))
            if chunk_id is None or document_id is None:
                continue
            hits.append(
                VectorHit(
                    chunk_id=chunk_id,
                    document_id=document_id,
                    document_version_id=_parse_optional_uuid(payload.get("document_version_id")),
                    document_title=str(payload.get("document_title") or "Untitled"),
                    source_type=str(payload.get("source_type") or "txt"),
                    project_id=_parse_optional_uuid(payload.get("project_id")),
                    section=(
                        str(payload["section"]) if payload.get("section") is not None else None
                    ),
                    page_start=(
                        int(payload["page_start"])
                        if payload.get("page_start") is not None
                        else None
                    ),
                    page_end=(
                        int(payload["page_end"]) if payload.get("page_end") is not None else None
                    ),
                    content=str(payload.get("content") or ""),
                    is_confidential=bool(payload.get("is_confidential", False)),
                    current_version=int(payload.get("current_version") or 1),
                    score=float(point.score),
                )
            )
        return hits


def build_vector_store(settings: Settings) -> QdrantVectorStore:
    """Create configured QdrantVectorStore instance from application settings."""
    api_key = settings.qdrant_api_key.get_secret_value() if settings.qdrant_api_key else None
    return QdrantVectorStore(
        url=settings.qdrant_url,
        collection_name=settings.qdrant_collection_name,
        api_key=api_key,
        enabled=settings.qdrant_enabled,
        timeout_seconds=settings.qdrant_timeout_seconds,
    )
