"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { FileText, Lock, Search } from "lucide-react";
import { useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { DocumentInspectorPanel } from "@/components/library/document-inspector-panel";
import { formatBytes, truncateHash } from "@/components/library/formatters";
import { ProjectSidebarPanel } from "@/components/library/project-sidebar-panel";
import { UploadDocumentCard } from "@/components/library/upload-document-card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { documentsApi, projectsApi } from "@/lib/api-client";
import { cn } from "@/lib/cn";

const SOURCE_TYPE_OPTIONS = [
  { value: "", label: "All types" },
  { value: "pdf", label: "PDF" },
  { value: "markdown", label: "Markdown" },
  { value: "txt", label: "TXT" },
  { value: "docx", label: "DOCX" },
  { value: "json", label: "JSON" },
  { value: "csv", label: "CSV" },
  { value: "html", label: "HTML" },
  { value: "pptx", label: "PPTX" },
] as const;

const PAGE_SIZE = 15;

function KnowledgeLibraryContent() {
  const queryClient = useQueryClient();
  const searchParams = useSearchParams();
  const [selectedProjectId, setSelectedProjectId] = useState<string | null>(null);
  const [sourceTypeFilter, setSourceTypeFilter] = useState("");
  const [searchText, setSearchText] = useState("");
  const [offset, setOffset] = useState(0);
  const [selectedDocumentId, setSelectedDocumentId] = useState<string | null>(() =>
    searchParams.get("doc"),
  );

  const projectsQuery = useQuery({
    queryKey: ["projects", "list"],
    queryFn: () => projectsApi.list(),
  });

  const documentsQuery = useQuery({
    queryKey: ["documents", "list", selectedProjectId, sourceTypeFilter, searchText, offset],
    queryFn: () =>
      documentsApi.list({
        projectId: selectedProjectId ?? undefined,
        sourceType: sourceTypeFilter || undefined,
        q: searchText.trim() || undefined,
        limit: PAGE_SIZE,
        offset,
      }),
  });

  function invalidateLibrary() {
    void queryClient.invalidateQueries({ queryKey: ["projects"] });
    void queryClient.invalidateQueries({ queryKey: ["documents"] });
    void queryClient.invalidateQueries({ queryKey: ["audit"] });
  }

  const projects = projectsQuery.data?.items ?? [];
  const documents = documentsQuery.data?.items ?? [];
  const totalDocs = documentsQuery.data?.total ?? 0;
  const projectMap = new Map(projects.map((p) => [p.id, p.name]));

  return (
    <div className="mx-auto max-w-7xl space-y-6">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight text-white">Knowledge Library</h1>
        <p className="mt-1 text-sm text-[var(--muted)]">
          Organize project workspaces, upload versioned files with SHA-256 deduplication, and
          inspect source content.
        </p>
      </div>

      <div className="grid gap-6 lg:grid-cols-12">
        <div className="space-y-6 lg:col-span-4">
          <ProjectSidebarPanel
            projects={projects}
            selectedProjectId={selectedProjectId}
            onSelectProject={(pid) => {
              setSelectedProjectId(pid);
              setOffset(0);
            }}
            onProjectsChanged={invalidateLibrary}
          />
        </div>

        <div className="space-y-6 lg:col-span-8">
          <UploadDocumentCard
            projects={projects}
            defaultProjectId={selectedProjectId}
            onUploaded={(created) => {
              setSelectedDocumentId(created.id);
              invalidateLibrary();
            }}
          />

          <Card>
            <CardHeader className="flex flex-wrap items-center justify-between gap-3 sm:flex-row">
              <div>
                <CardTitle>
                  {selectedProjectId
                    ? `Documents · ${projectMap.get(selectedProjectId) ?? "Project"}`
                    : "All Indexed Documents"}
                </CardTitle>
                <CardDescription>
                  {totalDocs} {totalDocs === 1 ? "document" : "documents"} in current scope
                </CardDescription>
              </div>

              <div className="flex flex-wrap items-center gap-2">
                <div className="relative">
                  <Search className="pointer-events-none absolute top-2.5 left-2.5 h-3.5 w-3.5 text-[var(--muted)]" />
                  <input
                    type="search"
                    aria-label="Search documents"
                    placeholder="Filter by title..."
                    value={searchText}
                    onChange={(e) => {
                      setSearchText(e.target.value);
                      setOffset(0);
                    }}
                    className="h-9 rounded-lg border border-[var(--border)] bg-[var(--surface-elevated)] pr-3 pl-8 text-xs text-white placeholder:text-[var(--muted)] focus:outline-none focus:ring-2 focus:ring-blue-500"
                  />
                </div>

                <select
                  aria-label="Filter by source type"
                  value={sourceTypeFilter}
                  onChange={(e) => {
                    setSourceTypeFilter(e.target.value);
                    setOffset(0);
                  }}
                  className="h-9 rounded-lg border border-[var(--border)] bg-[var(--surface-elevated)] px-3 text-xs text-white focus:outline-none focus:ring-2 focus:ring-blue-500"
                >
                  {SOURCE_TYPE_OPTIONS.map((opt) => (
                    <option key={opt.value} value={opt.value}>
                      {opt.label}
                    </option>
                  ))}
                </select>
              </div>
            </CardHeader>

            <CardContent>
              {documentsQuery.isPending ? (
                <p className="text-sm text-[var(--muted)]">Loading documents...</p>
              ) : documentsQuery.isError ? (
                <p className="text-sm text-red-400">Unable to load documents.</p>
              ) : documents.length === 0 ? (
                <div className="rounded-lg border border-dashed border-[var(--border)] p-8 text-center">
                  <FileText className="mx-auto h-8 w-8 text-[var(--muted)]" />
                  <p className="mt-2 text-sm font-medium text-white">No documents found</p>
                  <p className="mt-1 text-xs text-[var(--muted)]">
                    Upload a document above to populate your Knowledge Library.
                  </p>
                </div>
              ) : (
                <div className="space-y-4">
                  <div className="overflow-x-auto">
                    <table className="w-full text-left text-sm">
                      <thead>
                        <tr className="border-b border-[var(--border)] text-xs text-[var(--muted)]">
                          <th className="pb-2 pr-3 font-medium">Title</th>
                          <th className="pb-2 pr-3 font-medium">Type</th>
                          <th className="pb-2 pr-3 font-medium">Version</th>
                          <th className="pb-2 pr-3 font-medium">Size</th>
                          <th className="pb-2 pr-3 font-medium">SHA-256</th>
                          <th className="pb-2 font-medium">Status</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-[var(--border)]/60">
                        {documents.map((doc) => {
                          const isSelected = selectedDocumentId === doc.id;
                          return (
                            <tr
                              key={doc.id}
                              onClick={() => setSelectedDocumentId(doc.id)}
                              className={cn(
                                "cursor-pointer transition-colors",
                                isSelected ? "bg-blue-600/10" : "hover:bg-white/5",
                              )}
                            >
                              <td className="py-2.5 pr-3">
                                <div className="flex items-center gap-2">
                                  <span className="font-medium text-white">{doc.title}</span>
                                  {doc.is_confidential ? (
                                    <Lock className="h-3.5 w-3.5 text-amber-400" />
                                  ) : null}
                                </div>
                                {doc.project_id && projectMap.has(doc.project_id) ? (
                                  <p className="text-[11px] text-[var(--muted)]">
                                    {projectMap.get(doc.project_id)}
                                  </p>
                                ) : null}
                              </td>
                              <td className="py-2.5 pr-3">
                                <Badge variant="default">{doc.source_type}</Badge>
                              </td>
                              <td className="py-2.5 pr-3">
                                <Badge variant="info">v{doc.current_version}</Badge>
                              </td>
                              <td className="py-2.5 pr-3 text-xs text-[var(--muted)]">
                                {formatBytes(doc.file_size_bytes)}
                              </td>
                              <td className="py-2.5 pr-3 font-mono text-[11px] text-[var(--muted)]">
                                {truncateHash(doc.content_hash)}
                              </td>
                              <td className="py-2.5">
                                <Badge variant="success">{doc.index_status}</Badge>
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>

                  {totalDocs > PAGE_SIZE ? (
                    <div className="flex items-center justify-between border-t border-[var(--border)] pt-3 text-xs text-[var(--muted)]">
                      <span>
                        Showing {offset + 1}–{Math.min(offset + PAGE_SIZE, totalDocs)} of{" "}
                        {totalDocs}
                      </span>
                      <div className="flex gap-2">
                        <Button
                          variant="secondary"
                          size="sm"
                          disabled={offset === 0}
                          onClick={() => setOffset((p) => Math.max(0, p - PAGE_SIZE))}
                        >
                          Previous
                        </Button>
                        <Button
                          variant="secondary"
                          size="sm"
                          disabled={offset + PAGE_SIZE >= totalDocs}
                          onClick={() => setOffset((p) => p + PAGE_SIZE)}
                        >
                          Next
                        </Button>
                      </div>
                    </div>
                  ) : null}
                </div>
              )}
            </CardContent>
          </Card>

          {selectedDocumentId ? (
            <DocumentInspectorPanel
              documentId={selectedDocumentId}
              projects={projects}
              onUpdated={invalidateLibrary}
              onDeleted={() => {
                setSelectedDocumentId(null);
                invalidateLibrary();
              }}
            />
          ) : null}
        </div>
      </div>
    </div>
  );
}

export default function KnowledgeLibraryPage() {
  return (
    <Suspense
      fallback={<div className="p-6 text-sm text-[var(--muted)]">Loading Knowledge Library...</div>}
    >
      <KnowledgeLibraryContent />
    </Suspense>
  );
}
