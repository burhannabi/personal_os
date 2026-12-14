"""Pydantic schemas for HITL Proposed Actions and Workspace Tasks."""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

ActionType = Literal[
    "create_task",
    "create_memory",
    "draft_github_issue",
    "draft_email",
    "project_note",
]
ActionStatus = Literal["pending", "approved", "rejected", "executed"]
PermissionTier = Literal["prepare", "write"]
TaskStatus = Literal["todo", "in_progress", "done"]
TaskPriority = Literal["low", "medium", "high"]


class ActionCreateRequest(BaseModel):
    """Payload to propose a structured action awaiting human approval."""

    title: str = Field(min_length=1, max_length=512)
    action_type: ActionType = "create_task"
    permission_tier: PermissionTier = "write"
    target_tool: str = Field(default="internal.tasks", min_length=1, max_length=128)
    project_id: UUID | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    rationale: str = Field(default="", max_length=2000)

    @field_validator("title")
    @classmethod
    def strip_title(cls, value: str) -> str:
        """Trim title and reject blank strings."""
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Action title cannot be blank.")
        return cleaned


class ActionDecisionRequest(BaseModel):
    """Optional reviewer comment when approving or rejecting an action."""

    note: str | None = Field(default=None, max_length=1000)


class ActionResponse(BaseModel):
    """Serialized HITL action proposal with execution metadata."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    user_id: UUID
    project_id: UUID | None
    conversation_id: UUID | None
    run_id: UUID | None
    title: str
    action_type: ActionType
    permission_tier: PermissionTier
    status: ActionStatus
    target_tool: str
    payload_json: dict[str, Any]
    rationale: str
    decision_note: str | None
    execution_result_json: dict[str, Any] | None
    decided_at: datetime | None
    created_at: datetime
    updated_at: datetime


class ActionListResponse(BaseModel):
    """Paginated list of user-owned actions."""

    items: list[ActionResponse]
    total: int
    limit: int
    offset: int


class TaskCreateRequest(BaseModel):
    """Payload to manually create a workspace task."""

    title: str = Field(min_length=1, max_length=512)
    description: str = Field(default="", max_length=4000)
    project_id: UUID | None = None
    priority: TaskPriority = "medium"
    due_date: datetime | None = None

    @field_validator("title")
    @classmethod
    def strip_title(cls, value: str) -> str:
        """Trim title and reject blank strings."""
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Task title cannot be blank.")
        return cleaned


class TaskUpdateRequest(BaseModel):
    """Partial update payload for a workspace task."""

    title: str | None = Field(default=None, min_length=1, max_length=512)
    description: str | None = Field(default=None, max_length=4000)
    status: TaskStatus | None = None
    priority: TaskPriority | None = None
    project_id: UUID | None = None
    due_date: datetime | None = None


class TaskResponse(BaseModel):
    """Serialized workspace task entity."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    user_id: UUID
    project_id: UUID | None
    source_action_id: UUID | None
    title: str
    description: str
    status: TaskStatus
    priority: TaskPriority
    due_date: datetime | None
    created_at: datetime
    updated_at: datetime


class TaskListResponse(BaseModel):
    """Paginated list of user-owned tasks."""

    items: list[TaskResponse]
    total: int
    limit: int
    offset: int


class ActionDecisionResponse(BaseModel):
    """Response returned after approving or rejecting a proposed action."""

    action: ActionResponse
    created_task: TaskResponse | None = None
    resumed_run_status: str | None = None
