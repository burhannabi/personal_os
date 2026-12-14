"""Repositories for ProposedAction and TaskItem persistence."""

from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.action import ProposedAction, TaskItem


class ActionRepository:
    """Data-access operations for HITL ProposedActions scoped by user ownership."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_id_for_user(
        self,
        *,
        action_id: UUID,
        user_id: UUID,
    ) -> ProposedAction | None:
        """Fetch an action owned by user_id."""
        stmt = select(ProposedAction).where(
            ProposedAction.id == action_id,
            ProposedAction.user_id == user_id,
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_user(
        self,
        *,
        user_id: UUID,
        status: str | None = None,
        action_type: str | None = None,
        project_id: UUID | None = None,
        run_id: UUID | None = None,
        limit: int = 30,
        offset: int = 0,
    ) -> tuple[list[ProposedAction], int]:
        """Return filtered paginated actions and total count for user_id."""
        base = select(ProposedAction).where(ProposedAction.user_id == user_id)
        if status:
            base = base.where(ProposedAction.status == status)
        if action_type:
            base = base.where(ProposedAction.action_type == action_type)
        if project_id is not None:
            base = base.where(ProposedAction.project_id == project_id)
        if run_id is not None:
            base = base.where(ProposedAction.run_id == run_id)

        total = int(
            (
                await self._session.execute(select(func.count()).select_from(base.subquery()))
            ).scalar_one()
        )
        stmt = base.order_by(ProposedAction.created_at.desc()).limit(limit).offset(offset)
        items = list((await self._session.execute(stmt)).scalars().all())
        return items, total

    async def add(self, action: ProposedAction) -> ProposedAction:
        """Persist a new ProposedAction."""
        self._session.add(action)
        await self._session.flush()
        return action


class TaskRepository:
    """Data-access operations for Workspace TaskItems scoped by user ownership."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_id_for_user(
        self,
        *,
        task_id: UUID,
        user_id: UUID,
    ) -> TaskItem | None:
        """Fetch a task owned by user_id."""
        stmt = select(TaskItem).where(TaskItem.id == task_id, TaskItem.user_id == user_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_user(
        self,
        *,
        user_id: UUID,
        status: str | None = None,
        project_id: UUID | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[TaskItem], int]:
        """Return filtered paginated tasks and total count for user_id."""
        base = select(TaskItem).where(TaskItem.user_id == user_id)
        if status:
            base = base.where(TaskItem.status == status)
        if project_id is not None:
            base = base.where(TaskItem.project_id == project_id)

        total = int(
            (
                await self._session.execute(select(func.count()).select_from(base.subquery()))
            ).scalar_one()
        )
        stmt = base.order_by(TaskItem.created_at.desc()).limit(limit).offset(offset)
        items = list((await self._session.execute(stmt)).scalars().all())
        return items, total

    async def add(self, task: TaskItem) -> TaskItem:
        """Persist a new TaskItem."""
        self._session.add(task)
        await self._session.flush()
        return task

    async def delete(self, task: TaskItem) -> None:
        """Delete a TaskItem owned by user."""
        await self._session.delete(task)
