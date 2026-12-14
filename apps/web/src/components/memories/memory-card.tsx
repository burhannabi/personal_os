"use client";

import {
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  EyeOff,
  FileText,
  GitMerge,
  History,
  Lock,
  LockOpen,
  Pencil,
  Trash2,
} from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import type {
  MemoryItem,
  MemoryStatus,
  MemoryType,
  MemoryUpdatePayload,
  Project,
  RetentionPolicy,
} from "@/types/api";

interface MemoryCardProps {
  memory: MemoryItem;
  projects: Project[];
  isSelected: boolean;
  isBusy: boolean;
  onToggleSelect: (memoryId: string) => void;
  onUpdate: (memoryId: string, payload: MemoryUpdatePayload) => Promise<void>;
  onDelete: (memoryId: string) => Promise<void>;
}

const TYPE_VARIANT: Record<MemoryType, "info" | "success" | "warning" | "default"> = {
  semantic: "info",
  procedural: "success",
  project: "warning",
  episodic: "default",
};

const STATUS_VARIANT: Record<MemoryStatus, "success" | "warning" | "danger" | "default"> = {
  active: "success",
  pending: "warning",
  superseded: "danger",
  archived: "default",
  disabled: "default",
};

function formatDate(value: string | null): string {
  if (!value) return "present";
  return new Date(value).toLocaleString();
}

export function MemoryCard({
  memory,
  projects,
  isSelected,
  isBusy,
  onToggleSelect,
  onUpdate,
  onDelete,
}: MemoryCardProps) {
  const [showProvenance, setShowProvenance] = useState(false);
  const [isEditing, setIsEditing] = useState(false);

  const [draftType, setDraftType] = useState<MemoryType>(memory.memory_type);
  const [draftSubject, setDraftSubject] = useState(memory.subject);
  const [draftPredicate, setDraftPredicate] = useState(memory.predicate);
  const [draftObject, setDraftObject] = useState(memory.object);
  const [draftContent, setDraftContent] = useState(memory.content);
  const [draftRetention, setDraftRetention] = useState<RetentionPolicy>(memory.retention_policy);

  const projectName = projects.find((project) => project.id === memory.project_id)?.name ?? null;

  function openEditor() {
    setDraftType(memory.memory_type);
    setDraftSubject(memory.subject);
    setDraftPredicate(memory.predicate);
    setDraftObject(memory.object);
    setDraftContent(memory.content);
    setDraftRetention(memory.retention_policy);
    setIsEditing(true);
  }

  async function handleSaveEdit(e: React.FormEvent) {
    e.preventDefault();
    await onUpdate(memory.id, {
      memory_type: draftType,
      subject: draftSubject.trim(),
      predicate: draftPredicate.trim(),
      object: draftObject.trim(),
      content: draftContent.trim(),
      retention_policy: draftRetention,
      mark_verified: true,
    });
    setIsEditing(false);
  }

  return (
    <article
      data-testid={`memory-card-${memory.id}`}
      className="rounded-xl border border-[var(--border)] bg-[var(--surface)] p-4 transition-colors hover:border-blue-500/30"
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex min-w-0 flex-1 items-start gap-3">
          <input
            type="checkbox"
            checked={isSelected}
            disabled={isBusy}
            aria-label={`Select memory ${memory.content}`}
            onChange={() => onToggleSelect(memory.id)}
            className="mt-1 h-4 w-4 rounded border-[var(--border)] bg-[var(--surface-elevated)] accent-blue-500"
          />

          <div className="min-w-0 flex-1 space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <Badge variant={TYPE_VARIANT[memory.memory_type]}>{memory.memory_type}</Badge>
              <Badge variant={STATUS_VARIANT[memory.status]}>
                {memory.status.replace("_", " ")}
              </Badge>
              {memory.is_confidential ? (
                <Badge variant="warning">
                  <Lock className="mr-1 h-3 w-3" />
                  confidential
                </Badge>
              ) : null}
              {projectName ? <Badge variant="default">project: {projectName}</Badge> : null}
              <Badge variant="default">
                {Math.round(memory.confidence * 100)}% confidence
              </Badge>
              <Badge variant="default">retention: {memory.retention_policy}</Badge>
              {memory.consolidated_from_json && memory.consolidated_from_json.length > 0 ? (
                <Badge variant="info">
                  <GitMerge className="mr-1 h-3 w-3" />
                  merged ({memory.consolidated_from_json.length})
                </Badge>
              ) : null}
            </div>

            {isEditing ? (
              <form onSubmit={handleSaveEdit} className="space-y-3 pt-1">
                <Input
                  value={draftContent}
                  onChange={(e) => setDraftContent(e.target.value)}
                  aria-label="Edit memory content"
                  placeholder="Memory summary sentence"
                  required
                />
                <div className="grid gap-2 sm:grid-cols-3">
                  <Input
                    value={draftSubject}
                    onChange={(e) => setDraftSubject(e.target.value)}
                    aria-label="Edit memory subject"
                    placeholder="Subject"
                    required
                  />
                  <Input
                    value={draftPredicate}
                    onChange={(e) => setDraftPredicate(e.target.value)}
                    aria-label="Edit memory predicate"
                    placeholder="Predicate"
                    required
                  />
                  <Input
                    value={draftObject}
                    onChange={(e) => setDraftObject(e.target.value)}
                    aria-label="Edit memory object"
                    placeholder="Object"
                    required
                  />
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <select
                    aria-label="Edit memory type"
                    value={draftType}
                    onChange={(e) => setDraftType(e.target.value as MemoryType)}
                    className="h-9 rounded-lg border border-[var(--border)] bg-[var(--surface-elevated)] px-2.5 text-xs text-white"
                  >
                    <option value="semantic">semantic</option>
                    <option value="episodic">episodic</option>
                    <option value="procedural">procedural</option>
                    <option value="project">project</option>
                  </select>
                  <select
                    aria-label="Edit retention policy"
                    value={draftRetention}
                    onChange={(e) => setDraftRetention(e.target.value as RetentionPolicy)}
                    className="h-9 rounded-lg border border-[var(--border)] bg-[var(--surface-elevated)] px-2.5 text-xs text-white"
                  >
                    <option value="retain">retain</option>
                    <option value="session">session</option>
                    <option value="30_days">30_days</option>
                    <option value="90_days">90_days</option>
                    <option value="365_days">365_days</option>
                  </select>
                  <Button type="submit" size="sm" disabled={isBusy}>
                    Save Changes
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    variant="secondary"
                    onClick={() => setIsEditing(false)}
                  >
                    Cancel
                  </Button>
                </div>
              </form>
            ) : (
              <>
                <p className="text-sm font-medium text-white">{memory.content}</p>
                <p className="font-mono text-xs text-[var(--muted)]">
                  ({memory.subject} · {memory.predicate} · {memory.object})
                </p>
              </>
            )}

            <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-[var(--muted)]">
              <span>Source: {memory.source_type}</span>
              <span>Valid: {formatDate(memory.valid_from)}</span>
              {memory.valid_until ? (
                <span className="inline-flex items-center gap-1 text-amber-300">
                  <History className="h-3 w-3" />
                  Superseded at {formatDate(memory.valid_until)}
                </span>
              ) : null}
            </div>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          {memory.status === "pending" ? (
            <Button
              size="sm"
              variant="primary"
              disabled={isBusy}
              onClick={() => onUpdate(memory.id, { status: "active", mark_verified: true })}
            >
              <CheckCircle2 className="h-3.5 w-3.5" />
              Approve
            </Button>
          ) : null}

          <Button
            size="sm"
            variant="secondary"
            disabled={isBusy}
            aria-label={`Toggle confidentiality for ${memory.content}`}
            onClick={() =>
              onUpdate(memory.id, { is_confidential: !memory.is_confidential })
            }
          >
            {memory.is_confidential ? (
              <>
                <LockOpen className="h-3.5 w-3.5" />
                Unmark Confidential
              </>
            ) : (
              <>
                <Lock className="h-3.5 w-3.5" />
                Confidential
              </>
            )}
          </Button>

          {memory.status !== "superseded" ? (
            <Button
              size="sm"
              variant="secondary"
              disabled={isBusy}
              onClick={() =>
                onUpdate(memory.id, {
                  status: memory.status === "disabled" ? "active" : "disabled",
                })
              }
            >
              <EyeOff className="h-3.5 w-3.5" />
              {memory.status === "disabled" ? "Reactivate" : "Disable"}
            </Button>
          ) : null}

          {!isEditing ? (
            <Button
              size="sm"
              variant="secondary"
              disabled={isBusy}
              aria-label={`Edit memory ${memory.content}`}
              onClick={openEditor}
            >
              <Pencil className="h-3.5 w-3.5" />
              Edit
            </Button>
          ) : null}

          <Button
            size="sm"
            variant="ghost"
            disabled={isBusy}
            aria-label={`Delete memory ${memory.content}`}
            onClick={() => onDelete(memory.id)}
          >
            <Trash2 className="h-3.5 w-3.5 text-red-400" />
          </Button>
        </div>
      </div>

      <div className="mt-3 border-t border-[var(--border)] pt-2.5">
        <button
          type="button"
          aria-expanded={showProvenance}
          onClick={() => setShowProvenance((prev) => !prev)}
          className="inline-flex items-center gap-1.5 text-xs font-medium text-blue-300 hover:text-blue-200"
        >
          {showProvenance ? (
            <ChevronUp className="h-3.5 w-3.5" />
          ) : (
            <ChevronDown className="h-3.5 w-3.5" />
          )}
          Why do you remember this? ({memory.evidence.length} evidence)
        </button>

        {showProvenance ? (
          <div className="mt-2.5 space-y-2">
            {memory.evidence.length === 0 ? (
              <p className="text-xs text-[var(--muted)]">
                No linked excerpt recorded for this memory.
              </p>
            ) : (
              memory.evidence.map((ev) => (
                <div
                  key={ev.id}
                  className="rounded-lg border border-[var(--border)] bg-[var(--surface-elevated)] p-2.5 text-xs"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2 text-[var(--muted)]">
                    <span className="font-medium text-white">
                      {ev.evidence_location || "Source excerpt"}
                    </span>
                    <span>{new Date(ev.created_at).toLocaleString()}</span>
                  </div>
                  {ev.excerpt ? (
                    <blockquote className="mt-1.5 border-l-2 border-blue-500/50 pl-2.5 text-[var(--foreground)]">
                      {ev.excerpt}
                    </blockquote>
                  ) : null}
                  {ev.document_id ? (
                    <div className="mt-2">
                      <Link
                        href={`/library?doc=${ev.document_id}`}
                        className="inline-flex items-center gap-1 text-blue-300 underline hover:text-blue-200"
                      >
                        <FileText className="h-3 w-3" />
                        Open Source Document
                      </Link>
                    </div>
                  ) : null}
                </div>
              ))
            )}
          </div>
        ) : null}
      </div>
    </article>
  );
}
