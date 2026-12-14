"""HITL Proposed Actions REST endpoints (/api/v1/actions)."""

from typing import cast
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.ai.ollama_client import OllamaClient
from app.api.deps import get_app_settings, get_current_user
from app.core.config import Settings
from app.core.database import get_db_session
from app.ingestion.vector_store import QdrantMemoryStore, QdrantVectorStore
from app.models.user import User
from app.schemas.action import (
    ActionCreateRequest,
    ActionDecisionRequest,
    ActionDecisionResponse,
    ActionListResponse,
    ActionResponse,
    ActionStatus,
    ActionType,
    TaskResponse,
)
from app.services.action_service import ActionService

router = APIRouter(prefix="/actions", tags=["actions"])


def _build_action_service(
    session: AsyncSession,
    settings: Settings,
    request: Request,
) -> ActionService:
    return ActionService(
        session,
        settings,
        session_factory=cast(
            async_sessionmaker[AsyncSession] | None,
            getattr(request.app.state, "session_factory", None),
        ),
        ollama_client=cast(OllamaClient | None, getattr(request.app.state, "ollama_client", None)),
        vector_store=cast(
            QdrantVectorStore | None, getattr(request.app.state, "vector_store", None)
        ),
        memory_store=cast(
            QdrantMemoryStore | None, getattr(request.app.state, "memory_store", None)
        ),
    )


@router.get("", response_model=ActionListResponse)
async def list_actions(
    request: Request,
    status_filter: ActionStatus | None = Query(default=None, alias="status"),
    action_type: ActionType | None = Query(default=None),
    project_id: UUID | None = Query(default=None),
    run_id: UUID | None = Query(default=None),
    limit: int = Query(default=30, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> ActionListResponse:
    """List user-owned proposed, executed, and rejected actions."""
    service = _build_action_service(session, settings, request)
    items, total = await service.list_actions(
        user_id=current_user.id,
        status=status_filter,
        action_type=action_type,
        project_id=project_id,
        run_id=run_id,
        limit=limit,
        offset=offset,
    )
    return ActionListResponse(
        items=[ActionResponse.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post("", response_model=ActionResponse, status_code=status.HTTP_201_CREATED)
async def create_action(
    payload: ActionCreateRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> ActionResponse:
    """Create a pending action proposal requiring human approval before execution."""
    service = _build_action_service(session, settings, request)
    action = await service.create_manual_action(user_id=current_user.id, payload=payload)
    await session.commit()
    await session.refresh(action)
    return ActionResponse.model_validate(action)


@router.post("/{action_id}/approve", response_model=ActionDecisionResponse)
async def approve_action(
    action_id: UUID,
    request: Request,
    body: ActionDecisionRequest | None = None,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> ActionDecisionResponse:
    """Approve a pending action, resume checkpointed LangGraph state, and execute write."""
    service = _build_action_service(session, settings, request)
    action, created_task, resumed_status = await service.approve_action(
        user_id=current_user.id,
        action_id=action_id,
        note=body.note if body else None,
    )
    return ActionDecisionResponse(
        action=ActionResponse.model_validate(action),
        created_task=TaskResponse.model_validate(created_task) if created_task else None,
        resumed_run_status=resumed_status,
    )


@router.post("/{action_id}/reject", response_model=ActionDecisionResponse)
async def reject_action(
    action_id: UUID,
    request: Request,
    body: ActionDecisionRequest | None = None,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> ActionDecisionResponse:
    """Reject a pending action and resume checkpointed LangGraph execution cleanly."""
    service = _build_action_service(session, settings, request)
    action, resumed_status = await service.reject_action(
        user_id=current_user.id,
        action_id=action_id,
        note=body.note if body else None,
    )
    return ActionDecisionResponse(
        action=ActionResponse.model_validate(action),
        created_task=None,
        resumed_run_status=resumed_status,
    )
