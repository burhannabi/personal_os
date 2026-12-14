"""Background outbox worker indexing documents into PostgreSQL FTS and Qdrant vectors."""

import asyncio
from uuid import UUID

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.ai.ollama_client import OllamaClient, OllamaError, build_ollama_client
from app.core.config import Settings
from app.ingestion.chunker import chunk_document
from app.ingestion.parsers import DocumentParseError, parse_file
from app.ingestion.vector_store import (
    QdrantMemoryStore,
    QdrantVectorStore,
    VectorStoreError,
    build_memory_vector_store,
    build_vector_store,
    format_chunk_for_embedding,
    format_memory_for_embedding,
)
from app.models.document import Chunk, Document, DocumentVersion
from app.models.memory import Memory
from app.models.outbox import OutboxEvent
from app.repositories.chunk_repository import ChunkRepository
from app.repositories.outbox_repository import OutboxRepository
from app.services.audit_service import AuditService
from app.services.storage_service import LocalStorageService


async def _get_document_for_event(
    session: AsyncSession,
    document_id: UUID,
) -> Document | None:
    stmt = select(Document).where(Document.id == document_id)
    return (await session.execute(stmt)).scalar_one_or_none()


async def _get_current_version(
    session: AsyncSession,
    document_id: UUID,
) -> DocumentVersion | None:
    stmt = (
        select(DocumentVersion)
        .where(DocumentVersion.document_id == document_id, DocumentVersion.is_current.is_(True))
        .order_by(DocumentVersion.version.desc())
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def _sync_vectors_for_document(
    *,
    doc: Document,
    current_ver: DocumentVersion,
    access_scope: str,
    chunks: list[Chunk],
    settings: Settings,
    ollama_client: OllamaClient,
    vector_store: QdrantVectorStore,
) -> tuple[str, int, str | None]:
    """Embed chunks via local Ollama and upsert into Qdrant with graceful offline fallback."""
    logger = structlog.get_logger(__name__)
    if not settings.qdrant_enabled:
        return "disabled", 0, None

    if not chunks:
        try:
            await vector_store.delete_document_vectors(doc.id)
        except VectorStoreError as exc:
            logger.warning("qdrant_cleanup_failed", document_id=str(doc.id), error=str(exc))
            return "degraded", 0, str(exc)[:200]
        return "skipped", 0, None

    if not settings.ollama_enabled:
        return "disabled", 0, None

    embed_inputs = [
        format_chunk_for_embedding(
            document_title=doc.title,
            section=chunk.section,
            content=chunk.content,
        )
        for chunk in chunks
    ]
    try:
        vectors = await ollama_client.embed_texts(embed_inputs)
        upserted = await vector_store.upsert_document_chunks(
            document_id=doc.id,
            document_version_id=current_ver.id,
            user_id=doc.user_id,
            project_id=doc.project_id,
            document_title=doc.title,
            source_type=doc.source_type,
            access_scope=access_scope,
            is_confidential=doc.is_confidential,
            current_version=current_ver.version,
            document_created_at=doc.created_at,
            chunks=chunks,
            vectors=vectors,
        )
        return "indexed", upserted, None
    except (OllamaError, VectorStoreError) as exc:
        logger.warning(
            "vector_indexing_degraded",
            document_id=str(doc.id),
            error=str(exc),
        )
        return "degraded", 0, str(exc)[:200]


async def _handle_document_index(
    *,
    session: AsyncSession,
    settings: Settings,
    event: OutboxEvent,
    ollama_client: OllamaClient,
    vector_store: QdrantVectorStore,
) -> None:
    logger = structlog.get_logger(__name__)
    doc_id = UUID(event.aggregate_id)
    doc = await _get_document_for_event(session, doc_id)
    if doc is None or doc.deleted_at is not None:
        return

    current_ver = await _get_current_version(session, doc.id)
    if current_ver is None:
        return

    doc.index_status = "processing"
    await session.flush()

    storage = LocalStorageService(settings.upload_dir, settings.max_upload_bytes)
    file_path = storage.resolve_safe_path(doc.storage_uri)
    parsed = await asyncio.to_thread(parse_file, file_path, doc.source_type)

    candidates = chunk_document(
        parsed,
        document_id=doc.id,
        document_version_id=current_ver.id,
        source_type=doc.source_type,
        project_id=doc.project_id,
    )

    chunk_repo = ChunkRepository(session)
    access_scope = "confidential" if doc.is_confidential else "private"
    created_chunks = await chunk_repo.replace_document_chunks(
        document_id=doc.id,
        document_version_id=current_ver.id,
        access_scope=access_scope,
        candidates=candidates,
    )

    vector_status, vector_count, vector_error = await _sync_vectors_for_document(
        doc=doc,
        current_ver=current_ver,
        access_scope=access_scope,
        chunks=created_chunks,
        settings=settings,
        ollama_client=ollama_client,
        vector_store=vector_store,
    )

    doc.index_status = "indexed"
    audit_details: dict[str, object] = {
        "version": current_ver.version,
        "chunk_count": len(created_chunks),
        "vector_status": vector_status,
        "vector_count": vector_count,
        "ocr_recommended": bool(parsed.metadata.get("ocr_recommended")),
    }
    if vector_error:
        audit_details["vector_error"] = vector_error

    audit = AuditService(session)
    await audit.record_event(
        user_id=doc.user_id,
        action="document.indexed",
        resource_type="document",
        resource_id=str(doc.id),
        actor_type="worker",
        details=audit_details,
    )
    logger.info(
        "document_indexed",
        document_id=str(doc.id),
        version=current_ver.version,
        chunk_count=len(created_chunks),
        vector_status=vector_status,
        vector_count=vector_count,
    )


async def _handle_memory_event(
    *,
    session: AsyncSession,
    settings: Settings,
    event: OutboxEvent,
    ollama_client: OllamaClient,
    memory_store: QdrantMemoryStore,
) -> None:
    logger = structlog.get_logger(__name__)
    target_id = UUID(event.aggregate_id)

    if event.event_type == "memory.purge_all":
        if settings.qdrant_enabled:
            await memory_store.delete_all_user_memories(target_id)
        return

    if event.event_type == "memory.deleted":
        if settings.qdrant_enabled:
            await memory_store.delete_memory_vector(target_id)
        return

    if not settings.qdrant_enabled:
        return

    stmt = select(Memory).where(Memory.id == target_id)
    mem = (await session.execute(stmt)).scalar_one_or_none()
    if mem is None or mem.deleted_at is not None or mem.status != "active":
        try:
            await memory_store.delete_memory_vector(target_id)
        except VectorStoreError as exc:
            logger.warning(
                "memory_vector_cleanup_degraded",
                memory_id=str(target_id),
                error=str(exc),
            )
        return

    if not settings.ollama_enabled:
        return

    try:
        vectors = await ollama_client.embed_texts([format_memory_for_embedding(mem)])
        await memory_store.upsert_memory(mem, vectors[0])
    except (OllamaError, VectorStoreError) as exc:
        logger.warning("memory_vector_sync_degraded", memory_id=str(target_id), error=str(exc))


async def _handle_event(
    *,
    session: AsyncSession,
    settings: Settings,
    event: OutboxEvent,
    ollama_client: OllamaClient,
    vector_store: QdrantVectorStore,
    memory_store: QdrantMemoryStore,
) -> None:
    logger = structlog.get_logger(__name__)
    if event.event_type.startswith("memory."):
        await _handle_memory_event(
            session=session,
            settings=settings,
            event=event,
            ollama_client=ollama_client,
            memory_store=memory_store,
        )
        return

    chunk_repo = ChunkRepository(session)
    doc_id = UUID(event.aggregate_id)

    if event.event_type in {"document.uploaded", "document.version_created"}:
        await _handle_document_index(
            session=session,
            settings=settings,
            event=event,
            ollama_client=ollama_client,
            vector_store=vector_store,
        )
    elif event.event_type == "document.metadata_updated":
        doc = await _get_document_for_event(session, doc_id)
        if doc is not None and doc.deleted_at is None:
            access_scope = "confidential" if doc.is_confidential else "private"
            await chunk_repo.update_document_scope(
                document_id=doc.id,
                access_scope=access_scope,
                project_id=doc.project_id,
            )
            if settings.qdrant_enabled:
                try:
                    await vector_store.update_document_scope(
                        document_id=doc.id,
                        access_scope=access_scope,
                        project_id=doc.project_id,
                        is_confidential=doc.is_confidential,
                        document_title=doc.title,
                    )
                except VectorStoreError as exc:
                    logger.warning(
                        "qdrant_scope_sync_degraded",
                        document_id=str(doc.id),
                        error=str(exc),
                    )
    elif event.event_type == "document.deleted":
        await chunk_repo.delete_document_chunks(document_id=doc_id)
        if settings.qdrant_enabled:
            await vector_store.delete_document_vectors(doc_id)


async def process_outbox_batch(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    batch_size: int = 10,
    ollama_client: OllamaClient | None = None,
    vector_store: QdrantVectorStore | None = None,
    memory_store: QdrantMemoryStore | None = None,
) -> int:
    """Claim and process a batch of due outbox events inside PostgreSQL."""
    logger = structlog.get_logger(__name__)
    effective_ollama = ollama_client or build_ollama_client(settings)
    effective_store = vector_store or build_vector_store(settings)
    effective_memory_store = memory_store or build_memory_vector_store(settings)

    async with session_factory() as session:
        outbox = OutboxRepository(session)
        events = await outbox.claim_due_events(batch_size=batch_size)
        if not events:
            return 0

        for event in events:
            try:
                async with session.begin_nested():
                    await _handle_event(
                        session=session,
                        settings=settings,
                        event=event,
                        ollama_client=effective_ollama,
                        vector_store=effective_store,
                        memory_store=effective_memory_store,
                    )
                await outbox.mark_processed(event)
            except (DocumentParseError, Exception) as exc:
                logger.warning(
                    "outbox_event_failed",
                    event_id=str(event.id),
                    event_type=event.event_type,
                    error=str(exc),
                )
                if event.event_type in {"document.uploaded", "document.version_created"}:
                    doc = await _get_document_for_event(session, UUID(event.aggregate_id))
                    if doc is not None and doc.deleted_at is None:
                        doc.index_status = "failed"
                        await AuditService(session).record_event(
                            user_id=doc.user_id,
                            action="document.index_failed",
                            resource_type="document",
                            resource_id=str(doc.id),
                            actor_type="worker",
                            outcome="failure",
                            details={"error": str(exc)[:300]},
                        )
                await outbox.mark_failed(event)

        await session.commit()

    return len(events)


async def drain_outbox(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    lock: asyncio.Lock | None = None,
    ollama_client: OllamaClient | None = None,
    vector_store: QdrantVectorStore | None = None,
    memory_store: QdrantMemoryStore | None = None,
) -> int:
    """Drain all due outbox events until the queue is empty."""

    async def _drain_loop() -> int:
        total_claimed = 0
        while True:
            claimed = await process_outbox_batch(
                session_factory=session_factory,
                settings=settings,
                batch_size=10,
                ollama_client=ollama_client,
                vector_store=vector_store,
                memory_store=memory_store,
            )
            if claimed == 0:
                break
            total_claimed += claimed
        return total_claimed

    if lock is None:
        return await _drain_loop()

    async with lock:
        return await _drain_loop()
