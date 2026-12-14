"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Brain,
  Download,
  GitMerge,
  Plus,
  Search,
  Sparkles,
  Trash2,
} from "lucide-react";
import { useState } from "react";
import { MemoryCard } from "@/components/memories/memory-card";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { ApiError, memoriesApi, projectsApi } from "@/lib/api-client";
import type {
  MemoryStatus,
  MemoryType,
  MemoryUpdatePayload,
  RetentionPolicy,
} from "@/types/api";

const MEMORY_TYPES: { value: "" | MemoryType; label: string }[] = [
  { value: "", label: "All Types" },
  { value: "semantic", label: "Semantic" },
  { value: "episodic", label: "Episodic" },
  { value: "procedural", label: "Procedural" },
  { value: "project", label: "Project" },
];

export default function MemoriesPage() {
  const queryClient = useQueryClient();

  const [typeFilter, setTypeFilter] = useState<"" | MemoryType>("");
  const [statusFilter, setStatusFilter] = useState<"" | MemoryStatus>("");
  const [projectFilter, setProjectFilter] = useState<string>("");
  const [includeConfidential, setIncludeConfidential] = useState(true);
  const [searchInput, setSearchInput] = useState("");
  const [appliedSearch, setAppliedSearch] = useState("");
  const [offset, setOffset] = useState(0);
  const limit = 25;

  const [showCreateForm, setShowCreateForm] = useState(false);
  const [showExtractForm, setShowExtractForm] = useState(false);
  const [confirmPurgeAll, setConfirmPurgeAll] = useState(false);

  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [mergeSummary, setMergeSummary] = useState("");
  const [mergeType, setMergeType] = useState<MemoryType>("semantic");

  const [newType, setNewType] = useState<MemoryType>("semantic");
  const [newSubject, setNewSubject] = useState("user");
  const [newPredicate, setNewPredicate] = useState("");
  const [newObject, setNewObject] = useState("");
  const [newContent, setNewContent] = useState("");
  const [newProjectId, setNewProjectId] = useState("");
  const [newRetention, setNewRetention] = useState<RetentionPolicy>("retain");
  const [newConfidential, setNewConfidential] = useState(false);
  const [newExcerpt, setNewExcerpt] = useState("");

  const [extractText, setExtractText] = useState("");
  const [extractProjectId, setExtractProjectId] = useState("");

  const [statusBanner, setStatusBanner] = useState<string | null>(null);
  const [errorBanner, setErrorBanner] = useState<string | null>(null);

  const projectsQuery = useQuery({
    queryKey: ["projects", "list"],
    queryFn: () => projectsApi.list(),
  });

  const settingsQuery = useQuery({
    queryKey: ["memories", "settings"],
    queryFn: memoriesApi.getSettings,
  });

  const memoriesQuery = useQuery({
    queryKey: [
      "memories",
      "list",
      typeFilter,
      statusFilter,
      projectFilter,
      includeConfidential,
      appliedSearch,
      offset,
    ],
    queryFn: () =>
      memoriesApi.list({
        memoryType: typeFilter || undefined,
        status: statusFilter || undefined,
        projectId: projectFilter || undefined,
        includeConfidential,
        q: appliedSearch || undefined,
        limit,
        offset,
      }),
  });

  async function refreshMemories() {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ["memories"] }),
      queryClient.invalidateQueries({ queryKey: ["audit"] }),
    ]);
  }

  const toggleSettingsMutation = useMutation({
    mutationFn: (enabled: boolean) => memoriesApi.updateSettings(enabled),
    onSuccess: (res) => {
      setErrorBanner(null);
      setStatusBanner(
        res.auto_memory_extraction
          ? "Automatic memory extraction enabled for AI Workspace turns."
          : "Automatic memory extraction paused. AI Workspace turns remain read-only for memories.",
      );
      void queryClient.invalidateQueries({ queryKey: ["memories", "settings"] });
    },
    onError: (err) => {
      setErrorBanner(err instanceof ApiError ? err.message : "Failed to update memory policy.");
    },
  });

  const createMutation = useMutation({
    mutationFn: memoriesApi.create,
    onSuccess: async () => {
      setErrorBanner(null);
      setStatusBanner("Memory created and queued for Qdrant synchronization.");
      setNewPredicate("");
      setNewObject("");
      setNewContent("");
      setNewExcerpt("");
      setShowCreateForm(false);
      await refreshMemories();
    },
    onError: (err) => {
      setErrorBanner(err instanceof ApiError ? err.message : "Failed to create memory.");
    },
  });

  const extractMutation = useMutation({
    mutationFn: memoriesApi.extract,
    onSuccess: async (res) => {
      setErrorBanner(null);
      setStatusBanner(
        `Extracted memories: ${res.created_count} created, ${res.updated_count} updated, ${res.superseded_count} superseded.`,
      );
      setExtractText("");
      setShowExtractForm(false);
      await refreshMemories();
    },
    onError: (err) => {
      setErrorBanner(err instanceof ApiError ? err.message : "Failed to extract memories.");
    },
  });

  const updateMutation = useMutation({
    mutationFn: ({ id, payload }: { id: string; payload: MemoryUpdatePayload }) =>
      memoriesApi.update(id, payload),
    onSuccess: async () => {
      setErrorBanner(null);
      setStatusBanner("Memory updated.");
      await refreshMemories();
    },
    onError: (err) => {
      setErrorBanner(err instanceof ApiError ? err.message : "Failed to update memory.");
    },
  });

  const deleteMutation = useMutation({
    mutationFn: memoriesApi.remove,
    onSuccess: async (_, deletedId) => {
      setErrorBanner(null);
      setStatusBanner("Memory deleted across PostgreSQL and Qdrant.");
      setSelectedIds((prev) => prev.filter((id) => id !== deletedId));
      await refreshMemories();
    },
    onError: (err) => {
      setErrorBanner(err instanceof ApiError ? err.message : "Failed to delete memory.");
    },
  });

  const mergeMutation = useMutation({
    mutationFn: memoriesApi.merge,
    onSuccess: async (merged) => {
      setErrorBanner(null);
      setStatusBanner(
        `Consolidated ${merged.consolidated_from_json?.length ?? 0} memories into one verified entry.`,
      );
      setSelectedIds([]);
      setMergeSummary("");
      await refreshMemories();
    },
    onError: (err) => {
      setErrorBanner(err instanceof ApiError ? err.message : "Failed to consolidate memories.");
    },
  });

  const purgeAllMutation = useMutation({
    mutationFn: memoriesApi.purgeAll,
    onSuccess: async () => {
      setErrorBanner(null);
      setStatusBanner("All personal memories purged cleanly.");
      setConfirmPurgeAll(false);
      setSelectedIds([]);
      await refreshMemories();
    },
    onError: (err) => {
      setErrorBanner(err instanceof ApiError ? err.message : "Failed to purge memories.");
    },
  });

  async function handleExportJson() {
    setErrorBanner(null);
    try {
      const data = await memoriesApi.exportJson();
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = `personal-os-memories-${new Date().toISOString().slice(0, 10)}.json`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(url);
      setStatusBanner(`Exported ${data.total} memories to JSON.`);
    } catch (err) {
      setErrorBanner(err instanceof ApiError ? err.message : "Failed to export memories.");
    }
  }

  function handleToggleSelect(memoryId: string) {
    setSelectedIds((prev) =>
      prev.includes(memoryId) ? prev.filter((id) => id !== memoryId) : [...prev, memoryId],
    );
  }

  async function handleCreateSubmit(e: React.FormEvent) {
    e.preventDefault();
    await createMutation.mutateAsync({
      memory_type: newType,
      subject: newSubject.trim(),
      predicate: newPredicate.trim(),
      object: newObject.trim(),
      content: newContent.trim() || null,
      project_id: newProjectId || null,
      retention_policy: newRetention,
      is_confidential: newConfidential,
      evidence_location: "Manual entry",
      excerpt: newExcerpt.trim() || null,
    });
  }

  async function handleExtractSubmit(e: React.FormEvent) {
    e.preventDefault();
    await extractMutation.mutateAsync({
      text: extractText.trim(),
      project_id: extractProjectId || null,
      source_type: "manual_extract",
      evidence_location: "Memory Center extractor",
    });
  }

  const isBusy =
    toggleSettingsMutation.isPending ||
    createMutation.isPending ||
    extractMutation.isPending ||
    updateMutation.isPending ||
    deleteMutation.isPending ||
    mergeMutation.isPending ||
    purgeAllMutation.isPending;

  const autoExtractionEnabled = settingsQuery.data?.auto_memory_extraction ?? true;
  const projects = projectsQuery.data?.items ?? [];
  const memories = memoriesQuery.data?.items ?? [];
  const total = memoriesQuery.data?.total ?? 0;

  return (
    <div className="mx-auto max-w-6xl space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <div className="flex items-center gap-2">
            <Brain className="h-6 w-6 text-blue-400" />
            <h1 className="text-2xl font-semibold tracking-tight text-white">Memory Center</h1>
          </div>
          <p className="mt-1 text-sm text-[var(--muted)]">
            Inspect, edit, approve, consolidate, export, and purge structured long-term memories with
            provenance and conflict supersession.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Button
            size="sm"
            variant={autoExtractionEnabled ? "secondary" : "primary"}
            disabled={isBusy}
            onClick={() => toggleSettingsMutation.mutate(!autoExtractionEnabled)}
          >
            Auto-Capture: {autoExtractionEnabled ? "On" : "Off"}
          </Button>
          <Button
            size="sm"
            variant="primary"
            onClick={() => {
              setShowCreateForm((prev) => !prev);
              setShowExtractForm(false);
            }}
          >
            <Plus className="h-3.5 w-3.5" />
            New Memory
          </Button>
          <Button
            size="sm"
            variant="secondary"
            onClick={() => {
              setShowExtractForm((prev) => !prev);
              setShowCreateForm(false);
            }}
          >
            <Sparkles className="h-3.5 w-3.5" />
            Extract from Text
          </Button>
          <Button size="sm" variant="secondary" disabled={isBusy} onClick={handleExportJson}>
            <Download className="h-3.5 w-3.5" />
            Export JSON
          </Button>
          {confirmPurgeAll ? (
            <div className="flex items-center gap-1.5">
              <Button
                size="sm"
                variant="danger"
                isLoading={purgeAllMutation.isPending}
                onClick={() => purgeAllMutation.mutate()}
              >
                Confirm Purge All
              </Button>
              <Button
                size="sm"
                variant="secondary"
                onClick={() => setConfirmPurgeAll(false)}
              >
                Cancel
              </Button>
            </div>
          ) : (
            <Button
              size="sm"
              variant="danger"
              disabled={isBusy}
              onClick={() => setConfirmPurgeAll(true)}
            >
              <Trash2 className="h-3.5 w-3.5" />
              Purge All
            </Button>
          )}
        </div>
      </div>

      {statusBanner ? <Alert variant="info">{statusBanner}</Alert> : null}
      {errorBanner ? <Alert variant="error">{errorBanner}</Alert> : null}

      {showCreateForm ? (
        <Card>
          <CardHeader>
            <CardTitle>Create Manual Memory</CardTitle>
            <CardDescription>
              Author a canonical fact, preference, procedural rule, or project constraint.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <form onSubmit={handleCreateSubmit} className="space-y-4">
              <div className="grid gap-3 sm:grid-cols-3">
                <div>
                  <label htmlFor="mem-subject" className="mb-1 block text-xs text-[var(--muted)]">
                    Subject
                  </label>
                  <Input
                    id="mem-subject"
                    value={newSubject}
                    onChange={(e) => setNewSubject(e.target.value)}
                    placeholder="user"
                    required
                  />
                </div>
                <div>
                  <label htmlFor="mem-predicate" className="mb-1 block text-xs text-[var(--muted)]">
                    Predicate
                  </label>
                  <Input
                    id="mem-predicate"
                    value={newPredicate}
                    onChange={(e) => setNewPredicate(e.target.value)}
                    placeholder="uses_database"
                    required
                  />
                </div>
                <div>
                  <label htmlFor="mem-object" className="mb-1 block text-xs text-[var(--muted)]">
                    Object / Value
                  </label>
                  <Input
                    id="mem-object"
                    value={newObject}
                    onChange={(e) => setNewObject(e.target.value)}
                    placeholder="PostgreSQL"
                    required
                  />
                </div>
              </div>

              <div>
                <label htmlFor="mem-content" className="mb-1 block text-xs text-[var(--muted)]">
                  Summary Sentence (optional — generated from triple if omitted)
                </label>
                <Input
                  id="mem-content"
                  value={newContent}
                  onChange={(e) => setNewContent(e.target.value)}
                  placeholder="User uses PostgreSQL as the primary database."
                />
              </div>

              <div className="grid gap-3 sm:grid-cols-3">
                <div>
                  <label htmlFor="mem-type" className="mb-1 block text-xs text-[var(--muted)]">
                    Memory Type
                  </label>
                  <select
                    id="mem-type"
                    value={newType}
                    onChange={(e) => setNewType(e.target.value as MemoryType)}
                    className="h-10 w-full rounded-lg border border-[var(--border)] bg-[var(--surface-elevated)] px-3 text-sm text-white"
                  >
                    <option value="semantic">semantic</option>
                    <option value="episodic">episodic</option>
                    <option value="procedural">procedural</option>
                    <option value="project">project</option>
                  </select>
                </div>
                <div>
                  <label htmlFor="mem-project" className="mb-1 block text-xs text-[var(--muted)]">
                    Project Scope (optional)
                  </label>
                  <select
                    id="mem-project"
                    value={newProjectId}
                    onChange={(e) => setNewProjectId(e.target.value)}
                    className="h-10 w-full rounded-lg border border-[var(--border)] bg-[var(--surface-elevated)] px-3 text-sm text-white"
                  >
                    <option value="">Personal / Global</option>
                    {projects.map((project) => (
                      <option key={project.id} value={project.id}>
                        {project.name}
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label htmlFor="mem-retention" className="mb-1 block text-xs text-[var(--muted)]">
                    Retention Policy
                  </label>
                  <select
                    id="mem-retention"
                    value={newRetention}
                    onChange={(e) => setNewRetention(e.target.value as RetentionPolicy)}
                    className="h-10 w-full rounded-lg border border-[var(--border)] bg-[var(--surface-elevated)] px-3 text-sm text-white"
                  >
                    <option value="retain">retain</option>
                    <option value="session">session</option>
                    <option value="30_days">30_days</option>
                    <option value="90_days">90_days</option>
                    <option value="365_days">365_days</option>
                  </select>
                </div>
              </div>

              <div>
                <label htmlFor="mem-excerpt" className="mb-1 block text-xs text-[var(--muted)]">
                  Provenance Excerpt (optional)
                </label>
                <Input
                  id="mem-excerpt"
                  value={newExcerpt}
                  onChange={(e) => setNewExcerpt(e.target.value)}
                  placeholder="Quote or reason for storing this memory"
                />
              </div>

              <div className="flex flex-wrap items-center justify-between gap-3">
                <label className="inline-flex items-center gap-2 text-xs text-[var(--muted)]">
                  <input
                    type="checkbox"
                    checked={newConfidential}
                    onChange={(e) => setNewConfidential(e.target.checked)}
                    className="h-4 w-4 accent-amber-500"
                  />
                  Mark as confidential (requires explicit inclusion in Workspace retrieval)
                </label>
                <div className="flex items-center gap-2">
                  <Button
                    type="button"
                    variant="secondary"
                    onClick={() => setShowCreateForm(false)}
                  >
                    Cancel
                  </Button>
                  <Button type="submit" isLoading={createMutation.isPending}>
                    Save Memory
                  </Button>
                </div>
              </div>
            </form>
          </CardContent>
        </Card>
      ) : null}

      {showExtractForm ? (
        <Card>
          <CardHeader>
            <CardTitle>Extract Memories from Text</CardTitle>
            <CardDescription>
              Run the structured extractor on a paragraph and resolve conflicts automatically.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <form onSubmit={handleExtractSubmit} className="space-y-3">
              <textarea
                id="mem-extract-input"
                rows={3}
                value={extractText}
                onChange={(e) => setExtractText(e.target.value)}
                placeholder="e.g., I am a principal AI engineer. Always format architectural reviews as bullet tables. In Personal AI OS, deadline is May 2026."
                className="w-full rounded-lg border border-[var(--border)] bg-[var(--surface-elevated)] p-3 text-sm text-white placeholder:text-[var(--muted)] focus:outline-none focus:ring-2 focus:ring-blue-500"
                required
              />
              <div className="flex flex-wrap items-center justify-between gap-3">
                <select
                  aria-label="Project scope for extraction"
                  value={extractProjectId}
                  onChange={(e) => setExtractProjectId(e.target.value)}
                  className="h-9 rounded-lg border border-[var(--border)] bg-[var(--surface-elevated)] px-3 text-xs text-white"
                >
                  <option value="">Personal / Global Scope</option>
                  {projects.map((project) => (
                    <option key={project.id} value={project.id}>
                      {project.name}
                    </option>
                  ))}
                </select>
                <div className="flex items-center gap-2">
                  <Button
                    type="button"
                    size="sm"
                    variant="secondary"
                    onClick={() => setShowExtractForm(false)}
                  >
                    Cancel
                  </Button>
                  <Button type="submit" size="sm" isLoading={extractMutation.isPending}>
                    Run Extractor
                  </Button>
                </div>
              </div>
            </form>
          </CardContent>
        </Card>
      ) : null}

      {selectedIds.length >= 2 ? (
        <Card className="border-blue-500/40 bg-blue-500/10">
          <CardContent className="flex flex-wrap items-center justify-between gap-3 py-3">
            <div className="flex flex-wrap items-center gap-2">
              <GitMerge className="h-4 w-4 text-blue-300" />
              <span className="text-xs font-medium text-white">
                {selectedIds.length} memories selected for consolidation
              </span>
              <Input
                value={mergeSummary}
                onChange={(e) => setMergeSummary(e.target.value)}
                aria-label="Consolidated memory summary"
                placeholder="Optional consolidated statement..."
                className="h-8 w-72 text-xs"
              />
              <select
                aria-label="Merged memory type"
                value={mergeType}
                onChange={(e) => setMergeType(e.target.value as MemoryType)}
                className="h-8 rounded-lg border border-[var(--border)] bg-[var(--surface-elevated)] px-2 text-xs text-white"
              >
                <option value="semantic">semantic</option>
                <option value="episodic">episodic</option>
                <option value="procedural">procedural</option>
                <option value="project">project</option>
              </select>
            </div>
            <div className="flex items-center gap-2">
              <Button size="sm" variant="secondary" onClick={() => setSelectedIds([])}>
                Clear Selection
              </Button>
              <Button
                size="sm"
                variant="primary"
                isLoading={mergeMutation.isPending}
                onClick={() =>
                  mergeMutation.mutate({
                    memory_ids: selectedIds,
                    merged_content: mergeSummary.trim() || null,
                    memory_type: mergeType,
                  })
                }
              >
                Consolidate Memories
              </Button>
            </div>
          </CardContent>
        </Card>
      ) : null}

      <Card>
        <CardContent className="space-y-4 pt-4">
          <div className="flex flex-wrap items-center gap-2">
            {MEMORY_TYPES.map((item) => (
              <button
                key={item.value || "all"}
                type="button"
                onClick={() => {
                  setTypeFilter(item.value);
                  setOffset(0);
                }}
                className={`rounded-lg border px-3 py-1.5 text-xs font-medium transition-colors ${
                  typeFilter === item.value
                    ? "border-blue-500/50 bg-blue-600/20 text-blue-200"
                    : "border-[var(--border)] bg-[var(--surface-elevated)] text-[var(--muted)] hover:text-white"
                }`}
              >
                {item.label}
              </button>
            ))}
          </div>

          <form
            onSubmit={(e) => {
              e.preventDefault();
              setAppliedSearch(searchInput.trim());
              setOffset(0);
            }}
            className="flex flex-wrap items-center gap-3"
          >
            <div className="relative min-w-[220px] flex-1">
              <Search className="pointer-events-none absolute left-3 top-3 h-4 w-4 text-[var(--muted)]" />
              <Input
                value={searchInput}
                onChange={(e) => setSearchInput(e.target.value)}
                aria-label="Search memories"
                placeholder="Search memories by fact, predicate, or keyword..."
                className="pl-9"
              />
            </div>

            <select
              aria-label="Filter by status"
              value={statusFilter}
              onChange={(e) => {
                setStatusFilter(e.target.value as "" | MemoryStatus);
                setOffset(0);
              }}
              className="h-10 rounded-lg border border-[var(--border)] bg-[var(--surface-elevated)] px-3 text-sm text-white"
            >
              <option value="">All Statuses</option>
              <option value="active">active</option>
              <option value="pending">pending</option>
              <option value="superseded">superseded</option>
              <option value="archived">archived</option>
              <option value="disabled">disabled</option>
            </select>

            <select
              aria-label="Filter by project"
              value={projectFilter}
              onChange={(e) => {
                setProjectFilter(e.target.value);
                setOffset(0);
              }}
              className="h-10 rounded-lg border border-[var(--border)] bg-[var(--surface-elevated)] px-3 text-sm text-white"
            >
              <option value="">All Projects</option>
              {projects.map((project) => (
                <option key={project.id} value={project.id}>
                  {project.name}
                </option>
              ))}
            </select>

            <label className="inline-flex items-center gap-2 text-xs text-[var(--muted)]">
              <input
                type="checkbox"
                checked={includeConfidential}
                onChange={(e) => {
                  setIncludeConfidential(e.target.checked);
                  setOffset(0);
                }}
                className="h-4 w-4 accent-amber-500"
              />
              Include confidential
            </label>

            <Button type="submit" size="sm" variant="secondary">
              Filter
            </Button>
          </form>
        </CardContent>
      </Card>

      <div className="flex items-center justify-between text-xs text-[var(--muted)]">
        <div className="flex items-center gap-2">
          <Badge variant="default">{total} memories</Badge>
          {appliedSearch ? <span>matching &ldquo;{appliedSearch}&rdquo;</span> : null}
        </div>
        {total > limit ? (
          <div className="flex items-center gap-2">
            <Button
              size="sm"
              variant="secondary"
              disabled={offset === 0}
              onClick={() => setOffset((prev) => Math.max(0, prev - limit))}
            >
              Previous
            </Button>
            <span>
              {offset + 1}-{Math.min(offset + limit, total)} of {total}
            </span>
            <Button
              size="sm"
              variant="secondary"
              disabled={offset + limit >= total}
              onClick={() => setOffset((prev) => prev + limit)}
            >
              Next
            </Button>
          </div>
        ) : null}
      </div>

      {memoriesQuery.isPending ? (
        <Card>
          <CardContent className="py-10 text-center text-sm text-[var(--muted)]">
            Loading memories...
          </CardContent>
        </Card>
      ) : memories.length === 0 ? (
        <Card>
          <CardContent className="py-10 text-center text-sm text-[var(--muted)]">
            No memories matched the active filters. Send preferences or facts in AI Workspace or
            create one manually above.
          </CardContent>
        </Card>
      ) : (
        <div className="space-y-3">
          {memories.map((memory) => (
            <MemoryCard
              key={memory.id}
              memory={memory}
              projects={projects}
              isSelected={selectedIds.includes(memory.id)}
              isBusy={isBusy}
              onToggleSelect={handleToggleSelect}
              onUpdate={async (id, payload) => {
                await updateMutation.mutateAsync({ id, payload });
              }}
              onDelete={async (id) => {
                await deleteMutation.mutateAsync(id);
              }}
            />
          ))}
        </div>
      )}
    </div>
  );
}
