"""Document management service coordinating storage, versioning, outbox, and audit."""

from pathlib import Path
from uuid import UUID, uuid4

from fastapi import UploadFile
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.ai.ollama_client import OllamaClient
from app.core.config import Settings
from app.core.exceptions import ConflictError, NotFoundError
from app.ingestion.indexer import drain_outbox
from app.ingestion.vector_store import QdrantVectorStore
from app.models.document import Document
from app.repositories.chunk_repository import ChunkRepository
from app.repositories.document_repository import DocumentRepository
from app.repositories.outbox_repository import OutboxRepository
from app.repositories.project_repository import ProjectRepository
from app.schemas.document import (
    DocumentDetailResponse,
    DocumentListResponse,
    DocumentResponse,
    DocumentUpdateRequest,
    DocumentVersionResponse,
)
from app.schemas.search import ChunkListResponse, ChunkResponse
from app.services.audit_service import AuditService
from app.services.run_stream_broker import RunStreamBroker
from app.services.storage_service import LocalStorageService


def _to_summary(doc: Document, current_version: int) -> DocumentResponse:
    return DocumentResponse(
        id=doc.id,
        user_id=doc.user_id,
        project_id=doc.project_id,
        title=doc.title,
        source_type=doc.source_type,
        content_hash=doc.content_hash,
        file_size_bytes=doc.file_size_bytes,
        mime_type=doc.mime_type,
        index_status=doc.index_status,
        is_confidential=doc.is_confidential,
        current_version=current_version,
        created_at=doc.created_at,
        updated_at=doc.updated_at,
    )


def _to_detail(doc: Document) -> DocumentDetailResponse:
    sorted_versions = sorted(doc.versions, key=lambda v: v.version, reverse=True)
    current_version = sorted_versions[0].version if sorted_versions else 1
    return DocumentDetailResponse(
        id=doc.id,
        user_id=doc.user_id,
        project_id=doc.project_id,
        title=doc.title,
        source_type=doc.source_type,
        content_hash=doc.content_hash,
        file_size_bytes=doc.file_size_bytes,
        mime_type=doc.mime_type,
        index_status=doc.index_status,
        is_confidential=doc.is_confidential,
        current_version=current_version,
        created_at=doc.created_at,
        updated_at=doc.updated_at,
        versions=[DocumentVersionResponse.model_validate(v) for v in sorted_versions],
    )


class DocumentService:
    """Service coordinating document ingestion, versioning, previews, and deletion."""

    def __init__(
        self,
        session: AsyncSession,
        settings: Settings,
        *,
        ollama_client: OllamaClient | None = None,
        vector_store: QdrantVectorStore | None = None,
    ) -> None:
        self._session = session
        self._settings = settings
        self._docs = DocumentRepository(session)
        self._chunks = ChunkRepository(session)
        self._projects = ProjectRepository(session)
        self._outbox = OutboxRepository(session)
        self._audit = AuditService(session)
        self._storage = LocalStorageService(settings.upload_dir, settings.max_upload_bytes)
        self._ollama_client = ollama_client
        self._vector_store = vector_store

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
            )

        broker.spawn(_run_drain())

    async def _verify_project_ownership(self, *, project_id: UUID | None, user_id: UUID) -> None:
        if project_id is None:
            return
        project = await self._projects.get_by_id_for_user(project_id=project_id, user_id=user_id)
        if project is None:
            raise NotFoundError("Target project was not found.")

    async def upload_document(
        self,
        *,
        user_id: UUID,
        upload_file: UploadFile,
        project_id: UUID | None = None,
        title: str | None = None,
        is_confidential: bool = False,
        session_factory: async_sessionmaker[AsyncSession] | None = None,
        broker: RunStreamBroker | None = None,
    ) -> DocumentDetailResponse:
        """Store a new document, verify deduplication, and enqueue an outbox event."""
        await self._verify_project_ownership(project_id=project_id, user_id=user_id)

        document_id = uuid4()
        stored = await self._storage.store_upload(
            upload_file=upload_file,
            user_id=user_id,
            document_id=document_id,
            version=1,
        )

        try:
            duplicate = await self._docs.find_duplicate_by_hash(
                user_id=user_id,
                project_id=project_id,
                content_hash=stored.content_hash,
            )
            if duplicate is not None:
                raise ConflictError(
                    "A document with identical content already exists in this scope.",
                    details={"existing_document_id": str(duplicate.id)},
                )

            resolved_title = (title or "").strip() or stored.original_filename
            doc = await self._docs.create_document(
                document_id=document_id,
                user_id=user_id,
                project_id=project_id,
                title=resolved_title,
                source_type=stored.source_type,
                content_hash=stored.content_hash,
                storage_uri=stored.storage_uri,
                file_size_bytes=stored.file_size_bytes,
                mime_type=stored.mime_type,
                is_confidential=is_confidential,
            )
            await self._outbox.enqueue(
                aggregate_type="document",
                aggregate_id=str(doc.id),
                event_type="document.uploaded",
                payload={
                    "document_id": str(doc.id),
                    "user_id": str(user_id),
                    "project_id": str(project_id) if project_id else None,
                    "version": 1,
                    "content_hash": doc.content_hash,
                    "source_type": doc.source_type,
                    "is_confidential": doc.is_confidential,
                },
            )
            await self._audit.record_event(
                user_id=user_id,
                action="document.upload",
                resource_type="document",
                resource_id=str(doc.id),
                details={
                    "title": doc.title,
                    "source_type": doc.source_type,
                    "file_size_bytes": doc.file_size_bytes,
                },
            )
            await self._session.commit()
        except Exception:
            await self._session.rollback()
            self._storage.delete_file(stored.storage_uri)
            raise

        self._schedule_outbox_drain(session_factory=session_factory, broker=broker)

        created = await self._docs.get_by_id_for_user(document_id=document_id, user_id=user_id)
        if created is None:
            raise NotFoundError("Uploaded document could not be reloaded.")
        return _to_detail(created)

    async def upload_new_version(
        self,
        *,
        document_id: UUID,
        user_id: UUID,
        upload_file: UploadFile,
        session_factory: async_sessionmaker[AsyncSession] | None = None,
        broker: RunStreamBroker | None = None,
    ) -> DocumentDetailResponse:
        """Replace current document content with a new immutable version snapshot."""
        doc = await self._docs.get_by_id_for_user(document_id=document_id, user_id=user_id)
        if doc is None:
            raise NotFoundError("Document not found.")

        next_version = max((v.version for v in doc.versions), default=1) + 1
        old_storage_uri = doc.storage_uri
        stored = await self._storage.store_upload(
            upload_file=upload_file,
            user_id=user_id,
            document_id=doc.id,
            version=next_version,
        )

        try:
            if stored.content_hash == doc.content_hash:
                raise ConflictError("Uploaded file matches the current document version.")

            new_ver = await self._docs.add_new_version(
                document=doc,
                content_hash=stored.content_hash,
                storage_uri=stored.storage_uri,
                file_size_bytes=stored.file_size_bytes,
                mime_type=stored.mime_type,
                source_type=stored.source_type,
            )
            await self._outbox.enqueue(
                aggregate_type="document",
                aggregate_id=str(doc.id),
                event_type="document.version_created",
                payload={
                    "document_id": str(doc.id),
                    "user_id": str(user_id),
                    "version": new_ver.version,
                    "content_hash": new_ver.content_hash,
                    "source_type": doc.source_type,
                },
            )
            await self._audit.record_event(
                user_id=user_id,
                action="document.version_create",
                resource_type="document",
                resource_id=str(doc.id),
                details={"version": new_ver.version, "file_size_bytes": stored.file_size_bytes},
            )
            await self._session.commit()
        except Exception:
            await self._session.rollback()
            self._storage.delete_file(stored.storage_uri)
            raise

        if old_storage_uri != stored.storage_uri:
            self._storage.delete_file(old_storage_uri)

        self._schedule_outbox_drain(session_factory=session_factory, broker=broker)

        updated = await self._docs.get_by_id_for_user(document_id=doc.id, user_id=user_id)
        if updated is None:
            raise NotFoundError("Document not found after version update.")
        return _to_detail(updated)

    async def list_documents(
        self,
        *,
        user_id: UUID,
        project_id: UUID | None = None,
        source_type: str | None = None,
        index_status: str | None = None,
        query_text: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> DocumentListResponse:
        """List non-deleted documents owned by user_id."""
        rows, total = await self._docs.list_for_user(
            user_id=user_id,
            project_id=project_id,
            source_type=source_type,
            index_status=index_status,
            query_text=query_text,
            limit=limit,
            offset=offset,
        )
        return DocumentListResponse(
            items=[_to_summary(doc, ver) for doc, ver in rows],
            total=total,
            limit=limit,
            offset=offset,
        )

    async def get_document(self, *, document_id: UUID, user_id: UUID) -> DocumentDetailResponse:
        """Retrieve a document and its version history."""
        doc = await self._docs.get_by_id_for_user(document_id=document_id, user_id=user_id)
        if doc is None:
            raise NotFoundError("Document not found.")
        return _to_detail(doc)

    async def update_document(
        self,
        *,
        document_id: UUID,
        user_id: UUID,
        payload: DocumentUpdateRequest,
        session_factory: async_sessionmaker[AsyncSession] | None = None,
        broker: RunStreamBroker | None = None,
    ) -> DocumentDetailResponse:
        """Update title, project assignment, or confidentiality flag."""
        doc = await self._docs.get_by_id_for_user(document_id=document_id, user_id=user_id)
        if doc is None:
            raise NotFoundError("Document not found.")

        fields = payload.model_fields_set
        if "project_id" in fields:
            await self._verify_project_ownership(project_id=payload.project_id, user_id=user_id)
            doc.project_id = payload.project_id
        if "title" in fields and payload.title is not None:
            doc.title = payload.title
        if "is_confidential" in fields and payload.is_confidential is not None:
            doc.is_confidential = payload.is_confidential

        if "is_confidential" in fields or "project_id" in fields:
            await self._outbox.enqueue(
                aggregate_type="document",
                aggregate_id=str(doc.id),
                event_type="document.metadata_updated",
                payload={
                    "document_id": str(doc.id),
                    "user_id": str(user_id),
                    "project_id": str(doc.project_id) if doc.project_id else None,
                    "is_confidential": doc.is_confidential,
                },
            )

        await self._audit.record_event(
            user_id=user_id,
            action="document.update",
            resource_type="document",
            resource_id=str(doc.id),
            details={"updated_fields": sorted(fields)},
        )
        await self._session.commit()
        if "is_confidential" in fields or "project_id" in fields:
            self._schedule_outbox_drain(session_factory=session_factory, broker=broker)

        refreshed = await self._docs.get_by_id_for_user(document_id=doc.id, user_id=user_id)
        if refreshed is None:
            raise NotFoundError("Document not found.")
        return _to_detail(refreshed)

    async def get_document_content_file(
        self,
        *,
        document_id: UUID,
        user_id: UUID,
    ) -> tuple[Document, Path]:
        """Verify ownership and resolve safe disk path for content preview/download."""
        doc = await self._docs.get_by_id_for_user(document_id=document_id, user_id=user_id)
        if doc is None:
            raise NotFoundError("Document not found.")
        safe_path = self._storage.resolve_safe_path(doc.storage_uri)
        return doc, safe_path

    async def delete_document(
        self,
        *,
        document_id: UUID,
        user_id: UUID,
        session_factory: async_sessionmaker[AsyncSession] | None = None,
        broker: RunStreamBroker | None = None,
    ) -> None:
        """Soft-delete document, emit outbox deletion event, audit, and remove local blob."""
        doc = await self._docs.get_by_id_for_user(document_id=document_id, user_id=user_id)
        if doc is None:
            raise NotFoundError("Document not found.")

        storage_uri = doc.storage_uri
        title = doc.title
        await self._docs.soft_delete(doc)
        await self._outbox.enqueue(
            aggregate_type="document",
            aggregate_id=str(doc.id),
            event_type="document.deleted",
            payload={
                "document_id": str(doc.id),
                "user_id": str(user_id),
                "content_hash": doc.content_hash,
            },
        )
        await self._audit.record_event(
            user_id=user_id,
            action="document.delete",
            resource_type="document",
            resource_id=str(doc.id),
            details={"title": title},
        )
        await self._session.commit()
        self._storage.delete_file(storage_uri)
        self._schedule_outbox_drain(session_factory=session_factory, broker=broker)

    async def reindex_document(
        self,
        *,
        document_id: UUID,
        user_id: UUID,
        session_factory: async_sessionmaker[AsyncSession] | None = None,
        broker: RunStreamBroker | None = None,
    ) -> DocumentDetailResponse:
        """Re-enqueue document parsing and chunk indexing via the outbox."""
        doc = await self._docs.get_by_id_for_user(document_id=document_id, user_id=user_id)
        if doc is None:
            raise NotFoundError("Document not found.")

        doc.index_status = "uploaded"
        await self._outbox.enqueue(
            aggregate_type="document",
            aggregate_id=str(doc.id),
            event_type="document.uploaded",
            payload={
                "document_id": str(doc.id),
                "user_id": str(user_id),
                "project_id": str(doc.project_id) if doc.project_id else None,
                "content_hash": doc.content_hash,
                "source_type": doc.source_type,
                "reindex": True,
            },
        )
        await self._audit.record_event(
            user_id=user_id,
            action="document.reindex",
            resource_type="document",
            resource_id=str(doc.id),
            details={"title": doc.title},
        )
        await self._session.commit()
        self._schedule_outbox_drain(session_factory=session_factory, broker=broker)

        refreshed = await self._docs.get_by_id_for_user(document_id=doc.id, user_id=user_id)
        if refreshed is None:
            raise NotFoundError("Document not found.")
        return _to_detail(refreshed)

    async def list_document_chunks(
        self,
        *,
        document_id: UUID,
        user_id: UUID,
        limit: int = 50,
        offset: int = 0,
    ) -> ChunkListResponse:
        """List parsed chunks for a user-owned document."""
        doc = await self._docs.get_by_id_for_user(document_id=document_id, user_id=user_id)
        if doc is None:
            raise NotFoundError("Document not found.")
        items, total = await self._chunks.list_for_document(
            document_id=document_id,
            user_id=user_id,
            limit=limit,
            offset=offset,
        )
        return ChunkListResponse(
            items=[ChunkResponse.model_validate(item) for item in items],
            total=total,
            limit=limit,
            offset=offset,
        )
