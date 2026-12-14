"use client";

import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { auditApi } from "@/lib/api-client";
import { useAuthStore } from "@/stores/auth-store";

const ACTION_FILTERS = [
  { value: "", label: "All actions" },
  { value: "auth.register", label: "auth.register" },
  { value: "auth.login", label: "auth.login" },
  { value: "auth.logout", label: "auth.logout" },
  { value: "project.create", label: "project.create" },
  { value: "project.update", label: "project.update" },
  { value: "project.delete", label: "project.delete" },
  { value: "document.upload", label: "document.upload" },
  { value: "document.version_create", label: "document.version_create" },
  { value: "document.reindex", label: "document.reindex" },
  { value: "document.indexed", label: "document.indexed" },
  { value: "document.index_failed", label: "document.index_failed" },
  { value: "document.update", label: "document.update" },
  { value: "document.delete", label: "document.delete" },
  { value: "chat.turn_start", label: "chat.turn_start" },
  { value: "chat.prompt_injection_flagged", label: "chat.prompt_injection_flagged" },
  { value: "conversation.delete", label: "conversation.delete" },
  { value: "memory.create", label: "memory.create" },
  { value: "memory.update", label: "memory.update" },
  { value: "memory.supersede", label: "memory.supersede" },
  { value: "memory.merge", label: "memory.merge" },
  { value: "memory.export", label: "memory.export" },
  { value: "memory.delete", label: "memory.delete" },
  { value: "memory.purge_all", label: "memory.purge_all" },
  { value: "action.proposed", label: "action.proposed" },
  { value: "action.approved", label: "action.approved" },
  { value: "action.rejected", label: "action.rejected" },
  { value: "action.executed", label: "action.executed" },
  { value: "task.create", label: "task.create" },
  { value: "task.update", label: "task.update" },
  { value: "task.delete", label: "task.delete" },
] as const;

const PAGE_SIZE = 10;

export default function SettingsSecurityPage() {
  const user = useAuthStore((state) => state.user);
  const [actionFilter, setActionFilter] = useState("");
  const [offset, setOffset] = useState(0);

  const auditQuery = useQuery({
    queryKey: ["audit", "list", actionFilter, offset],
    queryFn: () =>
      auditApi.list({
        action: actionFilter || undefined,
        limit: PAGE_SIZE,
        offset,
      }),
  });

  const total = auditQuery.data?.total ?? 0;
  const hasPrev = offset > 0;
  const hasNext = offset + PAGE_SIZE < total;

  return (
    <div className="mx-auto max-w-6xl space-y-6">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight text-white">Settings & Security</h1>
        <p className="mt-1 text-sm text-[var(--muted)]">
          Manage your active session profile, RBAC role scope, and inspect security audit logs.
        </p>
      </div>

      <Card>
        <CardHeader>
          <CardTitle>Authenticated Profile & Role Scope</CardTitle>
          <CardDescription>
            Authorization checks are enforced in FastAPI middleware outside any LLM context.
          </CardDescription>
        </CardHeader>
        <CardContent className="grid gap-4 sm:grid-cols-3">
          <div>
            <p className="text-xs text-[var(--muted)]">User ID</p>
            <p className="mt-1 font-mono text-xs text-white">{user?.id}</p>
          </div>
          <div>
            <p className="text-xs text-[var(--muted)]">Email</p>
            <p className="mt-1 text-sm text-white">{user?.email}</p>
          </div>
          <div>
            <p className="text-xs text-[var(--muted)]">Assigned Role</p>
            <div className="mt-1 flex items-center gap-2">
              <Badge variant={user?.role === "admin" ? "info" : "default"}>{user?.role}</Badge>
              <span className="text-xs text-[var(--muted)]">
                {user?.role === "admin"
                  ? "Can view system-wide audit logs"
                  : "Scoped strictly to own resources"}
              </span>
            </div>
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader className="flex flex-wrap items-center justify-between gap-4 sm:flex-row">
          <div>
            <CardTitle>Security Audit Explorer</CardTitle>
            <CardDescription>
              Filter append-only security events persisted in PostgreSQL
            </CardDescription>
          </div>
          <div className="flex items-center gap-2">
            <label htmlFor="action-filter" className="text-xs text-[var(--muted)]">
              Action:
            </label>
            <select
              id="action-filter"
              value={actionFilter}
              onChange={(e) => {
                setActionFilter(e.target.value);
                setOffset(0);
              }}
              className="h-9 rounded-lg border border-[var(--border)] bg-[var(--surface-elevated)] px-3 text-xs text-white focus:outline-none focus:ring-2 focus:ring-blue-500"
            >
              {ACTION_FILTERS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          </div>
        </CardHeader>
        <CardContent>
          {auditQuery.isPending ? (
            <p className="text-sm text-[var(--muted)]">Loading audit records...</p>
          ) : auditQuery.isError ? (
            <p className="text-sm text-red-400">Unable to load audit logs.</p>
          ) : auditQuery.data.items.length === 0 ? (
            <p className="text-sm text-[var(--muted)]">No matching audit records found.</p>
          ) : (
            <div className="space-y-4">
              <div className="overflow-x-auto">
                <table className="w-full text-left text-sm">
                  <thead>
                    <tr className="border-b border-[var(--border)] text-xs text-[var(--muted)]">
                      <th className="pb-2 pr-4 font-medium">Timestamp</th>
                      <th className="pb-2 pr-4 font-medium">Action</th>
                      <th className="pb-2 pr-4 font-medium">Resource</th>
                      <th className="pb-2 pr-4 font-medium">Outcome</th>
                      <th className="pb-2 font-medium">Details</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[var(--border)]/60">
                    {auditQuery.data.items.map((item) => (
                      <tr key={item.id}>
                        <td className="py-2.5 pr-4 text-xs text-[var(--muted)]">
                          {new Date(item.timestamp).toLocaleString()}
                        </td>
                        <td className="py-2.5 pr-4 font-mono text-xs text-white">{item.action}</td>
                        <td className="py-2.5 pr-4 text-xs text-[var(--muted)]">
                          {item.resource_type}
                        </td>
                        <td className="py-2.5 pr-4">
                          <Badge variant={item.outcome === "success" ? "success" : "danger"}>
                            {item.outcome}
                          </Badge>
                        </td>
                        <td className="py-2.5 font-mono text-[11px] text-[var(--muted)]">
                          {item.details_json ? JSON.stringify(item.details_json) : "—"}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              <div className="flex items-center justify-between border-t border-[var(--border)] pt-3 text-xs text-[var(--muted)]">
                <span>
                  Showing {offset + 1}–{Math.min(offset + PAGE_SIZE, total)} of {total}
                </span>
                <div className="flex gap-2">
                  <Button
                    variant="secondary"
                    size="sm"
                    disabled={!hasPrev}
                    onClick={() => setOffset((prev) => Math.max(0, prev - PAGE_SIZE))}
                  >
                    Previous
                  </Button>
                  <Button
                    variant="secondary"
                    size="sm"
                    disabled={!hasNext}
                    onClick={() => setOffset((prev) => prev + PAGE_SIZE)}
                  >
                    Next
                  </Button>
                </div>
              </div>
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
