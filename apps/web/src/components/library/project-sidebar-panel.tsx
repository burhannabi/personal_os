"use client";

import { FolderPlus, Layers, Trash2 } from "lucide-react";
import { useState, type FormEvent } from "react";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { ApiError, projectsApi } from "@/lib/api-client";
import { cn } from "@/lib/cn";
import type { Project } from "@/types/api";

interface ProjectSidebarPanelProps {
  projects: Project[];
  selectedProjectId: string | null;
  onSelectProject: (projectId: string | null) => void;
  onProjectsChanged: () => void;
}

export function ProjectSidebarPanel({
  projects,
  selectedProjectId,
  onSelectProject,
  onProjectsChanged,
}: ProjectSidebarPanelProps) {
  const [showCreate, setShowCreate] = useState(false);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [deletingId, setDeletingId] = useState<string | null>(null);

  async function handleCreate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    const trimmed = name.trim();
    if (!trimmed) {
      setError("Project name is required.");
      return;
    }

    setIsSubmitting(true);
    try {
      const created = await projectsApi.create({
        name: trimmed,
        description: description.trim() || null,
      });
      setName("");
      setDescription("");
      setShowCreate(false);
      onProjectsChanged();
      onSelectProject(created.id);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to create project.");
    } finally {
      setIsSubmitting(false);
    }
  }

  async function handleDelete(project: Project) {
    setError(null);
    setDeletingId(project.id);
    try {
      await projectsApi.remove(project.id);
      if (selectedProjectId === project.id) {
        onSelectProject(null);
      }
      onProjectsChanged();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to delete project.");
    } finally {
      setDeletingId(null);
    }
  }

  return (
    <Card>
      <CardHeader className="flex flex-row items-center justify-between gap-2">
        <div>
          <CardTitle>Projects</CardTitle>
          <CardDescription>Group documents into logical workspaces</CardDescription>
        </div>
        <Button
          type="button"
          variant="secondary"
          size="sm"
          onClick={() => {
            setShowCreate((prev) => !prev);
            setError(null);
          }}
          aria-label="New Project"
        >
          <FolderPlus className="h-3.5 w-3.5" />
          New
        </Button>
      </CardHeader>

      <CardContent className="space-y-3">
        {error ? <Alert variant="error">{error}</Alert> : null}

        {showCreate ? (
          <form
            onSubmit={handleCreate}
            className="space-y-3 rounded-lg border border-[var(--border)] bg-[var(--surface-elevated)] p-3"
          >
            <Input
              id="project-name"
              label="Project name"
              placeholder="e.g. ATG Knowledge"
              value={name}
              onChange={(e) => setName(e.target.value)}
              required
            />
            <Input
              id="project-description"
              label="Description (optional)"
              placeholder="Core architecture and notes"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
            />
            <div className="flex justify-end gap-2">
              <Button
                type="button"
                variant="ghost"
                size="sm"
                onClick={() => setShowCreate(false)}
              >
                Cancel
              </Button>
              <Button type="submit" size="sm" isLoading={isSubmitting}>
                Create Project
              </Button>
            </div>
          </form>
        ) : null}

        <div className="space-y-1">
          <button
            type="button"
            onClick={() => onSelectProject(null)}
            className={cn(
              "flex w-full items-center justify-between rounded-lg px-3 py-2 text-left text-sm transition-colors",
              selectedProjectId === null
                ? "bg-blue-600/15 font-medium text-blue-300"
                : "text-[var(--muted)] hover:bg-white/5 hover:text-white",
            )}
          >
            <span className="flex items-center gap-2">
              <Layers className="h-4 w-4" />
              All Documents
            </span>
          </button>

          {projects.map((project) => {
            const isSelected = selectedProjectId === project.id;
            return (
              <div
                key={project.id}
                className={cn(
                  "group flex items-center justify-between rounded-lg px-3 py-2 text-sm transition-colors",
                  isSelected
                    ? "bg-blue-600/15 text-blue-300"
                    : "text-[var(--muted)] hover:bg-white/5 hover:text-white",
                )}
              >
                <button
                  type="button"
                  onClick={() => onSelectProject(project.id)}
                  className="min-w-0 flex-1 text-left"
                >
                  <p className="truncate font-medium">{project.name}</p>
                  <p className="truncate text-[11px] opacity-75">
                    /{project.slug} · {project.document_count} docs
                  </p>
                </button>
                <button
                  type="button"
                  disabled={deletingId === project.id}
                  onClick={() => handleDelete(project)}
                  aria-label={`Delete project ${project.name}`}
                  className="ml-2 rounded p-1 text-[var(--muted)] opacity-70 hover:bg-red-500/15 hover:text-red-300 hover:opacity-100"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </button>
              </div>
            );
          })}
        </div>
      </CardContent>
    </Card>
  );
}
