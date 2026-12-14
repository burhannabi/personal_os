"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  Brain,
  Clock,
  FolderOpen,
  LayoutDashboard,
  ListTodo,
  LogOut,
  MessageSquare,
  Network,
  ShieldCheck,
} from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useState, type ReactNode } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { authApi, healthApi } from "@/lib/api-client";
import { cn } from "@/lib/cn";
import { useAuthStore } from "@/stores/auth-store";

const NAV_ITEMS = [
  { href: "/", label: "Dashboard", icon: LayoutDashboard, active: true },
  { href: "/workspace", label: "AI Workspace", icon: MessageSquare, active: true },
  { href: "/library", label: "Knowledge Library", icon: FolderOpen, active: true },
  { href: "/memories", label: "Memory Center", icon: Brain, active: true },
  { href: "/actions", label: "Action Center", icon: ListTodo, active: true },
  { href: "/settings", label: "Settings & Security", icon: ShieldCheck, active: true },
] as const;

const UPCOMING_NAV = [
  { label: "Knowledge Graph", icon: Network, tag: "Phase 5" },
  { label: "Timeline", icon: Clock, tag: "Phase 5" },
] as const;

export function AppShell({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const queryClient = useQueryClient();
  const user = useAuthStore((state) => state.user);
  const clearAuth = useAuthStore((state) => state.clearAuth);
  const [signingOut, setSigningOut] = useState(false);

  const healthQuery = useQuery({
    queryKey: ["health", "ready"],
    queryFn: healthApi.ready,
    refetchInterval: 30_000,
    retry: false,
  });

  async function handleSignOut() {
    setSigningOut(true);
    try {
      await authApi.logout();
    } catch {
      // Clear local credentials even if token already expired server-side.
    } finally {
      clearAuth();
      queryClient.clear();
      setSigningOut(false);
      router.replace("/login");
    }
  }

  return (
    <div className="flex min-h-screen bg-[var(--background)]">
      <aside className="hidden w-64 shrink-0 flex-col border-r border-[var(--border)] bg-[var(--surface)] md:flex">
        <div className="border-b border-[var(--border)] px-5 py-4">
          <div className="flex items-center justify-between">
            <span className="text-sm font-semibold tracking-tight text-white">
              Personal AI OS
            </span>
            <Badge variant="info">Local-First</Badge>
          </div>
          <p className="mt-1 text-xs text-[var(--muted)]">Self-hosted Knowledge OS</p>
        </div>

        <nav className="flex-1 space-y-6 p-3">
          <div className="space-y-1">
            <p className="px-3 text-[11px] font-semibold uppercase tracking-wider text-[var(--muted)]">
              Active Workspace
            </p>
            {NAV_ITEMS.map((item) => {
              const Icon = item.icon;
              const isCurrent = pathname === item.href;
              return (
                <Link
                  key={item.href}
                  href={item.href}
                  className={cn(
                    "flex items-center gap-2.5 rounded-lg px-3 py-2 text-sm font-medium transition-colors",
                    isCurrent
                      ? "bg-blue-600/15 text-blue-300"
                      : "text-[var(--muted)] hover:bg-white/5 hover:text-white",
                  )}
                >
                  <Icon className="h-4 w-4" />
                  <span>{item.label}</span>
                </Link>
              );
            })}
          </div>

          <div className="space-y-1">
            <p className="px-3 text-[11px] font-semibold uppercase tracking-wider text-[var(--muted)]">
              Planned Modules
            </p>
            {UPCOMING_NAV.map((item) => {
              const Icon = item.icon;
              return (
                <div
                  key={item.label}
                  className="flex items-center justify-between rounded-lg px-3 py-2 text-sm text-[var(--muted)]/60"
                >
                  <span className="flex items-center gap-2.5">
                    <Icon className="h-4 w-4" />
                    <span>{item.label}</span>
                  </span>
                  <span className="rounded bg-white/5 px-1.5 py-0.5 text-[10px]">{item.tag}</span>
                </div>
              );
            })}
          </div>
        </nav>

        <div className="border-t border-[var(--border)] p-4">
          <div className="rounded-lg border border-[var(--border)] bg-[var(--surface-elevated)] p-3">
            <div className="flex items-center justify-between gap-2">
              <span className="truncate text-xs font-medium text-white">
                {user?.full_name || user?.email}
              </span>
              <Badge variant={user?.role === "admin" ? "info" : "default"}>
                {user?.role ?? "member"}
              </Badge>
            </div>
            <p className="mt-0.5 truncate text-[11px] text-[var(--muted)]">{user?.email}</p>
            <Button
              variant="secondary"
              size="sm"
              className="mt-3 w-full"
              onClick={handleSignOut}
              isLoading={signingOut}
            >
              <LogOut className="h-3.5 w-3.5" />
              Sign Out
            </Button>
          </div>
        </div>
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-14 items-center justify-between border-b border-[var(--border)] bg-[var(--surface)] px-6">
          <div className="flex items-center gap-4 md:hidden">
            <span className="text-sm font-semibold text-white">Personal AI OS</span>
            <Link href="/" className="text-xs text-[var(--muted)] hover:text-white">
              Dashboard
            </Link>
            <Link href="/workspace" className="text-xs text-[var(--muted)] hover:text-white">
              Workspace
            </Link>
            <Link href="/library" className="text-xs text-[var(--muted)] hover:text-white">
              Library
            </Link>
            <Link href="/memories" className="text-xs text-[var(--muted)] hover:text-white">
              Memories
            </Link>
            <Link href="/actions" className="text-xs text-[var(--muted)] hover:text-white">
              Actions
            </Link>
            <Link href="/settings" className="text-xs text-[var(--muted)] hover:text-white">
              Security
            </Link>
          </div>

          <div className="hidden items-center gap-2 text-xs text-[var(--muted)] md:flex">
            <span>Phase 4 · Multi-Agent Orchestrator, Long-Term Memory & Action Center</span>
          </div>

          <div className="flex items-center gap-3">
            <div className="flex items-center gap-2 rounded-full border border-[var(--border)] bg-[var(--surface-elevated)] px-3 py-1 text-xs">
              <Activity className="h-3.5 w-3.5 text-emerald-400" />
              <span className="text-[var(--muted)]">PostgreSQL:</span>
              {healthQuery.isSuccess && healthQuery.data.checks.database === "ok" ? (
                <span className="font-medium text-emerald-300">Connected</span>
              ) : healthQuery.isPending ? (
                <span className="text-[var(--muted)]">Checking</span>
              ) : (
                <span className="font-medium text-red-300">Unavailable</span>
              )}
            </div>

            <div className="md:hidden">
              <Button
                variant="secondary"
                size="sm"
                onClick={handleSignOut}
                isLoading={signingOut}
              >
                Sign Out
              </Button>
            </div>
          </div>
        </header>

        <main className="flex-1 p-6">{children}</main>
      </div>
    </div>
  );
}
