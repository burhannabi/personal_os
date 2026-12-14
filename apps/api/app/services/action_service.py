"""Business logic for HITL Action Proposals, Execution, and Workspace Tasks."""

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.ai.ollama_client import OllamaClient
from app.core.config import Settings, get_settings
from app.core.exceptions import ConflictError, NotFoundError
from app.ingestion.indexer import drain_outbox
from app.ingestion.vector_store import QdrantMemoryStore, QdrantVectorStore
from app.models.action import ProposedAction, TaskItem
from app.repositories.action_repository import ActionRepository, TaskRepository
from app.repositories.conversation_repository import ConversationRepository
from app.repositories.project_repository import ProjectRepository
from app.schemas.action import (
    ActionCreateRequest,
    ActionStatus,
    ActionType,
    PermissionTier,
    TaskCreateRequest,
    TaskPriority,
    TaskUpdateRequest,
)
from app.schemas.memory import MemoryCreateRequest, MemoryType
from app.services.audit_service import AuditService
from app.services.memory_service import MemoryService

_TASK_PRIORITIES: frozenset[str] = frozenset({"low", "medium", "high"})
_MEMORY_TYPES: frozenset[str] = frozenset({"episodic", "semantic", "procedural", "project"})


def _safe_priority(raw: Any) -> TaskPriority:
    val = str(raw or "medium").lower().strip()
    if val == "high":
        return "high"
    if val == "low":
        return "low"
    return "medium"


def _safe_memory_type(raw: Any) -> MemoryType:
    val = str(raw or "semantic").lower().strip()
    if val == "episodic":
        return "episodic"
    if val == "procedural":
        return "procedural"
    if val == "project":
        return "project"
    return "semantic"


class ActionService:
    """Manages HITL proposed actions, LangGraph resume synchronization, and execution."""

    def __init__(
        self,
        session: AsyncSession,
        settings: Settings | None = None,
        *,
        session_factory: async_sessionmaker[AsyncSession] | None = None,
        ollama_client: OllamaClient | None = None,
        vector_store: QdrantVectorStore | None = None,
        memory_store: QdrantMemoryStore | None = None,
    ) -> None:
        self._session = session
        self._settings = settings or get_settings()
        self._session_factory = session_factory
        self._ollama_client = ollama_client
        self._vector_store = vector_store
        self._memory_store = memory_store
        self._repo = ActionRepository(session)
        self._tasks = TaskRepository(session)
        self._projects = ProjectRepository(session)
        self._audit = AuditService(session)

    async def list_actions(
        self,
        *,
        user_id: UUID,
        status: ActionStatus | None = None,
        action_type: ActionType | None = None,
        project_id: UUID | None = None,
        run_id: UUID | None = None,
        limit: int = 30,
        offset: int = 0,
    ) -> tuple[list[ProposedAction], int]:
        """List proposed/executed/rejected actions owned by user_id."""
        return await self._repo.list_for_user(
            user_id=user_id,
            status=status,
            action_type=action_type,
            project_id=project_id,
            run_id=run_id,
            limit=limit,
            offset=offset,
        )

    async def propose_action(
        self,
        *,
        user_id: UUID,
        title: str,
        action_type: ActionType,
        permission_tier: PermissionTier = "write",
        target_tool: str = "internal.tasks",
        payload: dict[str, Any] | None = None,
        rationale: str = "",
        project_id: UUID | None = None,
        conversation_id: UUID | None = None,
        run_id: UUID | None = None,
    ) -> ProposedAction:
        """Persist a new HITL pending action and log audit trail."""
        if project_id is not None:
            project = await self._projects.get_by_id_for_user(
                project_id=project_id,
                user_id=user_id,
            )
            if project is None:
                raise NotFoundError("Project not found.")

        action = ProposedAction(
            user_id=user_id,
            project_id=project_id,
            conversation_id=conversation_id,
            run_id=run_id,
            title=title.strip()[:512],
            action_type=action_type,
            permission_tier=permission_tier,
            status="pending",
            target_tool=target_tool.strip()[:128],
            payload_json=dict(payload or {}),
            rationale=rationale.strip(),
        )
        await self._repo.add(action)
        await self._audit.record_event(
            user_id=user_id,
            action="action.proposed",
            resource_type="action",
            resource_id=str(action.id),
            details={
                "action_type": action.action_type,
                "permission_tier": action.permission_tier,
                "target_tool": action.target_tool,
                "run_id": str(run_id) if run_id else None,
            },
        )
        return action

    async def create_manual_action(
        self,
        *,
        user_id: UUID,
        payload: ActionCreateRequest,
    ) -> ProposedAction:
        """Create a pending action explicitly via REST API."""
        return await self.propose_action(
            user_id=user_id,
            title=payload.title,
            action_type=payload.action_type,
            permission_tier=payload.permission_tier,
            target_tool=payload.target_tool,
            payload=payload.payload,
            rationale=payload.rationale,
            project_id=payload.project_id,
        )

    async def execute_approved_action(
        self,
        *,
        action: ProposedAction,
    ) -> tuple[dict[str, Any], TaskItem | None]:
        """Execute an approved action's safe internal write or prepared draft."""
        payload = dict(action.payload_json or {})
        created_task: TaskItem | None = None
        needs_outbox_drain = False
        result: dict[str, Any]

        if action.action_type == "create_task":
            task_title = str(payload.get("title") or action.title).strip()[:512]
            task_desc = str(payload.get("description") or action.rationale or "").strip()
            task = TaskItem(
                user_id=action.user_id,
                project_id=action.project_id,
                source_action_id=action.id,
                title=task_title,
                description=task_desc,
                status="todo",
                priority=_safe_priority(payload.get("priority")),
            )
            await self._tasks.add(task)
            created_task = task
            result = {
                "executed": True,
                "created_task_id": str(task.id),
                "task_title": task.title,
                "priority": task.priority,
            }
        elif action.action_type == "create_memory":
            mem_service = MemoryService(
                self._session,
                self._settings,
                ollama_client=self._ollama_client,
                vector_store=self._vector_store,
                memory_store=self._memory_store,
            )
            memory = await mem_service.create_manual_memory(
                user_id=action.user_id,
                payload=MemoryCreateRequest(
                    memory_type=_safe_memory_type(payload.get("memory_type")),
                    subject=str(payload.get("subject") or "User")[:255],
                    predicate=str(payload.get("predicate") or "recorded_decision")[:255],
                    object=str(payload.get("object") or action.title)[:500],
                    content=str(payload.get("content") or action.title)[:2000],
                    project_id=action.project_id,
                    evidence_location="Approved HITL Action",
                    excerpt=action.rationale or action.title,
                ),
            )
            needs_outbox_drain = True
            result = {
                "executed": True,
                "created_memory_id": str(memory.id),
                "content": memory.content,
            }
        else:
            # Prepare-tier drafts (GitHub issue, email draft, project note) capture structured
            # ready-to-dispatch output cleanly prior to external MCP write execution (Phase 6).
            result = {
                "executed": True,
                "prepared_artifact": {
                    "action_type": action.action_type,
                    "target_tool": action.target_tool,
                    "title": action.title,
                    "payload": payload,
                },
            }

        action.status = "executed"
        action.execution_result_json = {
            **result,
            "_drain_outbox": needs_outbox_drain,
        }
        return result, created_task

    async def approve_action(
        self,
        *,
        user_id: UUID,
        action_id: UUID,
        note: str | None = None,
    ) -> tuple[ProposedAction, TaskItem | None, str | None]:
        """Approve a pending action, resume any checkpointed LangGraph run, and execute it."""
        action = await self._repo.get_by_id_for_user(action_id=action_id, user_id=user_id)
        if action is None:
            raise NotFoundError("Action not found.")
        if action.status != "pending":
            raise ConflictError(f"Action has already been decided ({action.status}).")

        cleaned_note = note.strip() if note else None
        action.decision_note = cleaned_note
        action.decided_at = datetime.now(UTC)

        resumed_run_status: str | None = None
        if action.run_id is not None and self._session_factory is not None:
            from app.agents.orchestrator import resume_run_checkpoint

            resumed_run_status = await resume_run_checkpoint(
                run_id=action.run_id,
                decision="approved",
                note=cleaned_note,
                session_factory=self._session_factory,
            )

        result, created_task = await self.execute_approved_action(action=action)
        drain_needed = bool(result.pop("_drain_outbox", False))
        action.execution_result_json = result

        if action.run_id is not None:
            conv_repo = ConversationRepository(self._session)
            run = await conv_repo.get_run_for_user(run_id=action.run_id, user_id=user_id)
            if run is not None and run.status == "awaiting_approval":
                run.status = "completed"
                run.completed_at = datetime.now(UTC)
                resumed_run_status = "completed"

        await self._audit.record_event(
            user_id=user_id,
            action="action.approved",
            resource_type="action",
            resource_id=str(action.id),
            details={"decision_note": cleaned_note, "action_type": action.action_type},
        )
        await self._audit.record_event(
            user_id=user_id,
            action="action.executed",
            resource_type="action",
            resource_id=str(action.id),
            details={"result": result},
        )
        await self._session.commit()
        await self._session.refresh(action)
        if created_task is not None:
            await self._session.refresh(created_task)
        if drain_needed and self._session_factory is not None:
            await drain_outbox(
                session_factory=self._session_factory,
                settings=self._settings,
                ollama_client=self._ollama_client,
                vector_store=self._vector_store,
                memory_store=self._memory_store,
            )
        return action, created_task, resumed_run_status

    async def reject_action(
        self,
        *,
        user_id: UUID,
        action_id: UUID,
        note: str | None = None,
    ) -> tuple[ProposedAction, str | None]:
        """Reject a pending action and resume the checkpointed workflow to closed state."""
        action = await self._repo.get_by_id_for_user(action_id=action_id, user_id=user_id)
        if action is None:
            raise NotFoundError("Action not found.")
        if action.status != "pending":
            raise ConflictError(f"Action has already been decided ({action.status}).")

        cleaned_note = note.strip() if note else None
        action.status = "rejected"
        action.decision_note = cleaned_note
        action.decided_at = datetime.now(UTC)

        resumed_run_status: str | None = None
        if action.run_id is not None and self._session_factory is not None:
            from app.agents.orchestrator import resume_run_checkpoint

            resumed_run_status = await resume_run_checkpoint(
                run_id=action.run_id,
                decision="rejected",
                note=cleaned_note,
                session_factory=self._session_factory,
            )
            conv_repo = ConversationRepository(self._session)
            run = await conv_repo.get_run_for_user(run_id=action.run_id, user_id=user_id)
            if run is not None and run.status == "awaiting_approval":
                run.status = "completed"
                run.completed_at = datetime.now(UTC)
                resumed_run_status = "completed"

        await self._audit.record_event(
            user_id=user_id,
            action="action.rejected",
            resource_type="action",
            resource_id=str(action.id),
            details={"decision_note": cleaned_note, "action_type": action.action_type},
        )
        await self._session.commit()
        await self._session.refresh(action)
        return action, resumed_run_status


class TaskService:
    """Manages workspace tasks created manually or by approved AI actions."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._repo = TaskRepository(session)
        self._projects = ProjectRepository(session)
        self._audit = AuditService(session)

    async def list_tasks(
        self,
        *,
        user_id: UUID,
        status: str | None = None,
        project_id: UUID | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[TaskItem], int]:
        """List tasks scoped to user_id."""
        return await self._repo.list_for_user(
            user_id=user_id,
            status=status,
            project_id=project_id,
            limit=limit,
            offset=offset,
        )

    async def create_task(self, *, user_id: UUID, payload: TaskCreateRequest) -> TaskItem:
        """Create a workspace task."""
        if payload.project_id is not None:
            project = await self._projects.get_by_id_for_user(
                project_id=payload.project_id,
                user_id=user_id,
            )
            if project is None:
                raise NotFoundError("Project not found.")

        task = TaskItem(
            user_id=user_id,
            project_id=payload.project_id,
            title=payload.title,
            description=payload.description.strip(),
            status="todo",
            priority=payload.priority,
            due_date=payload.due_date,
        )
        await self._repo.add(task)
        await self._audit.record_event(
            user_id=user_id,
            action="task.create",
            resource_type="task",
            resource_id=str(task.id),
            details={"title": task.title, "priority": task.priority},
        )
        await self._session.commit()
        await self._session.refresh(task)
        return task

    async def update_task(
        self,
        *,
        user_id: UUID,
        task_id: UUID,
        payload: TaskUpdateRequest,
    ) -> TaskItem:
        """Update task fields or status cleanly."""
        task = await self._repo.get_by_id_for_user(task_id=task_id, user_id=user_id)
        if task is None:
            raise NotFoundError("Task not found.")

        if payload.project_id is not None:
            project = await self._projects.get_by_id_for_user(
                project_id=payload.project_id,
                user_id=user_id,
            )
            if project is None:
                raise NotFoundError("Project not found.")
            task.project_id = payload.project_id

        if payload.title is not None:
            task.title = payload.title.strip()
        if payload.description is not None:
            task.description = payload.description.strip()
        if payload.status is not None:
            task.status = payload.status
        if payload.priority is not None:
            task.priority = payload.priority
        if payload.due_date is not None:
            task.due_date = payload.due_date

        await self._audit.record_event(
            user_id=user_id,
            action="task.update",
            resource_type="task",
            resource_id=str(task.id),
            details={"status": task.status, "priority": task.priority},
        )
        await self._session.commit()
        await self._session.refresh(task)
        return task

    async def delete_task(self, *, user_id: UUID, task_id: UUID) -> None:
        """Delete a workspace task owned by user_id."""
        task = await self._repo.get_by_id_for_user(task_id=task_id, user_id=user_id)
        if task is None:
            raise NotFoundError("Task not found.")

        await self._audit.record_event(
            user_id=user_id,
            action="task.delete",
            resource_type="task",
            resource_id=str(task.id),
            details={"title": task.title},
        )
        await self._repo.delete(task)
        await self._session.commit()
