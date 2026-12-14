"use client";

import { useQuery } from "@tanstack/react-query";
import {
  Brain,
  Cpu,
  Database,
  FolderOpen,
  ListTodo,
  Lock,
  MessageSquare,
  ShieldCheck,
  UserCheck,
} from "lucide-react";
import Link from "next/link";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { auditApi, documentsApi, healthApi, projectsApi } from "@/lib/api-client";
import { useAuthStore } from "@/stores/auth-store";

export default function DashboardPage() {
  const user = useAuthStore((state) => state.user);

  const healthQuery = useQuery({
    queryKey: ["health", "ready"],
    queryFn: healthApi.ready,
  });

  const aiHealthQuery = useQuery({
    queryKey: ["health", "ai"],
    queryFn: healthApi.ai,
  });

  const projectsQuery = useQuery({
    queryKey: ["projects", "summary"],
    queryFn: () => projectsApi.list(),
  });

  const documentsQuery = useQuery({
    queryKey: ["documents", "summary"],
    queryFn: () => documentsApi.list({ limit: 1 }),
  });

  const auditQuery = useQuery({
    queryKey: ["audit", "recent"],
    queryFn: () => auditApi.list({ limit: 8, offset: 0 }),
  });

  return (
    <div className="mx-auto max-w-6xl space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-white">
            Welcome, {user?.full_name || user?.email}
          </h1>
          <p className="mt-1 text-sm text-[var(--muted)]">
            Authenticated local-first workspace. Identity, Projects, Knowledge Library, and AI
            Workspace are active.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Link
            href="/workspace"
            className="inline-flex items-center gap-1.5 rounded-lg border border-blue-500/40 bg-blue-600 px-3.5 py-2 text-xs font-medium text-white hover:bg-blue-500"
          >
            <MessageSquare className="h-3.5 w-3.5" />
            Open AI Workspace
          </Link>
          <Link
            href="/library"
            className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--border)] bg-[var(--surface)] px-3.5 py-2 text-xs font-medium text-white hover:bg-[var(--surface-elevated)]"
          >
            <FolderOpen className="h-3.5 w-3.5" />
            Knowledge Library
          </Link>
          <Link
            href="/memories"
            className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--border)] bg-[var(--surface)] px-3.5 py-2 text-xs font-medium text-white hover:bg-[var(--surface-elevated)]"
          >
            <Brain className="h-3.5 w-3.5" />
            Memory Center
          </Link>
          <Link
            href="/actions"
            className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--border)] bg-[var(--surface)] px-3.5 py-2 text-xs font-medium text-white hover:bg-[var(--surface-elevated)]"
          >
            <ListTodo className="h-3.5 w-3.5" />
            Action Center
          </Link>
          <Link
            href="/settings"
            className="rounded-lg border border-[var(--border)] bg-[var(--surface)] px-3.5 py-2 text-xs font-medium text-white hover:bg-[var(--surface-elevated)]"
          >
            Security & Audit
          </Link>
        </div>
      </div>

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <Card>
          <CardContent className="flex items-start gap-3">
            <UserCheck className="mt-0.5 h-5 w-5 text-blue-400" />
            <div>
              <p className="text-xs text-[var(--muted)]">Active Identity</p>
              <p className="mt-1 text-sm font-medium text-white">{user?.email}</p>
              <Badge className="mt-2" variant={user?.role === "admin" ? "info" : "default"}>
                Role: {user?.role}
              </Badge>
            </div>
          </CardContent>
        </Card>

        <Card>
          <CardContent className="flex items-start gap-3">
            <FolderOpen className="mt-0.5 h-5 w-5 text-cyan-400" />
            <div>
              <p className="text-xs text-[var(--muted)]">Knowledge Library</p>
              <p className="mt-1 text-sm font-medium text-white">
                {documentsQuery.data ? `${documentsQuery.data.total} documents` : "Loading..."}
              </p>
              <Badge className="mt-2" variant="info">
                {projectsQuery.data ? `${projectsQuery.data.total} projects` : "..."}
              </Badge>
            </div>
          </CardContent>
        </Card>

        <Card>
          <CardContent className="flex items-start gap-3">
            <Database className="mt-0.5 h-5 w-5 text-emerald-400" />
            <div>
              <p className="text-xs text-[var(--muted)]">Canonical Store</p>
              <p className="mt-1 text-sm font-medium text-white">PostgreSQL 16</p>
              <Badge
                className="mt-2"
                variant={healthQuery.isSuccess ? "success" : "warning"}
              >
                {healthQuery.isSuccess ? "Healthy" : "Checking"}
              </Badge>
            </div>
          </CardContent>
        </Card>

        <Card>
          <CardContent className="flex items-start gap-3">
            <Lock className="mt-0.5 h-5 w-5 text-amber-400" />
            <div>
              <p className="text-xs text-[var(--muted)]">Security & Audit</p>
              <p className="mt-1 text-sm font-medium text-white">
                {auditQuery.data ? `${auditQuery.data.total} events` : "Loading..."}
              </p>
              <Badge className="mt-2" variant="success">
                <ShieldCheck className="mr-1 h-3 w-3" />
                Outbox + Redaction
              </Badge>
            </div>
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardContent className="flex flex-wrap items-center justify-between gap-4 py-4">
          <div className="flex items-center gap-3">
            <Cpu className="h-5 w-5 text-blue-400" />
            <div>
              <p className="text-sm font-medium text-white">Hybrid RAG & Local AI Runtime</p>
              <p className="text-xs text-[var(--muted)]">
                PostgreSQL FTS lexical retrieval is always active; Qdrant vectors & Ollama local
                models layer in seamlessly when available.
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2 text-xs">
            <Badge variant={aiHealthQuery.data?.qdrant.reachable ? "success" : "warning"}>
              Qdrant:{" "}
              {aiHealthQuery.isPending
                ? "Checking"
                : aiHealthQuery.data?.qdrant.reachable
                  ? `Ready (${aiHealthQuery.data.qdrant.points_count ?? 0} vectors)`
                  : "Offline"}
            </Badge>
            <Badge
              variant={
                aiHealthQuery.data?.ollama.reachable &&
                aiHealthQuery.data.ollama.embed_model_available &&
                aiHealthQuery.data.ollama.chat_model_available
                  ? "success"
                  : "warning"
              }
            >
              Ollama:{" "}
              {aiHealthQuery.isPending
                ? "Checking"
                : !aiHealthQuery.data?.ollama.reachable
                  ? "Offline (FTS fallback)"
                  : aiHealthQuery.data.ollama.embed_model_available &&
                      aiHealthQuery.data.ollama.chat_model_available
                    ? `${aiHealthQuery.data.ollama.embed_model} + ${aiHealthQuery.data.ollama.chat_model}`
                    : "Reachable (pull model)"}
            </Badge>
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Recent Security & Authentication Activity</CardTitle>
          <CardDescription>
            Live records from PostgreSQL audit_logs scoped by your RBAC role
          </CardDescription>
        </CardHeader>
        <CardContent>
          {auditQuery.isPending ? (
            <p className="text-sm text-[var(--muted)]">Loading audit trail...</p>
          ) : auditQuery.isError ? (
            <p className="text-sm text-red-400">Failed to load audit events.</p>
          ) : auditQuery.data.items.length === 0 ? (
            <p className="text-sm text-[var(--muted)]">No audit events recorded yet.</p>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-sm">
                <thead>
                  <tr className="border-b border-[var(--border)] text-xs text-[var(--muted)]">
                    <th className="pb-2 pr-4 font-medium">Action</th>
                    <th className="pb-2 pr-4 font-medium">Resource</th>
                    <th className="pb-2 pr-4 font-medium">Outcome</th>
                    <th className="pb-2 font-medium">Timestamp</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--border)]/60">
                  {auditQuery.data.items.map((entry) => (
                    <tr key={entry.id}>
                      <td className="py-2.5 pr-4 font-mono text-xs text-white">{entry.action}</td>
                      <td className="py-2.5 pr-4 text-xs text-[var(--muted)]">
                        {entry.resource_type}
                        {entry.resource_id ? ` · ${entry.resource_id.slice(0, 8)}...` : ""}
                      </td>
                      <td className="py-2.5 pr-4">
                        <Badge variant={entry.outcome === "success" ? "success" : "danger"}>
                          {entry.outcome}
                        </Badge>
                      </td>
                      <td className="py-2.5 text-xs text-[var(--muted)]">
                        {new Date(entry.timestamp).toLocaleString()}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
