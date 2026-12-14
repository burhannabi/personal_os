"""Repository for Document and DocumentVersion persistence."""

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.document import Document, DocumentVersion


class DocumentRepository:
    """Data-access operations for user-owned documents and versions."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create_document(
        self,
        *,
        document_id: UUID,
        user_id: UUID,
        project_id: UUID | None,
        title: str,
        source_type: str,
        content_hash: str,
        storage_uri: str,
        file_size_bytes: int,
        mime_type: str,
        is_confidential: bool,
    ) -> Document:
        """Create a Document and its initial DocumentVersion(version=1)."""
        document = Document(
            id=document_id,
            user_id=user_id,
            project_id=project_id,
            title=title,
            source_type=source_type,
            content_hash=content_hash,
            storage_uri=storage_uri,
            file_size_bytes=file_size_bytes,
            mime_type=mime_type,
            index_status="uploaded",
            is_confidential=is_confidential,
        )
        initial_version = DocumentVersion(
            document_id=document_id,
            version=1,
            content_hash=content_hash,
            is_current=True,
        )
        self._session.add(document)
        self._session.add(initial_version)
        await self._session.flush()
        await self._session.refresh(document)
        return document

    async def find_duplicate_by_hash(
        self,
        *,
        user_id: UUID,
        project_id: UUID | None,
        content_hash: str,
    ) -> Document | None:
        """Find a non-deleted document with matching content_hash in the same project scope."""
        project_filter = (
            Document.project_id.is_(None)
            if project_id is None
            else Document.project_id == project_id
        )
        stmt = select(Document).where(
            Document.user_id == user_id,
            project_filter,
            Document.content_hash == content_hash,
            Document.deleted_at.is_(None),
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_id_for_user(
        self,
        *,
        document_id: UUID,
        user_id: UUID,
        include_deleted: bool = False,
    ) -> Document | None:
        """Fetch a user-owned document eagerly loading its versions."""
        stmt = (
            select(Document)
            .options(selectinload(Document.versions))
            .execution_options(populate_existing=True)
            .where(Document.id == document_id, Document.user_id == user_id)
        )
        if not include_deleted:
            stmt = stmt.where(Document.deleted_at.is_(None))
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_for_user(
        self,
        *,
        user_id: UUID,
        project_id: UUID | None = None,
        source_type: str | None = None,
        index_status: str | None = None,
        query_text: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[tuple[Document, int]], int]:
        """List non-deleted user documents with current version numbers."""
        filters = [
            Document.user_id == user_id,
            Document.deleted_at.is_(None),
        ]
        if project_id is not None:
            filters.append(Document.project_id == project_id)
        if source_type is not None:
            filters.append(Document.source_type == source_type)
        if index_status is not None:
            filters.append(Document.index_status == index_status)
        if query_text:
            filters.append(Document.title.ilike(f"%{query_text.strip()}%"))

        count_stmt = select(func.count()).select_from(Document).where(*filters)
        total_result = await self._session.execute(count_stmt)
        total = int(total_result.scalar_one())

        version_subq = (
            select(
                DocumentVersion.document_id,
                func.coalesce(func.max(DocumentVersion.version), 1).label("max_version"),
            )
            .group_by(DocumentVersion.document_id)
            .subquery()
        )
        items_stmt = (
            select(Document, func.coalesce(version_subq.c.max_version, 1))
            .outerjoin(version_subq, Document.id == version_subq.c.document_id)
            .where(*filters)
            .order_by(Document.updated_at.desc(), Document.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        items_result = await self._session.execute(items_stmt)
        items = [(row[0], int(row[1])) for row in items_result.all()]
        return items, total

    async def add_new_version(
        self,
        *,
        document: Document,
        content_hash: str,
        storage_uri: str,
        file_size_bytes: int,
        mime_type: str,
        source_type: str,
    ) -> DocumentVersion:
        """Mark older versions non-current and record the next version snapshot."""
        max_ver_stmt = select(func.coalesce(func.max(DocumentVersion.version), 0)).where(
            DocumentVersion.document_id == document.id
        )
        max_ver_res = await self._session.execute(max_ver_stmt)
        next_version = int(max_ver_res.scalar_one()) + 1

        await self._session.execute(
            update(DocumentVersion)
            .where(DocumentVersion.document_id == document.id)
            .values(is_current=False)
        )

        new_ver = DocumentVersion(
            document_id=document.id,
            version=next_version,
            content_hash=content_hash,
            is_current=True,
        )
        self._session.add(new_ver)

        document.content_hash = content_hash
        document.storage_uri = storage_uri
        document.file_size_bytes = file_size_bytes
        document.mime_type = mime_type
        document.source_type = source_type
        document.index_status = "uploaded"
        document.updated_at = datetime.now(UTC)

        await self._session.flush()
        await self._session.refresh(new_ver)
        return new_ver

    async def soft_delete(self, document: Document) -> None:
        """Mark document as deleted in PostgreSQL while preserving audit/outbox lineage."""
        document.deleted_at = datetime.now(UTC)
        document.index_status = "deleted"
        await self._session.flush()
