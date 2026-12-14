"""Audit trail endpoints (/api/v1/audit)."""

from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.database import get_db_session
from app.core.exceptions import AuthorizationError
from app.models.user import User
from app.schemas.audit import AuditLogListResponse, AuditLogResponse
from app.services.audit_service import AuditService

router = APIRouter(prefix="/audit", tags=["audit"])


@router.get("", response_model=AuditLogListResponse)
async def list_audit_logs(
    user_id: UUID | None = Query(default=None),
    action: str | None = Query(default=None),
    resource_type: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> AuditLogListResponse:
    """List audit logs scoped by caller role (admins view all; members view own)."""
    effective_user_id: UUID | None
    if current_user.role == "admin":
        effective_user_id = user_id
    else:
        if user_id is not None and user_id != current_user.id:
            raise AuthorizationError("Members may only query their own audit logs.")
        effective_user_id = current_user.id

    service = AuditService(session)
    items, total = await service.list_events(
        user_id=effective_user_id,
        action=action,
        resource_type=resource_type,
        limit=limit,
        offset=offset,
    )
    return AuditLogListResponse(
        items=[AuditLogResponse.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )
