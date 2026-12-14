"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  CheckCircle2,
  ListTodo,
  Plus,
  ShieldAlert,
  Trash2,
  XCircle,
} from "lucide-react";
import { useState } from "react";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { actionsApi, ApiError, projectsApi, tasksApi } from "@/lib/api-client";
import type {
  ActionStatus,
  ActionType,
  TaskPriority,
  TaskStatus,
} from "@/types/api";

const ACTION_STATUS_VARIANT: Record<ActionStatus, "warning" | "success" | "danger" | "info"> = {
  pending: "warning",
  approved: "info",
  executed: "success",
  rejected: "danger",
};

const TASK_PRIORITY_VARIANT: Record<TaskPriority, "danger" | "warning" | "default"> = {
  high: "danger",
  medium: "warning",
  low: "default",
};

const TASK_STATUS_VARIANT: Record<TaskStatus, "default" | "info" | "success"> = {
  todo: "default",
  in_progress: "info",
  done: "success",
};

export default function ActionsPage() {
  const queryClient = useQueryClient();

  const [actionStatusFilter, setActionStatusFilter] = useState<"" | ActionStatus>("");
  const [taskStatusFilter, setTaskStatusFilter] = useState<"" | TaskStatus>("");
  const [decisionNotes, setDecisionNotes] = useState<Record<string, string>>({});

  const [showNewActionForm, setShowNewActionForm] = useState(false);
  const [showNewTaskForm, setShowNewTaskForm] = useState(false);

  const [actionTitle, setActionTitle] = useState("");
  const [actionType, setActionType] = useState<ActionType>("create_task");
  const [actionProjectId, setActionProjectId] = useState("");
  const [actionRationale, setActionRationale] = useState("");

  const [taskTitle, setTaskTitle] = useState("");
  const [taskDescription, setTaskDescription] = useState("");
  const [taskPriority, setTaskPriority] = useState<TaskPriority>("medium");
  const [taskProjectId, setTaskProjectId] = useState("");

  const [statusBanner, setStatusBanner] = useState<string | null>(null);
  const [errorBanner, setErrorBanner] = useState<string | null>(null);

  const projectsQuery = useQuery({
    queryKey: ["projects", "list"],
    queryFn: () => projectsApi.list(),
  });

  const actionsQuery = useQuery({
    queryKey: ["actions", "list", actionStatusFilter],
    queryFn: () =>
      actionsApi.list({
        status: actionStatusFilter || undefined,
        limit: 50,
      }),
  });

  const tasksQuery = useQuery({
    queryKey: ["tasks", "list", taskStatusFilter],
    queryFn: () =>
      tasksApi.list({
        status: taskStatusFilter || undefined,
        limit: 50,
      }),
  });

  async function refreshAll() {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ["actions"] }),
      queryClient.invalidateQueries({ queryKey: ["tasks"] }),
      queryClient.invalidateQueries({ queryKey: ["memories"] }),
      queryClient.invalidateQueries({ queryKey: ["audit"] }),
    ]);
  }

  const createActionMutation = useMutation({
    mutationFn: actionsApi.create,
    onSuccess: async (created) => {
      setErrorBanner(null);
      setStatusBanner(`Proposed action "${created.title}" queued for human approval.`);
      setActionTitle("");
      setActionRationale("");
      setShowNewActionForm(false);
      await refreshAll();
    },
    onError: (err) => {
      setErrorBanner(err instanceof ApiError ? err.message : "Failed to propose action.");
    },
  });

  const approveMutation = useMutation({
    mutationFn: ({ id, note }: { id: string; note?: string }) => actionsApi.approve(id, note),
    onSuccess: async (res) => {
      setErrorBanner(null);
      setStatusBanner(
        res.created_task
          ? `Approved & executed "${res.action.title}" -> Created task "${res.created_task.title}".`
          : `Approved & executed "${res.action.title}".`,
      );
      await refreshAll();
    },
    onError: (err) => {
      setErrorBanner(err instanceof ApiError ? err.message : "Failed to approve action.");
    },
  });

  const rejectMutation = useMutation({
    mutationFn: ({ id, note }: { id: string; note?: string }) => actionsApi.reject(id, note),
    onSuccess: async (res) => {
      setErrorBanner(null);
      setStatusBanner(`Rejected action "${res.action.title}".`);
      await refreshAll();
    },
    onError: (err) => {
      setErrorBanner(err instanceof ApiError ? err.message : "Failed to reject action.");
    },
  });

  const createTaskMutation = useMutation({
    mutationFn: tasksApi.create,
    onSuccess: async (task) => {
      setErrorBanner(null);
      setStatusBanner(`Created task "${task.title}".`);
      setTaskTitle("");
      setTaskDescription("");
      setShowNewTaskForm(false);
      await refreshAll();
    },
    onError: (err) => {
      setErrorBanner(err instanceof ApiError ? err.message : "Failed to create task.");
    },
  });

  const updateTaskMutation = useMutation({
    mutationFn: ({ id, status }: { id: string; status: TaskStatus }) =>
      tasksApi.update(id, { status }),
    onSuccess: async () => {
      setErrorBanner(null);
      await refreshAll();
    },
    onError: (err) => {
      setErrorBanner(err instanceof ApiError ? err.message : "Failed to update task.");
    },
  });

  const deleteTaskMutation = useMutation({
    mutationFn: tasksApi.remove,
    onSuccess: async () => {
      setErrorBanner(null);
      setStatusBanner("Task deleted.");
      await refreshAll();
    },
    onError: (err) => {
      setErrorBanner(err instanceof ApiError ? err.message : "Failed to delete task.");
    },
  });

  const projects = projectsQuery.data?.items ?? [];
  const actions = actionsQuery.data?.items ?? [];
  const tasks = tasksQuery.data?.items ?? [];
  const pendingCount = actions.filter((item) => item.status === "pending").length;
  const openTasksCount = tasks.filter((item) => item.status !== "done").length;

  const isBusy =
    createActionMutation.isPending ||
    approveMutation.isPending ||
    rejectMutation.isPending ||
    createTaskMutation.isPending ||
    updateTaskMutation.isPending ||
    deleteTaskMutation.isPending;

  return (
    <div className="mx-auto max-w-6xl space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <div className="flex items-center gap-2">
            <ListTodo className="h-6 w-6 text-amber-400" />
            <h1 className="text-2xl font-semibold tracking-tight text-white">
              Action Center &amp; Tasks
            </h1>
          </div>
          <p className="mt-1 text-sm text-[var(--muted)]">
            Review Human-in-the-Loop AI action proposals, resume checkpointed LangGraph runs, and
            track resulting workspace tasks.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Badge variant={pendingCount > 0 ? "warning" : "default"}>
            {pendingCount} pending approvals
          </Badge>
          <Badge variant="info">{openTasksCount} open tasks</Badge>
          <Button
            size="sm"
            variant="secondary"
            onClick={() => {
              setShowNewActionForm((prev) => !prev);
              setShowNewTaskForm(false);
            }}
          >
            <Plus className="h-3.5 w-3.5" />
            Propose Action
          </Button>
          <Button
            size="sm"
            variant="primary"
            onClick={() => {
              setShowNewTaskForm((prev) => !prev);
              setShowNewActionForm(false);
            }}
          >
            <Plus className="h-3.5 w-3.5" />
            New Task
          </Button>
        </div>
      </div>

      {statusBanner ? <Alert variant="info">{statusBanner}</Alert> : null}
      {errorBanner ? <Alert variant="error">{errorBanner}</Alert> : null}

      {showNewActionForm ? (
        <Card>
          <CardHeader>
            <CardTitle>Propose HITL Action</CardTitle>
            <CardDescription>
              Create a gated action proposal requiring explicit approval before execution.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <form
              onSubmit={async (e) => {
                e.preventDefault();
                await createActionMutation.mutateAsync({
                  title: actionTitle.trim(),
                  action_type: actionType,
                  permission_tier:
                    actionType === "create_task" || actionType === "create_memory"
                      ? "write"
                      : "prepare",
                  target_tool:
                    actionType === "create_task"
                      ? "internal.tasks"
                      : actionType === "create_memory"
                        ? "internal.memories"
                        : `mcp.${actionType}`,
                  project_id: actionProjectId || null,
                  payload: { title: actionTitle.trim() },
                  rationale: actionRationale.trim(),
                });
              }}
              className="space-y-3"
            >
              <Input
                id="new-action-title"
                value={actionTitle}
                onChange={(e) => setActionTitle(e.target.value)}
                placeholder="e.g., Audit Qdrant vector collection retention policy"
                required
              />
              <div className="grid gap-3 sm:grid-cols-2">
                <select
                  aria-label="New action type"
                  value={actionType}
                  onChange={(e) => setActionType(e.target.value as ActionType)}
                  className="h-10 rounded-lg border border-[var(--border)] bg-[var(--surface-elevated)] px-3 text-sm text-white"
                >
                  <option value="create_task">create_task</option>
                  <option value="create_memory">create_memory</option>
                  <option value="draft_github_issue">draft_github_issue</option>
                  <option value="draft_email">draft_email</option>
                  <option value="project_note">project_note</option>
                </select>
                <select
                  aria-label="New action project"
                  value={actionProjectId}
                  onChange={(e) => setActionProjectId(e.target.value)}
                  className="h-10 rounded-lg border border-[var(--border)] bg-[var(--surface-elevated)] px-3 text-sm text-white"
                >
                  <option value="">Personal / Global</option>
                  {projects.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name}
                    </option>
                  ))}
                </select>
              </div>
              <Input
                value={actionRationale}
                onChange={(e) => setActionRationale(e.target.value)}
                placeholder="Rationale / context (optional)"
              />
              <div className="flex justify-end gap-2">
                <Button
                  type="button"
                  variant="secondary"
                  onClick={() => setShowNewActionForm(false)}
                >
                  Cancel
                </Button>
                <Button type="submit" isLoading={createActionMutation.isPending}>
                  Queue Proposal
                </Button>
              </div>
            </form>
          </CardContent>
        </Card>
      ) : null}

      {showNewTaskForm ? (
        <Card>
          <CardHeader>
            <CardTitle>Create Workspace Task</CardTitle>
            <CardDescription>Add an actionable follow-up task directly.</CardDescription>
          </CardHeader>
          <CardContent>
            <form
              onSubmit={async (e) => {
                e.preventDefault();
                await createTaskMutation.mutateAsync({
                  title: taskTitle.trim(),
                  description: taskDescription.trim(),
                  priority: taskPriority,
                  project_id: taskProjectId || null,
                });
              }}
              className="space-y-3"
            >
              <Input
                id="new-task-title"
                value={taskTitle}
                onChange={(e) => setTaskTitle(e.target.value)}
                placeholder="Task title"
                required
              />
              <div className="grid gap-3 sm:grid-cols-2">
                <select
                  aria-label="New task priority"
                  value={taskPriority}
                  onChange={(e) => setTaskPriority(e.target.value as TaskPriority)}
                  className="h-10 rounded-lg border border-[var(--border)] bg-[var(--surface-elevated)] px-3 text-sm text-white"
                >
                  <option value="low">low</option>
                  <option value="medium">medium</option>
                  <option value="high">high</option>
                </select>
                <select
                  aria-label="New task project"
                  value={taskProjectId}
                  onChange={(e) => setTaskProjectId(e.target.value)}
                  className="h-10 rounded-lg border border-[var(--border)] bg-[var(--surface-elevated)] px-3 text-sm text-white"
                >
                  <option value="">Personal / Global</option>
                  {projects.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name}
                    </option>
                  ))}
                </select>
              </div>
              <Input
                value={taskDescription}
                onChange={(e) => setTaskDescription(e.target.value)}
                placeholder="Description (optional)"
              />
              <div className="flex justify-end gap-2">
                <Button type="button" variant="secondary" onClick={() => setShowNewTaskForm(false)}>
                  Cancel
                </Button>
                <Button type="submit" isLoading={createTaskMutation.isPending}>
                  Create Task
                </Button>
              </div>
            </form>
          </CardContent>
        </Card>
      ) : null}

      <section className="space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 className="flex items-center gap-2 text-lg font-semibold text-white">
            <ShieldAlert className="h-5 w-5 text-amber-400" />
            Human-in-the-Loop Action Queue
          </h2>
          <select
            aria-label="Filter actions by status"
            value={actionStatusFilter}
            onChange={(e) => setActionStatusFilter(e.target.value as "" | ActionStatus)}
            className="h-9 rounded-lg border border-[var(--border)] bg-[var(--surface-elevated)] px-3 text-xs text-white"
          >
            <option value="">All Action Statuses</option>
            <option value="pending">pending</option>
            <option value="executed">executed</option>
            <option value="rejected">rejected</option>
          </select>
        </div>

        {actionsQuery.isPending ? (
          <Card>
            <CardContent className="py-8 text-center text-sm text-[var(--muted)]">
              Loading actions...
            </CardContent>
          </Card>
        ) : actions.length === 0 ? (
          <Card>
            <CardContent className="py-8 text-center text-sm text-[var(--muted)]">
              No proposed actions yet. Ask AI Workspace to create a task or draft an issue to
              trigger an approval gate.
            </CardContent>
          </Card>
        ) : (
          <div className="space-y-3">
            {actions.map((action) => {
              const projectName = projects.find((p) => p.id === action.project_id)?.name ?? null;
              return (
                <Card key={action.id} data-testid={`action-card-${action.id}`}>
                  <CardContent className="space-y-3 pt-4">
                    <div className="flex flex-wrap items-start justify-between gap-3">
                      <div className="space-y-1.5">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="text-sm font-semibold text-white">{action.title}</span>
                          <Badge variant={ACTION_STATUS_VARIANT[action.status]}>
                            {action.status}
                          </Badge>
                          <Badge variant="info">{action.action_type}</Badge>
                          <Badge variant="default">tier: {action.permission_tier}</Badge>
                          <Badge variant="default">tool: {action.target_tool}</Badge>
                          {projectName ? (
                            <Badge variant="default">project: {projectName}</Badge>
                          ) : null}
                        </div>
                        {action.rationale ? (
                          <p className="text-xs text-[var(--muted)]">{action.rationale}</p>
                        ) : null}
                      </div>

                      {action.status === "pending" ? (
                        <div className="flex flex-wrap items-center gap-2">
                          <Input
                            value={decisionNotes[action.id] ?? ""}
                            onChange={(e) =>
                              setDecisionNotes((prev) => ({
                                ...prev,
                                [action.id]: e.target.value,
                              }))
                            }
                            aria-label={`Decision note for ${action.title}`}
                            placeholder="Optional approval note..."
                            className="h-8 w-48 text-xs"
                          />
                          <Button
                            size="sm"
                            variant="primary"
                            disabled={isBusy}
                            onClick={() =>
                              approveMutation.mutate({
                                id: action.id,
                                note: decisionNotes[action.id],
                              })
                            }
                          >
                            <CheckCircle2 className="h-3.5 w-3.5" />
                            Approve &amp; Execute
                          </Button>
                          <Button
                            size="sm"
                            variant="danger"
                            disabled={isBusy}
                            onClick={() =>
                              rejectMutation.mutate({
                                id: action.id,
                                note: decisionNotes[action.id],
                              })
                            }
                          >
                            <XCircle className="h-3.5 w-3.5" />
                            Reject
                          </Button>
                        </div>
                      ) : (
                        <div className="text-right text-xs text-[var(--muted)]">
                          {action.decided_at ? (
                            <span>Decided: {new Date(action.decided_at).toLocaleString()}</span>
                          ) : null}
                          {action.decision_note ? (
                            <p className="text-white">Note: {action.decision_note}</p>
                          ) : null}
                        </div>
                      )}
                    </div>

                    <div className="rounded-lg border border-[var(--border)] bg-[var(--surface-elevated)] p-2.5 font-mono text-[11px] text-[var(--muted)]">
                      Payload: {JSON.stringify(action.payload_json)}
                      {action.execution_result_json ? (
                        <div className="mt-1 text-emerald-300">
                          Result: {JSON.stringify(action.execution_result_json)}
                        </div>
                      ) : null}
                    </div>
                  </CardContent>
                </Card>
              );
            })}
          </div>
        )}
      </section>

      <section className="space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 className="flex items-center gap-2 text-lg font-semibold text-white">
            <ListTodo className="h-5 w-5 text-blue-400" />
            Workspace Tasks
          </h2>
          <select
            aria-label="Filter tasks by status"
            value={taskStatusFilter}
            onChange={(e) => setTaskStatusFilter(e.target.value as "" | TaskStatus)}
            className="h-9 rounded-lg border border-[var(--border)] bg-[var(--surface-elevated)] px-3 text-xs text-white"
          >
            <option value="">All Task Statuses</option>
            <option value="todo">todo</option>
            <option value="in_progress">in_progress</option>
            <option value="done">done</option>
          </select>
        </div>

        {tasksQuery.isPending ? (
          <Card>
            <CardContent className="py-8 text-center text-sm text-[var(--muted)]">
              Loading tasks...
            </CardContent>
          </Card>
        ) : tasks.length === 0 ? (
          <Card>
            <CardContent className="py-8 text-center text-sm text-[var(--muted)]">
              No workspace tasks yet. Approve a `create_task` proposal above or click New Task.
            </CardContent>
          </Card>
        ) : (
          <div className="space-y-2.5">
            {tasks.map((task) => (
              <Card key={task.id} data-testid={`task-card-${task.id}`}>
                <CardContent className="flex flex-wrap items-center justify-between gap-3 py-3">
                  <div className="space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-sm font-medium text-white">{task.title}</span>
                      <Badge variant={TASK_STATUS_VARIANT[task.status]}>{task.status}</Badge>
                      <Badge variant={TASK_PRIORITY_VARIANT[task.priority]}>{task.priority}</Badge>
                      {task.source_action_id ? (
                        <Badge variant="info">Created by Approved AI Action</Badge>
                      ) : null}
                    </div>
                    {task.description ? (
                      <p className="text-xs text-[var(--muted)]">{task.description}</p>
                    ) : null}
                  </div>

                  <div className="flex items-center gap-2">
                    <select
                      aria-label={`Status for ${task.title}`}
                      value={task.status}
                      disabled={isBusy}
                      onChange={(e) =>
                        updateTaskMutation.mutate({
                          id: task.id,
                          status: e.target.value as TaskStatus,
                        })
                      }
                      className="h-8 rounded-lg border border-[var(--border)] bg-[var(--surface-elevated)] px-2 text-xs text-white"
                    >
                      <option value="todo">todo</option>
                      <option value="in_progress">in_progress</option>
                      <option value="done">done</option>
                    </select>
                    <Button
                      size="sm"
                      variant="ghost"
                      disabled={isBusy}
                      aria-label={`Delete task ${task.title}`}
                      onClick={() => deleteTaskMutation.mutate(task.id)}
                    >
                      <Trash2 className="h-3.5 w-3.5 text-red-400" />
                    </Button>
                  </div>
                </CardContent>
              </Card>
            ))}
          </div>
        )}
      </section>
    </div>
  );
}
