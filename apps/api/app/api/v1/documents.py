"""Document upload, library, versioning, preview, and deletion endpoints."""

from typing import cast
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Query, Request, Response, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.ai.ollama_client import OllamaClient
from app.api.deps import get_app_settings, get_current_user
from app.core.config import Settings
from app.core.database import get_db_session
from app.ingestion.vector_store import QdrantVectorStore
from app.models.user import User
from app.schemas.document import (
    DocumentDetailResponse,
    DocumentListResponse,
    DocumentUpdateRequest,
)
from app.schemas.search import ChunkListResponse
from app.services.document_service import DocumentService
from app.services.run_stream_broker import RunStreamBroker

router = APIRouter(prefix="/documents", tags=["documents"])


def _build_document_service(
    session: AsyncSession,
    settings: Settings,
    request: Request,
) -> DocumentService:
    return DocumentService(
        session,
        settings,
        ollama_client=cast(OllamaClient | None, getattr(request.app.state, "ollama_client", None)),
        vector_store=cast(
            QdrantVectorStore | None, getattr(request.app.state, "vector_store", None)
        ),
    )


_INLINE_SAFE_MIME_BY_SOURCE: dict[str, tuple[str, bool]] = {
    "txt": ("text/plain; charset=utf-8", True),
    "markdown": ("text/markdown; charset=utf-8", True),
    "csv": ("text/csv; charset=utf-8", True),
    "json": ("application/json; charset=utf-8", True),
    "pdf": ("application/pdf", True),
    # Serve HTML as plain text download to prevent script execution under API origin.
    "html": ("text/plain; charset=utf-8", False),
}


@router.post("/upload", response_model=DocumentDetailResponse, status_code=status.HTTP_201_CREATED)
async def upload_document(
    request: Request,
    file: UploadFile = File(...),
    project_id: UUID | None = Form(default=None),
    title: str | None = Form(default=None),
    is_confidential: bool = Form(default=False),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> DocumentDetailResponse:
    """Upload a local document into the authenticated user's knowledge library."""
    session_factory: async_sessionmaker[AsyncSession] = request.app.state.session_factory
    broker: RunStreamBroker = request.app.state.run_broker
    service = _build_document_service(session, settings, request)
    return await service.upload_document(
        user_id=current_user.id,
        upload_file=file,
        project_id=project_id,
        title=title,
        is_confidential=is_confidential,
        session_factory=session_factory,
        broker=broker,
    )


@router.post(
    "/{document_id}/versions",
    response_model=DocumentDetailResponse,
    status_code=status.HTTP_201_CREATED,
)
async def upload_document_version(
    document_id: UUID,
    request: Request,
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> DocumentDetailResponse:
    """Upload a new revision for an existing document."""
    session_factory: async_sessionmaker[AsyncSession] = request.app.state.session_factory
    broker: RunStreamBroker = request.app.state.run_broker
    service = _build_document_service(session, settings, request)
    return await service.upload_new_version(
        document_id=document_id,
        user_id=current_user.id,
        upload_file=file,
        session_factory=session_factory,
        broker=broker,
    )


@router.get("", response_model=DocumentListResponse)
async def list_documents(
    project_id: UUID | None = Query(default=None),
    source_type: str | None = Query(default=None),
    index_status: str | None = Query(default=None),
    q: str | None = Query(default=None, max_length=200),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> DocumentListResponse:
    """List documents in the authenticated user's library."""
    service = DocumentService(session, settings)
    return await service.list_documents(
        user_id=current_user.id,
        project_id=project_id,
        source_type=source_type,
        index_status=index_status,
        query_text=q,
        limit=limit,
        offset=offset,
    )


@router.get("/{document_id}", response_model=DocumentDetailResponse)
async def get_document(
    document_id: UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> DocumentDetailResponse:
    """Retrieve document metadata and immutable version history."""
    service = DocumentService(session, settings)
    return await service.get_document(document_id=document_id, user_id=current_user.id)


@router.patch("/{document_id}", response_model=DocumentDetailResponse)
async def update_document(
    document_id: UUID,
    payload: DocumentUpdateRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> DocumentDetailResponse:
    """Update document title, project assignment, or confidentiality."""
    session_factory: async_sessionmaker[AsyncSession] = request.app.state.session_factory
    broker: RunStreamBroker = request.app.state.run_broker
    service = _build_document_service(session, settings, request)
    return await service.update_document(
        document_id=document_id,
        user_id=current_user.id,
        payload=payload,
        session_factory=session_factory,
        broker=broker,
    )


@router.post("/{document_id}/reindex", response_model=DocumentDetailResponse)
async def reindex_document(
    document_id: UUID,
    request: Request,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> DocumentDetailResponse:
    """Re-enqueue document parsing and chunk indexing."""
    session_factory: async_sessionmaker[AsyncSession] = request.app.state.session_factory
    broker: RunStreamBroker = request.app.state.run_broker
    service = _build_document_service(session, settings, request)
    return await service.reindex_document(
        document_id=document_id,
        user_id=current_user.id,
        session_factory=session_factory,
        broker=broker,
    )


@router.get("/{document_id}/chunks", response_model=ChunkListResponse)
async def list_document_chunks(
    document_id: UUID,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> ChunkListResponse:
    """List parsed chunks and section/page metadata for a document."""
    service = DocumentService(session, settings)
    return await service.list_document_chunks(
        document_id=document_id,
        user_id=current_user.id,
        limit=limit,
        offset=offset,
    )


@router.get("/{document_id}/content")
async def get_document_content(
    document_id: UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> FileResponse:
    """Stream original uploaded content safely with XSS-hardened MIME headers."""
    service = DocumentService(session, settings)
    doc, safe_path = await service.get_document_content_file(
        document_id=document_id,
        user_id=current_user.id,
    )
    media_type, allow_inline = _INLINE_SAFE_MIME_BY_SOURCE.get(
        doc.source_type,
        (doc.mime_type or "application/octet-stream", False),
    )
    disposition = "inline" if allow_inline else "attachment"
    safe_filename = doc.title.replace('"', "")
    return FileResponse(
        path=safe_path,
        media_type=media_type,
        headers={
            "Content-Disposition": f'{disposition}; filename="{safe_filename}"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(
    document_id: UUID,
    request: Request,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> Response:
    """Soft-delete document and emit transactional outbox purge event."""
    session_factory: async_sessionmaker[AsyncSession] = request.app.state.session_factory
    broker: RunStreamBroker = request.app.state.run_broker
    service = _build_document_service(session, settings, request)
    await service.delete_document(
        document_id=document_id,
        user_id=current_user.id,
        session_factory=session_factory,
        broker=broker,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
