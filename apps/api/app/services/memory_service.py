"""Structured Long-Term Memory business logic, extraction, conflict supersession & purge."""

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.ai.ollama_client import OllamaClient, build_ollama_client
from app.core.config import Settings
from app.core.exceptions import ConflictError, NotFoundError
from app.ingestion.indexer import drain_outbox
from app.ingestion.vector_store import QdrantMemoryStore, QdrantVectorStore
from app.memory.extractor import (
    ExtractedCandidate,
    extract_memory_candidates,
    normalize_predicate,
)
from app.models.memory import Memory
from app.models.user import User
from app.repositories.memory_repository import MemoryRepository
from app.repositories.outbox_repository import OutboxRepository
from app.repositories.project_repository import ProjectRepository
from app.schemas.memory import (
    MemoryCreateRequest,
    MemoryEvidenceResponse,
    MemoryExportResponse,
    MemoryExtractRequest,
    MemoryExtractResponse,
    MemoryListResponse,
    MemoryMergeRequest,
    MemoryResponse,
    MemorySettingsResponse,
    MemoryUpdateRequest,
)
from app.services.audit_service import AuditService
from app.services.run_stream_broker import RunStreamBroker


def _to_memory_response(mem: Memory) -> MemoryResponse:
    evidence_items = [MemoryEvidenceResponse.model_validate(ev) for ev in (mem.evidence or [])]
    return MemoryResponse(
        id=mem.id,
        user_id=mem.user_id,
        project_id=mem.project_id,
        memory_type=mem.memory_type,
        subject=mem.subject,
        predicate=mem.predicate,
        object=mem.object,
        content=mem.content,
        confidence=mem.confidence,
        status=mem.status,
        source_type=mem.source_type,
        valid_from=mem.valid_from,
        valid_until=mem.valid_until,
        superseded_by=mem.superseded_by,
        consolidated_from_json=mem.consolidated_from_json,
        is_confidential=mem.is_confidential,
        retention_policy=mem.retention_policy,
        last_verified_at=mem.last_verified_at,
        created_at=mem.created_at,
        updated_at=mem.updated_at,
        evidence=evidence_items,
    )


class MemoryService:
    """Service managing memory lifecycle, extraction, conflict supersession, and outbox sync."""

    def __init__(
        self,
        session: AsyncSession,
        settings: Settings,
        *,
        ollama_client: OllamaClient | None = None,
        vector_store: QdrantVectorStore | None = None,
        memory_store: QdrantMemoryStore | None = None,
    ) -> None:
        self._session = session
        self._settings = settings
        self._repo = MemoryRepository(session)
        self._projects = ProjectRepository(session)
        self._outbox = OutboxRepository(session)
        self._audit = AuditService(session)
        self._ollama_client = ollama_client
        self._vector_store = vector_store
        self._memory_store = memory_store

    def _schedule_outbox_drain(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession] | None,
        broker: RunStreamBroker | None,
    ) -> None:
        if session_factory is None or broker is None:
            return

        async def _run_drain() -> None:
            await drain_outbox(
                session_factory=session_factory,
                settings=self._settings,
                lock=broker.outbox_lock,
                ollama_client=self._ollama_client,
                vector_store=self._vector_store,
                memory_store=self._memory_store,
            )

        broker.spawn(_run_drain())

    async def _verify_project(self, *, project_id: UUID | None, user_id: UUID) -> None:
        if project_id is None:
            return
        project = await self._projects.get_by_id_for_user(project_id=project_id, user_id=user_id)
        if project is None:
            raise NotFoundError("Target project was not found.")

    async def ingest_candidates(
        self,
        *,
        user_id: UUID,
        candidates: list[ExtractedCandidate],
        project_id: UUID | None = None,
        source_type: str = "conversation",
        document_id: UUID | None = None,
        chunk_id: UUID | None = None,
        message_id: UUID | None = None,
        evidence_location: str | None = None,
        excerpt: str | None = None,
        force_status: str | None = None,
    ) -> tuple[list[Memory], int, int, int]:
        """Resolve duplicates and conflicts for candidate memories in the active SQL transaction."""
        now = datetime.now(UTC)
        touched_ids: list[UUID] = []
        created_count = 0
        updated_count = 0
        superseded_count = 0

        for cand in candidates:
            norm_pred = normalize_predicate(cand.predicate)
            conflicts = await self._repo.find_active_conflicts(
                user_id=user_id,
                project_id=project_id,
                subject=cand.subject,
                predicate=norm_pred,
            )

            exact_match = next(
                (m for m in conflicts if m.object.strip().lower() == cand.object.strip().lower()),
                None,
            )
            if exact_match is not None:
                exact_match.confidence = round(max(exact_match.confidence, cand.confidence), 2)
                exact_match.last_verified_at = now
                await self._repo.add_evidence(
                    memory_id=exact_match.id,
                    document_id=document_id,
                    chunk_id=chunk_id,
                    message_id=message_id,
                    evidence_location=evidence_location,
                    excerpt=excerpt[:1500] if excerpt else None,
                )
                await self._outbox.enqueue(
                    aggregate_type="memory",
                    aggregate_id=str(exact_match.id),
                    event_type="memory.upserted",
                    payload={"memory_id": str(exact_match.id), "user_id": str(user_id)},
                )
                touched_ids.append(exact_match.id)
                updated_count += 1
                continue

            status = force_status or (
                "active"
                if cand.confidence >= self._settings.memory_auto_approve_threshold
                else "pending"
            )
            new_mem = await self._repo.create_memory(
                user_id=user_id,
                project_id=project_id,
                memory_type=cand.memory_type,
                subject=cand.subject,
                predicate=norm_pred,
                object_value=cand.object,
                content=cand.content,
                confidence=cand.confidence,
                status=status,
                source_type=source_type,
                valid_from=now,
            )
            await self._repo.add_evidence(
                memory_id=new_mem.id,
                document_id=document_id,
                chunk_id=chunk_id,
                message_id=message_id,
                evidence_location=evidence_location,
                excerpt=excerpt[:1500] if excerpt else None,
            )
            await self._outbox.enqueue(
                aggregate_type="memory",
                aggregate_id=str(new_mem.id),
                event_type="memory.upserted",
                payload={"memory_id": str(new_mem.id), "user_id": str(user_id)},
            )
            created_count += 1
            touched_ids.append(new_mem.id)

            if status == "active" and conflicts:
                for old_mem in conflicts:
                    old_mem.status = "superseded"
                    old_mem.valid_until = now
                    old_mem.superseded_by = new_mem.id
                    await self._outbox.enqueue(
                        aggregate_type="memory",
                        aggregate_id=str(old_mem.id),
                        event_type="memory.superseded",
                        payload={
                            "memory_id": str(old_mem.id),
                            "superseded_by": str(new_mem.id),
                        },
                    )
                    superseded_count += 1
                await self._audit.record_event(
                    user_id=user_id,
                    action="memory.supersede",
                    resource_type="memory",
                    resource_id=str(new_mem.id),
                    details={
                        "superseded_ids": [str(m.id) for m in conflicts],
                        "predicate": norm_pred,
                    },
                )

        if not touched_ids:
            return [], 0, 0, 0

        await self._session.flush()
        loaded = await self._repo.get_many_by_ids_for_user(memory_ids=touched_ids, user_id=user_id)
        return loaded, created_count, updated_count, superseded_count

    async def list_memories(
        self,
        *,
        user_id: UUID,
        memory_type: str | None = None,
        status: str | None = None,
        project_id: UUID | None = None,
        include_confidential: bool = True,
        query_text: str | None = None,
        valid_at: datetime | None = None,
        limit: int = 30,
        offset: int = 0,
    ) -> MemoryListResponse:
        """List filtered structured memories with evidence provenance."""
        rows, total = await self._repo.list_for_user(
            user_id=user_id,
            memory_type=memory_type,
            status=status,
            project_id=project_id,
            include_confidential=include_confidential,
            query_text=query_text,
            valid_at=valid_at,
            limit=limit,
            offset=offset,
        )
        return MemoryListResponse(
            items=[_to_memory_response(m) for m in rows],
            total=total,
            limit=limit,
            offset=offset,
        )

    async def create_manual_memory(
        self,
        *,
        user_id: UUID,
        payload: MemoryCreateRequest,
        session_factory: async_sessionmaker[AsyncSession] | None = None,
        broker: RunStreamBroker | None = None,
    ) -> MemoryResponse:
        """Store an explicit user-entered memory and resolve any active predicate conflict."""
        await self._verify_project(project_id=payload.project_id, user_id=user_id)
        norm_pred = normalize_predicate(payload.predicate)
        text = (
            payload.content.strip()
            if payload.content and payload.content.strip()
            else (f"{payload.subject} {norm_pred.replace('_', ' ')} {payload.object}.")
        )
        candidate = ExtractedCandidate(
            memory_type=payload.memory_type,
            subject=payload.subject,
            predicate=norm_pred,
            object=payload.object,
            content=text,
            confidence=payload.confidence,
        )
        items, _, _, _ = await self.ingest_candidates(
            user_id=user_id,
            candidates=[candidate],
            project_id=payload.project_id,
            source_type="manual",
            evidence_location=payload.evidence_location or "Manual entry",
            excerpt=payload.excerpt or text,
            force_status="active",
        )
        target = items[0]
        if payload.is_confidential:
            target.is_confidential = True
        target.retention_policy = payload.retention_policy
        await self._audit.record_event(
            user_id=user_id,
            action="memory.create",
            resource_type="memory",
            resource_id=str(target.id),
            details={"memory_type": target.memory_type, "is_confidential": target.is_confidential},
        )
        await self._session.commit()
        reloaded = await self._repo.get_by_id_for_user(memory_id=target.id, user_id=user_id)
        self._schedule_outbox_drain(session_factory=session_factory, broker=broker)
        return _to_memory_response(reloaded or target)

    async def extract_from_text(
        self,
        *,
        user_id: UUID,
        payload: MemoryExtractRequest,
        session_factory: async_sessionmaker[AsyncSession] | None = None,
        broker: RunStreamBroker | None = None,
    ) -> MemoryExtractResponse:
        """Extract structured memory candidates from raw text and store cleanly."""
        await self._verify_project(project_id=payload.project_id, user_id=user_id)
        effective_ollama = self._ollama_client or build_ollama_client(self._settings)
        candidates = await extract_memory_candidates(
            text=payload.text,
            has_project=payload.project_id is not None,
            use_llm=self._settings.memory_llm_extraction_enabled and self._settings.ollama_enabled,
            ollama_client=effective_ollama,
        )
        items, created, updated, superseded = await self.ingest_candidates(
            user_id=user_id,
            candidates=candidates,
            project_id=payload.project_id,
            source_type=payload.source_type,
            document_id=payload.document_id,
            chunk_id=payload.chunk_id,
            message_id=payload.message_id,
            evidence_location=payload.evidence_location,
            excerpt=payload.text,
        )
        if items:
            await self._audit.record_event(
                user_id=user_id,
                action="memory.extract",
                resource_type="memory",
                resource_id=str(items[0].id),
                details={
                    "created": created,
                    "updated": updated,
                    "superseded": superseded,
                },
            )
            await self._session.commit()
            self._schedule_outbox_drain(session_factory=session_factory, broker=broker)
        return MemoryExtractResponse(
            created_count=created,
            updated_count=updated,
            superseded_count=superseded,
            items=[_to_memory_response(m) for m in items],
        )

    async def update_memory(
        self,
        *,
        memory_id: UUID,
        user_id: UUID,
        payload: MemoryUpdateRequest,
        session_factory: async_sessionmaker[AsyncSession] | None = None,
        broker: RunStreamBroker | None = None,
    ) -> MemoryResponse:
        """Edit, approve, disable, archive, or update privacy controls on a memory."""
        mem = await self._repo.get_by_id_for_user(memory_id=memory_id, user_id=user_id)
        if mem is None:
            raise NotFoundError("Memory not found.")

        fields = payload.model_fields_set
        if "project_id" in fields:
            await self._verify_project(project_id=payload.project_id, user_id=user_id)
            mem.project_id = payload.project_id
        if "memory_type" in fields and payload.memory_type is not None:
            mem.memory_type = payload.memory_type
        if "subject" in fields and payload.subject is not None:
            mem.subject = payload.subject.strip()
        if "predicate" in fields and payload.predicate is not None:
            mem.predicate = normalize_predicate(payload.predicate)
        if "object" in fields and payload.object is not None:
            mem.object = payload.object.strip()
        if "content" in fields and payload.content is not None:
            mem.content = payload.content.strip()
        if "status" in fields and payload.status is not None:
            mem.status = payload.status
            if payload.status == "active" and mem.last_verified_at is None:
                mem.last_verified_at = datetime.now(UTC)
        if "is_confidential" in fields and payload.is_confidential is not None:
            mem.is_confidential = payload.is_confidential
        if "retention_policy" in fields and payload.retention_policy is not None:
            mem.retention_policy = payload.retention_policy
        if payload.mark_verified:
            mem.last_verified_at = datetime.now(UTC)

        await self._outbox.enqueue(
            aggregate_type="memory",
            aggregate_id=str(mem.id),
            event_type="memory.status_updated",
            payload={"memory_id": str(mem.id), "status": mem.status},
        )
        await self._audit.record_event(
            user_id=user_id,
            action="memory.update",
            resource_type="memory",
            resource_id=str(mem.id),
            details={"status": mem.status, "is_confidential": mem.is_confidential},
        )
        await self._session.commit()
        reloaded = await self._repo.get_by_id_for_user(memory_id=mem.id, user_id=user_id)
        self._schedule_outbox_drain(session_factory=session_factory, broker=broker)
        return _to_memory_response(reloaded or mem)

    async def merge_memories(
        self,
        *,
        user_id: UUID,
        payload: MemoryMergeRequest,
        session_factory: async_sessionmaker[AsyncSession] | None = None,
        broker: RunStreamBroker | None = None,
    ) -> MemoryResponse:
        """Consolidate multiple memories into one canonical item preserving all evidence."""
        unique_ids = list(dict.fromkeys(payload.memory_ids))
        if len(unique_ids) < 2:
            raise ConflictError("Select at least two distinct memories to merge.")
        sources = await self._repo.get_many_by_ids_for_user(memory_ids=unique_ids, user_id=user_id)
        if len(sources) != len(unique_ids):
            raise NotFoundError("One or more memories to merge were not found.")

        primary = sources[-1]
        merged_content = (
            payload.merged_content.strip()
            if payload.merged_content
            else " ".join(dict.fromkeys(m.content for m in sources))
        )
        merged_type = payload.memory_type or primary.memory_type
        max_conf = round(max(m.confidence for m in sources), 2)
        now = datetime.now(UTC)

        consolidated = await self._repo.create_memory(
            user_id=user_id,
            project_id=primary.project_id,
            memory_type=merged_type,
            subject=primary.subject,
            predicate=primary.predicate,
            object_value=primary.object,
            content=merged_content,
            confidence=max_conf,
            status="active",
            source_type="consolidated",
            valid_from=now,
            is_confidential=any(m.is_confidential for m in sources),
            retention_policy=primary.retention_policy,
            consolidated_from_json=[str(m.id) for m in sources],
        )

        seen_evidence: set[tuple[str | None, str | None, str | None]] = set()
        for src in sources:
            for ev in src.evidence:
                sig = (
                    str(ev.message_id) if ev.message_id else None,
                    str(ev.document_id) if ev.document_id else None,
                    ev.excerpt,
                )
                if sig in seen_evidence:
                    continue
                seen_evidence.add(sig)
                await self._repo.add_evidence(
                    memory_id=consolidated.id,
                    source_id=ev.source_id,
                    document_id=ev.document_id,
                    chunk_id=ev.chunk_id,
                    message_id=ev.message_id,
                    evidence_location=ev.evidence_location,
                    excerpt=ev.excerpt,
                )
            src.status = "archived"
            src.valid_until = now
            src.superseded_by = consolidated.id
            await self._outbox.enqueue(
                aggregate_type="memory",
                aggregate_id=str(src.id),
                event_type="memory.status_updated",
                payload={"memory_id": str(src.id), "status": "archived"},
            )

        await self._outbox.enqueue(
            aggregate_type="memory",
            aggregate_id=str(consolidated.id),
            event_type="memory.upserted",
            payload={"memory_id": str(consolidated.id), "user_id": str(user_id)},
        )
        await self._audit.record_event(
            user_id=user_id,
            action="memory.merge",
            resource_type="memory",
            resource_id=str(consolidated.id),
            details={"merged_ids": [str(m.id) for m in sources]},
        )
        await self._session.commit()
        reloaded = await self._repo.get_by_id_for_user(memory_id=consolidated.id, user_id=user_id)
        self._schedule_outbox_drain(session_factory=session_factory, broker=broker)
        return _to_memory_response(reloaded or consolidated)

    async def export_memories(self, *, user_id: UUID) -> MemoryExportResponse:
        """Export all user-owned memories and provenance evidence in structured JSON."""
        rows, _ = await self._repo.list_for_user(
            user_id=user_id,
            include_confidential=True,
            limit=500,
            offset=0,
        )
        await self._audit.record_event(
            user_id=user_id,
            action="memory.export",
            resource_type="memory",
            details={"exported_count": len(rows)},
        )
        await self._session.commit()
        return MemoryExportResponse(
            exported_at=datetime.now(UTC),
            total=len(rows),
            memories=[_to_memory_response(m) for m in rows],
        )

    async def delete_memory(
        self,
        *,
        memory_id: UUID,
        user_id: UUID,
        session_factory: async_sessionmaker[AsyncSession] | None = None,
        broker: RunStreamBroker | None = None,
    ) -> None:
        """Delete a single memory and emit cascading Qdrant vector purge via outbox."""
        mem = await self._repo.get_by_id_for_user(memory_id=memory_id, user_id=user_id)
        if mem is None:
            raise NotFoundError("Memory not found.")

        await self._repo.delete_memory(mem)
        await self._outbox.enqueue(
            aggregate_type="memory",
            aggregate_id=str(memory_id),
            event_type="memory.deleted",
            payload={"memory_id": str(memory_id), "user_id": str(user_id)},
        )
        await self._audit.record_event(
            user_id=user_id,
            action="memory.delete",
            resource_type="memory",
            resource_id=str(memory_id),
        )
        await self._session.commit()
        self._schedule_outbox_drain(session_factory=session_factory, broker=broker)

    async def purge_all_memories(
        self,
        *,
        user_id: UUID,
        session_factory: async_sessionmaker[AsyncSession] | None = None,
        broker: RunStreamBroker | None = None,
    ) -> int:
        """Delete all memories owned by user_id and enqueue full vector store purge."""
        deleted_count = await self._repo.delete_all_for_user(user_id=user_id)
        await self._outbox.enqueue(
            aggregate_type="memory",
            aggregate_id=str(user_id),
            event_type="memory.purge_all",
            payload={"user_id": str(user_id)},
        )
        await self._audit.record_event(
            user_id=user_id,
            action="memory.purge_all",
            resource_type="memory",
            resource_id=str(user_id),
            details={"deleted_count": deleted_count},
        )
        await self._session.commit()
        self._schedule_outbox_drain(session_factory=session_factory, broker=broker)
        return deleted_count

    async def get_settings(self, *, user: User) -> MemorySettingsResponse:
        """Return user automatic memory extraction preference."""
        return MemorySettingsResponse(auto_memory_extraction=user.auto_memory_extraction)

    async def update_settings(
        self,
        *,
        user_id: UUID,
        auto_memory_extraction: bool,
    ) -> MemorySettingsResponse:
        """Toggle automatic memory extraction preference cleanly in PostgreSQL."""
        stmt = select(User).where(User.id == user_id)
        db_user = (await self._session.execute(stmt)).scalar_one_or_none()
        if db_user is None:
            raise NotFoundError("User not found.")
        db_user.auto_memory_extraction = auto_memory_extraction
        await self._audit.record_event(
            user_id=user_id,
            action="memory.settings_update",
            resource_type="user",
            resource_id=str(user_id),
            details={"auto_memory_extraction": auto_memory_extraction},
        )
        await self._session.commit()
        return MemorySettingsResponse(auto_memory_extraction=db_user.auto_memory_extraction)
