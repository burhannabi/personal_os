"""Projects API endpoints (/api/v1/projects)."""

from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.database import get_db_session
from app.models.user import User
from app.schemas.project import (
    ProjectCreateRequest,
    ProjectListResponse,
    ProjectResponse,
    ProjectUpdateRequest,
)
from app.services.project_service import ProjectService

router = APIRouter(prefix="/projects", tags=["projects"])


@router.post("", response_model=ProjectResponse, status_code=status.HTTP_201_CREATED)
async def create_project(
    payload: ProjectCreateRequest,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> ProjectResponse:
    """Create a project workspace."""
    service = ProjectService(session)
    return await service.create_project(user_id=current_user.id, payload=payload)


@router.get("", response_model=ProjectListResponse)
async def list_projects(
    status_filter: Literal["active", "archived"] | None = Query(default=None, alias="status"),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> ProjectListResponse:
    """List user-owned projects."""
    service = ProjectService(session)
    return await service.list_projects(user_id=current_user.id, status=status_filter)


@router.get("/{project_id}", response_model=ProjectResponse)
async def get_project(
    project_id: UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> ProjectResponse:
    """Retrieve a single project by ID."""
    service = ProjectService(session)
    return await service.get_project(project_id=project_id, user_id=current_user.id)


@router.patch("/{project_id}", response_model=ProjectResponse)
async def update_project(
    project_id: UUID,
    payload: ProjectUpdateRequest,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> ProjectResponse:
    """Update a project's name, description, or status."""
    service = ProjectService(session)
    return await service.update_project(
        project_id=project_id,
        user_id=current_user.id,
        payload=payload,
    )


@router.delete("/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_project(
    project_id: UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> Response:
    """Delete a project (documents remain in the library unassigned)."""
    service = ProjectService(session)
    await service.delete_project(project_id=project_id, user_id=current_user.id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
