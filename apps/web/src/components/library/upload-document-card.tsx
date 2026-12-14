"use client";

import { FileUp } from "lucide-react";
import { useRef, useState, type DragEvent, type FormEvent } from "react";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { ApiError, documentsApi } from "@/lib/api-client";
import { cn } from "@/lib/cn";
import type { DocumentDetail, Project } from "@/types/api";

const ACCEPTED_EXTENSIONS = ".pdf,.docx,.txt,.md,.csv,.json,.html,.htm,.pptx";

interface UploadDocumentCardProps {
  projects: Project[];
  defaultProjectId: string | null;
  onUploaded: (doc: DocumentDetail) => void;
}

export function UploadDocumentCard({
  projects,
  defaultProjectId,
  onUploaded,
}: UploadDocumentCardProps) {
  const fileInputRef = useRef<HTMLInputElement>(null);
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [title, setTitle] = useState("");
  const [projectId, setProjectId] = useState<string>(defaultProjectId ?? "");
  const [isConfidential, setIsConfidential] = useState(false);
  const [isDragging, setIsDragging] = useState(false);
  const [isUploading, setIsUploading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);

  const effectiveProjectId = projectId || defaultProjectId || "";

  function handleDrop(event: DragEvent<HTMLDivElement>) {
    event.preventDefault();
    setIsDragging(false);
    const dropped = event.dataTransfer.files[0];
    if (dropped) {
      setSelectedFile(dropped);
      setError(null);
      setSuccessMsg(null);
    }
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    setSuccessMsg(null);

    if (!selectedFile) {
      setError("Please select a file to upload.");
      return;
    }

    setIsUploading(true);
    try {
      const created = await documentsApi.upload({
        file: selectedFile,
        projectId: effectiveProjectId || null,
        title: title.trim() || undefined,
        isConfidential,
      });
      setSelectedFile(null);
      setTitle("");
      setIsConfidential(false);
      if (fileInputRef.current) {
        fileInputRef.current.value = "";
      }
      setSuccessMsg(`Uploaded "${created.title}" (SHA-256 ${created.content_hash.slice(0, 8)}...).`);
      onUploaded(created);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Upload failed.");
    } finally {
      setIsUploading(false);
    }
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>Upload Document</CardTitle>
        <CardDescription>
          Supported: PDF, DOCX, TXT, Markdown, CSV, JSON, HTML, PPTX (SHA-256 deduplicated)
        </CardDescription>
      </CardHeader>
      <CardContent>
        <form onSubmit={handleSubmit} className="space-y-4">
          {error ? <Alert variant="error">{error}</Alert> : null}
          {successMsg ? <Alert variant="success">{successMsg}</Alert> : null}

          <div
            onDragOver={(e) => {
              e.preventDefault();
              setIsDragging(true);
            }}
            onDragLeave={() => setIsDragging(false)}
            onDrop={handleDrop}
            onClick={() => fileInputRef.current?.click()}
            className={cn(
              "flex cursor-pointer flex-col items-center justify-center rounded-lg border-2 border-dashed p-5 text-center transition-colors",
              isDragging
                ? "border-blue-500 bg-blue-500/10"
                : "border-[var(--border)] bg-[var(--surface-elevated)]/60 hover:border-blue-500/60",
            )}
          >
            <FileUp className="h-6 w-6 text-blue-400" />
            <p className="mt-2 text-sm font-medium text-white">
              {selectedFile ? selectedFile.name : "Drop a file here or click to browse"}
            </p>
            <p className="mt-0.5 text-xs text-[var(--muted)]">
              {selectedFile
                ? `${(selectedFile.size / 1024).toFixed(1)} KB ready`
                : "Stored locally with immutable version snapshots and outbox indexing"}
            </p>
            <input
              ref={fileInputRef}
              id="document-upload-input"
              type="file"
              accept={ACCEPTED_EXTENSIONS}
              className="hidden"
              onChange={(e) => {
                const file = e.target.files?.[0] ?? null;
                setSelectedFile(file);
                setError(null);
                setSuccessMsg(null);
              }}
            />
          </div>

          <div className="grid gap-3 sm:grid-cols-2">
            <Input
              id="document-title"
              label="Custom title (optional)"
              placeholder="Defaults to original filename"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
            />

            <div className="space-y-1.5">
              <label
                htmlFor="upload-project-select"
                className="block text-sm font-medium text-[var(--foreground)]"
              >
                Assign to project
              </label>
              <select
                id="upload-project-select"
                value={effectiveProjectId}
                onChange={(e) => setProjectId(e.target.value)}
                className="h-10 w-full rounded-lg border border-[var(--border)] bg-[var(--surface)] px-3 text-sm text-[var(--foreground)] focus:outline-none focus:ring-2 focus:ring-blue-500/70"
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

          <div className="flex flex-wrap items-center justify-between gap-3">
            <label className="flex cursor-pointer items-center gap-2 text-xs text-[var(--muted)]">
              <input
                type="checkbox"
                checked={isConfidential}
                onChange={(e) => setIsConfidential(e.target.checked)}
                className="h-4 w-4 rounded border-[var(--border)] bg-[var(--surface)] accent-blue-600"
              />
              Mark as confidential
            </label>

            <Button type="submit" isLoading={isUploading} disabled={!selectedFile}>
              Upload Document
            </Button>
          </div>
        </form>
      </CardContent>
    </Card>
  );
}
