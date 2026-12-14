"use client";

import { useQuery } from "@tanstack/react-query";
import { Download, Eye, History, Lock, Trash2, Upload } from "lucide-react";
import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { formatBytes, truncateHash } from "@/components/library/formatters";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { ApiError, documentsApi } from "@/lib/api-client";
import type { DocumentDetail, Project } from "@/types/api";

const TEXT_PREVIEW_SOURCES = new Set(["txt", "markdown", "csv", "json"]);

interface DocumentInspectorPanelProps {
  documentId: string;
  projects: Project[];
  onUpdated: () => void;
  onDeleted: () => void;
}

export function DocumentInspectorPanel({
  documentId,
  projects,
  onUpdated,
  onDeleted,
}: DocumentInspectorPanelProps) {
  const detailQuery = useQuery({
    queryKey: ["documents", "detail", documentId],
    queryFn: () => documentsApi.get(documentId),
  });

  if (detailQuery.isPending) {
    return (
      <Card>
        <CardContent className="py-10 text-center text-sm text-[var(--muted)]">
          Loading document details...
        </CardContent>
      </Card>
    );
  }

  if (detailQuery.isError || !detailQuery.data) {
    return (
      <Card>
        <CardContent>
          <Alert variant="error">Failed to load document details.</Alert>
        </CardContent>
      </Card>
    );
  }

  const doc = detailQuery.data;
  return (
    <DocumentInspectorBody
      key={`${doc.id}-${doc.updated_at}`}
      doc={doc}
      projects={projects}
      onUpdated={() => {
        detailQuery.refetch();
        onUpdated();
      }}
      onDeleted={onDeleted}
    />
  );
}

function DocumentInspectorBody({
  doc,
  projects,
  onUpdated,
  onDeleted,
}: {
  doc: DocumentDetail;
  projects: Project[];
  onUpdated: () => void;
  onDeleted: () => void;
}) {
  const versionFileRef = useRef<HTMLInputElement>(null);
  const [title, setTitle] = useState(doc.title);
  const [projectId, setProjectId] = useState(doc.project_id ?? "");
  const [isConfidential, setIsConfidential] = useState(doc.is_confidential);
  const [savingMeta, setSavingMeta] = useState(false);
  const [uploadingVersion, setUploadingVersion] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [actionSuccess, setActionSuccess] = useState<string | null>(null);

  const isTextPreviewable = TEXT_PREVIEW_SOURCES.has(doc.source_type);
  const isPdfPreviewable = doc.source_type === "pdf";

  const contentQuery = useQuery({
    queryKey: ["documents", "content", doc.id, doc.content_hash],
    queryFn: async () => {
      const { blob, contentType } = await documentsApi.getContent(doc.id);
      const text = isTextPreviewable ? await blob.text() : null;
      return { blob, contentType, text };
    },
  });

  const contentBlob = contentQuery.data?.blob ?? null;
  const pdfBlobUrl = useMemo(() => {
    if (!isPdfPreviewable || !contentBlob) return null;
    return URL.createObjectURL(contentBlob);
  }, [isPdfPreviewable, contentBlob]);

  useEffect(() => {
    return () => {
      if (pdfBlobUrl) {
        URL.revokeObjectURL(pdfBlobUrl);
      }
    };
  }, [pdfBlobUrl]);

  function handleDownload() {
    const blob = contentQuery.data?.blob;
    if (!blob) return;
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = doc.title;
    link.click();
    URL.revokeObjectURL(url);
  }

  async function handleSaveMetadata(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setActionError(null);
    setActionSuccess(null);
    setSavingMeta(true);
    try {
      await documentsApi.update(doc.id, {
        title: title.trim(),
        project_id: projectId || null,
        is_confidential: isConfidential,
      });
      setActionSuccess("Metadata updated.");
      onUpdated();
    } catch (err) {
      setActionError(err instanceof ApiError ? err.message : "Failed to update metadata.");
    } finally {
      setSavingMeta(false);
    }
  }

  async function handleUploadNewVersion(file: File) {
    setActionError(null);
    setActionSuccess(null);
    setUploadingVersion(true);
    try {
      const updated = await documentsApi.uploadVersion(doc.id, file);
      setActionSuccess(`Uploaded version v${updated.current_version}.`);
      onUpdated();
    } catch (err) {
      setActionError(err instanceof ApiError ? err.message : "Failed to upload new version.");
    } finally {
      setUploadingVersion(false);
      if (versionFileRef.current) {
        versionFileRef.current.value = "";
      }
    }
  }

  async function handleDelete() {
    setActionError(null);
    setDeleting(true);
    try {
      await documentsApi.remove(doc.id);
      onDeleted();
    } catch (err) {
      setActionError(err instanceof ApiError ? err.message : "Failed to delete document.");
      setDeleting(false);
    }
  }

  return (
    <Card>
      <CardHeader className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <CardTitle className="truncate">{doc.title}</CardTitle>
            <Badge variant="info">v{doc.current_version}</Badge>
            <Badge variant="default">{doc.source_type}</Badge>
            {doc.is_confidential ? (
              <Badge variant="warning">
                <Lock className="mr-1 h-3 w-3" />
                Confidential
              </Badge>
            ) : null}
          </div>
          <CardDescription className="mt-1 font-mono text-[11px]">
            SHA-256: {truncateHash(doc.content_hash)} · {formatBytes(doc.file_size_bytes)} · Status:{" "}
            {doc.index_status}
          </CardDescription>
        </div>

        <div className="flex items-center gap-2">
          <Button
            type="button"
            variant="secondary"
            size="sm"
            disabled={!contentQuery.data?.blob}
            onClick={handleDownload}
          >
            <Download className="h-3.5 w-3.5" />
            Download
          </Button>
          {!confirmDelete ? (
            <Button
              type="button"
              variant="danger"
              size="sm"
              onClick={() => setConfirmDelete(true)}
            >
              <Trash2 className="h-3.5 w-3.5" />
              Delete
            </Button>
          ) : (
            <div className="flex items-center gap-1.5">
              <Button
                type="button"
                variant="danger"
                size="sm"
                isLoading={deleting}
                onClick={handleDelete}
              >
                Confirm Delete
              </Button>
              <Button
                type="button"
                variant="ghost"
                size="sm"
                onClick={() => setConfirmDelete(false)}
              >
                Cancel
              </Button>
            </div>
          )}
        </div>
      </CardHeader>

      <CardContent className="space-y-6">
        {actionError ? <Alert variant="error">{actionError}</Alert> : null}
        {actionSuccess ? <Alert variant="success">{actionSuccess}</Alert> : null}

        <form onSubmit={handleSaveMetadata} className="space-y-3">
          <div className="grid gap-3 sm:grid-cols-2">
            <Input
              id="inspector-title"
              label="Title"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              required
            />
            <div className="space-y-1.5">
              <label
                htmlFor="inspector-project"
                className="block text-sm font-medium text-[var(--foreground)]"
              >
                Project
              </label>
              <select
                id="inspector-project"
                value={projectId}
                onChange={(e) => setProjectId(e.target.value)}
                className="h-10 w-full rounded-lg border border-[var(--border)] bg-[var(--surface)] px-3 text-sm text-[var(--foreground)]"
              >
                <option value="">Unassigned</option>
                {projects.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </select>
            </div>
          </div>

          <div className="flex items-center justify-between">
            <label className="flex cursor-pointer items-center gap-2 text-xs text-[var(--muted)]">
              <input
                type="checkbox"
                checked={isConfidential}
                onChange={(e) => setIsConfidential(e.target.checked)}
                className="h-4 w-4 accent-blue-600"
              />
              Confidential document
            </label>
            <Button type="submit" size="sm" isLoading={savingMeta}>
              Save Metadata
            </Button>
          </div>
        </form>

        <div className="space-y-2 border-t border-[var(--border)] pt-4">
          <div className="flex items-center justify-between">
            <span className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-[var(--muted)]">
              <Eye className="h-3.5 w-3.5" />
              Content Preview
            </span>
          </div>

          {contentQuery.isPending ? (
            <p className="text-xs text-[var(--muted)]">Loading content preview...</p>
          ) : contentQuery.isError ? (
            <Alert variant="error">Could not load document content preview.</Alert>
          ) : isTextPreviewable && contentQuery.data?.text !== null ? (
            <pre className="max-h-72 overflow-auto rounded-lg border border-[var(--border)] bg-[var(--background)] p-3 font-mono text-xs text-[var(--foreground)] whitespace-pre-wrap">
              {contentQuery.data.text}
            </pre>
          ) : isPdfPreviewable && pdfBlobUrl ? (
            <iframe
              title={doc.title}
              src={pdfBlobUrl}
              className="h-80 w-full rounded-lg border border-[var(--border)] bg-white"
            />
          ) : (
            <div className="rounded-lg border border-[var(--border)] bg-[var(--surface-elevated)] p-3 text-xs text-[var(--muted)]">
              Inline browser preview is disabled for <span className="text-white">{doc.source_type}</span>{" "}
              files. Use the Download button above to inspect safely locally.
            </div>
          )}
        </div>

        <div className="space-y-3 border-t border-[var(--border)] pt-4">
          <div className="flex items-center justify-between">
            <span className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-[var(--muted)]">
              <History className="h-3.5 w-3.5" />
              Version History ({doc.versions.length})
            </span>

            <div>
              <input
                ref={versionFileRef}
                id="upload-new-version-input"
                type="file"
                className="hidden"
                onChange={(e) => {
                  const file = e.target.files?.[0];
                  if (file) {
                    void handleUploadNewVersion(file);
                  }
                }}
              />
              <Button
                type="button"
                variant="secondary"
                size="sm"
                isLoading={uploadingVersion}
                onClick={() => versionFileRef.current?.click()}
              >
                <Upload className="h-3.5 w-3.5" />
                Upload New Version
              </Button>
            </div>
          </div>

          <div className="space-y-1.5">
            {doc.versions.map((ver) => (
              <div
                key={ver.id}
                className="flex items-center justify-between rounded-lg border border-[var(--border)] bg-[var(--surface-elevated)]/60 px-3 py-2 text-xs"
              >
                <div className="flex items-center gap-2">
                  <span className="font-semibold text-white">v{ver.version}</span>
                  {ver.is_current ? <Badge variant="success">Current</Badge> : null}
                  <span className="font-mono text-[var(--muted)]">
                    {truncateHash(ver.content_hash)}
                  </span>
                </div>
                <span className="text-[var(--muted)]">
                  {new Date(ver.created_at).toLocaleString()}
                </span>
              </div>
            ))}
          </div>
        </div>
      </CardContent>
    </Card>
  );
}
