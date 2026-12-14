"""Repository for Project persistence and document-count aggregations."""

from uuid import UUID

from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.document import Document
from app.models.project import Project


class ProjectRepository:
    """Data-access operations for user-owned projects."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_id_for_user(self, *, project_id: UUID, user_id: UUID) -> Project | None:
        """Fetch a project owned by the given user."""
        stmt = select(Project).where(Project.id == project_id, Project.user_id == user_id)
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_slug_for_user(self, *, slug: str, user_id: UUID) -> Project | None:
        """Fetch a project by slug within a user's workspace."""
        stmt = select(Project).where(Project.slug == slug, Project.user_id == user_id)
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def count_active_documents(self, *, project_id: UUID, user_id: UUID) -> int:
        """Count non-deleted documents linked to a project."""
        stmt = (
            select(func.count())
            .select_from(Document)
            .where(
                Document.project_id == project_id,
                Document.user_id == user_id,
                Document.deleted_at.is_(None),
            )
        )
        result = await self._session.execute(stmt)
        return int(result.scalar_one())

    async def list_for_user(
        self,
        *,
        user_id: UUID,
        status: str | None = None,
    ) -> list[tuple[Project, int]]:
        """List projects for a user along with non-deleted document counts."""
        doc_join_condition = and_(
            Document.project_id == Project.id,
            Document.deleted_at.is_(None),
        )
        stmt = (
            select(Project, func.count(Document.id))
            .outerjoin(Document, doc_join_condition)
            .where(Project.user_id == user_id)
            .group_by(Project.id)
            .order_by(Project.created_at.desc())
        )
        if status is not None:
            stmt = stmt.where(Project.status == status)

        result = await self._session.execute(stmt)
        return [(row[0], int(row[1])) for row in result.all()]

    async def create(
        self,
        *,
        user_id: UUID,
        name: str,
        slug: str,
        description: str | None,
    ) -> Project:
        """Persist a new Project row."""
        project = Project(
            user_id=user_id,
            name=name,
            slug=slug,
            description=description,
            status="active",
        )
        self._session.add(project)
        await self._session.flush()
        await self._session.refresh(project)
        return project

    async def delete(self, project: Project) -> None:
        """Remove a project row (linked documents become unassigned via SET NULL)."""
        await self._session.delete(project)
        await self._session.flush()
