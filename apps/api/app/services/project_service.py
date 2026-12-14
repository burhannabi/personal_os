"""Business logic for project workspace management."""

import re
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.models.project import Project
from app.repositories.project_repository import ProjectRepository
from app.schemas.project import (
    ProjectCreateRequest,
    ProjectListResponse,
    ProjectResponse,
    ProjectUpdateRequest,
)
from app.services.audit_service import AuditService


def _slugify(name: str) -> str:
    """Convert an arbitrary project title into a URL-safe slug."""
    slug = re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")
    if not slug:
        raise ValidationError("Unable to derive a valid slug from the project name.")
    return slug[:128].strip("-")


def _to_response(project: Project, document_count: int) -> ProjectResponse:
    return ProjectResponse(
        id=project.id,
        user_id=project.user_id,
        name=project.name,
        slug=project.slug,
        description=project.description,
        status=project.status,
        document_count=document_count,
        created_at=project.created_at,
        updated_at=project.updated_at,
    )


class ProjectService:
    """Service enforcing ownership, slug uniqueness, and audit logging on projects."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._projects = ProjectRepository(session)
        self._audit = AuditService(session)

    async def create_project(
        self,
        *,
        user_id: UUID,
        payload: ProjectCreateRequest,
    ) -> ProjectResponse:
        """Create a project owned by user_id."""
        slug = payload.slug or _slugify(payload.name)
        existing = await self._projects.get_by_slug_for_user(slug=slug, user_id=user_id)
        if existing is not None:
            raise ConflictError(f"A project with slug '{slug}' already exists.")

        project = await self._projects.create(
            user_id=user_id,
            name=payload.name,
            slug=slug,
            description=payload.description,
        )
        await self._audit.record_event(
            user_id=user_id,
            action="project.create",
            resource_type="project",
            resource_id=str(project.id),
            details={"slug": project.slug},
        )
        await self._session.commit()
        return _to_response(project, 0)

    async def list_projects(
        self,
        *,
        user_id: UUID,
        status: str | None = None,
    ) -> ProjectListResponse:
        """List projects owned by user_id with active document counts."""
        rows = await self._projects.list_for_user(user_id=user_id, status=status)
        items = [_to_response(project, count) for project, count in rows]
        return ProjectListResponse(items=items, total=len(items))

    async def get_project(self, *, project_id: UUID, user_id: UUID) -> ProjectResponse:
        """Fetch a single user-owned project."""
        project = await self._projects.get_by_id_for_user(project_id=project_id, user_id=user_id)
        if project is None:
            raise NotFoundError("Project not found.")
        count = await self._projects.count_active_documents(project_id=project.id, user_id=user_id)
        return _to_response(project, count)

    async def update_project(
        self,
        *,
        project_id: UUID,
        user_id: UUID,
        payload: ProjectUpdateRequest,
    ) -> ProjectResponse:
        """Update project attributes after verifying ownership."""
        project = await self._projects.get_by_id_for_user(project_id=project_id, user_id=user_id)
        if project is None:
            raise NotFoundError("Project not found.")

        fields = payload.model_fields_set
        if "name" in fields and payload.name is not None:
            project.name = payload.name
        if "description" in fields:
            project.description = payload.description
        if "status" in fields and payload.status is not None:
            project.status = payload.status

        await self._audit.record_event(
            user_id=user_id,
            action="project.update",
            resource_type="project",
            resource_id=str(project.id),
            details={"updated_fields": sorted(fields)},
        )
        await self._session.commit()
        await self._session.refresh(project)
        count = await self._projects.count_active_documents(project_id=project.id, user_id=user_id)
        return _to_response(project, count)

    async def delete_project(self, *, project_id: UUID, user_id: UUID) -> None:
        """Delete a user-owned project; linked documents become unassigned."""
        project = await self._projects.get_by_id_for_user(project_id=project_id, user_id=user_id)
        if project is None:
            raise NotFoundError("Project not found.")

        slug = project.slug
        await self._projects.delete(project)
        await self._audit.record_event(
            user_id=user_id,
            action="project.delete",
            resource_type="project",
            resource_id=str(project_id),
            details={"slug": slug},
        )
        await self._session.commit()
