"""Background outbox processor transforming uploaded documents into indexed FTS chunks."""

import asyncio
from uuid import UUID

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.ingestion.chunker import chunk_document
from app.ingestion.parsers import DocumentParseError, parse_file
from app.models.document import Document, DocumentVersion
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


async def _handle_document_index(
    *,
    session: AsyncSession,
    settings: Settings,
    event: OutboxEvent,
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
    await chunk_repo.replace_document_chunks(
        document_id=doc.id,
        document_version_id=current_ver.id,
        access_scope=access_scope,
        candidates=candidates,
    )

    doc.index_status = "indexed"
    audit = AuditService(session)
    await audit.record_event(
        user_id=doc.user_id,
        action="document.indexed",
        resource_type="document",
        resource_id=str(doc.id),
        actor_type="worker",
        details={
            "version": current_ver.version,
            "chunk_count": len(candidates),
            "ocr_recommended": bool(parsed.metadata.get("ocr_recommended")),
        },
    )
    logger.info(
        "document_indexed",
        document_id=str(doc.id),
        version=current_ver.version,
        chunk_count=len(candidates),
    )


async def _handle_event(
    *,
    session: AsyncSession,
    settings: Settings,
    event: OutboxEvent,
) -> None:
    chunk_repo = ChunkRepository(session)
    doc_id = UUID(event.aggregate_id)

    if event.event_type in {"document.uploaded", "document.version_created"}:
        await _handle_document_index(session=session, settings=settings, event=event)
    elif event.event_type == "document.metadata_updated":
        doc = await _get_document_for_event(session, doc_id)
        if doc is not None and doc.deleted_at is None:
            access_scope = "confidential" if doc.is_confidential else "private"
            await chunk_repo.update_document_scope(
                document_id=doc.id,
                access_scope=access_scope,
                project_id=doc.project_id,
            )
    elif event.event_type == "document.deleted":
        await chunk_repo.delete_document_chunks(document_id=doc_id)


async def process_outbox_batch(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    batch_size: int = 10,
) -> int:
    """Claim and process a batch of due outbox events inside PostgreSQL."""
    logger = structlog.get_logger(__name__)
    processed_count = 0

    async with session_factory() as session:
        outbox = OutboxRepository(session)
        events = await outbox.claim_due_events(batch_size=batch_size)
        if not events:
            return 0

        for event in events:
            try:
                async with session.begin_nested():
                    await _handle_event(session=session, settings=settings, event=event)
                await outbox.mark_processed(event)
                processed_count += 1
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
) -> int:
    """Drain all due outbox events until the queue is empty."""

    async def _drain_loop() -> int:
        total_claimed = 0
        while True:
            claimed = await process_outbox_batch(
                session_factory=session_factory,
                settings=settings,
                batch_size=10,
            )
            if claimed == 0:
                break
            total_claimed += claimed
        return total_claimed

    if lock is None:
        return await _drain_loop()

    async with lock:
        return await _drain_loop()
