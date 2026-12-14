"use client";

import {
  AlertTriangle,
  Bot,
  CheckCircle2,
  FileText,
  Loader2,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  User as UserIcon,
} from "lucide-react";
import Link from "next/link";
import { formatPageSpan } from "@/components/library/formatters";
import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/cn";
import type { CitationRef, MessageItem, SseStepEvent, VerificationReport } from "@/types/api";

interface ChatMessageListProps {
  messages: MessageItem[];
  isStreaming: boolean;
  activeSteps: SseStepEvent[];
  streamingContent: string;
  streamingCitations: CitationRef[];
  streamingVerification?: VerificationReport | null;
}

export function ChatMessageList({
  messages,
  isStreaming,
  activeSteps,
  streamingContent,
  streamingCitations,
  streamingVerification,
}: ChatMessageListProps) {
  if (messages.length === 0 && !isStreaming) {
    return (
      <div className="flex flex-1 flex-col items-center justify-center rounded-xl border border-dashed border-[var(--border)] p-10 text-center">
        <Sparkles className="h-8 w-8 text-blue-400" />
        <h3 className="mt-3 text-base font-semibold text-white">Start a Workspace Conversation</h3>
        <p className="mt-1 max-w-md text-xs text-[var(--muted)]">
          Ask about your projects or uploaded documents. Turns persist in PostgreSQL and stream
          real-time execution steps, tokens, and source citations over SSE.
        </p>
      </div>
    );
  }

  return (
    <div className="space-y-4">
      {messages.map((msg) => {
        const isUser = msg.role === "user";
        return (
          <div
            key={msg.id}
            className={cn(
              "rounded-xl border p-4",
              isUser
                ? "border-blue-500/30 bg-blue-950/25"
                : "border-[var(--border)] bg-[var(--surface-elevated)]/70",
            )}
          >
            <div className="mb-2 flex items-center justify-between text-xs text-[var(--muted)]">
              <span className="flex items-center gap-1.5 font-medium text-white">
                {isUser ? (
                  <UserIcon className="h-3.5 w-3.5 text-blue-400" />
                ) : (
                  <Bot className="h-3.5 w-3.5 text-emerald-400" />
                )}
                {isUser ? "You" : "Personal AI OS"}
              </span>
              <span>{new Date(msg.created_at).toLocaleTimeString()}</span>
            </div>

            <div className="whitespace-pre-wrap text-sm leading-relaxed text-[var(--foreground)]">
              {msg.content}
            </div>

            {msg.citations_json && msg.citations_json.length > 0 ? (
              <CitationStrip citations={msg.citations_json} />
            ) : null}

            {!isUser && msg.verification_json ? (
              <VerificationStrip verification={msg.verification_json} />
            ) : null}
          </div>
        );
      })}

      {isStreaming ? (
        <div
          data-testid="streaming-assistant-turn"
          className="rounded-xl border border-blue-500/40 bg-[var(--surface-elevated)] p-4"
        >
          <div className="mb-3 flex items-center justify-between text-xs">
            <span className="flex items-center gap-1.5 font-medium text-white">
              <Loader2 className="h-3.5 w-3.5 animate-spin text-blue-400" />
              Personal AI OS · Streaming
            </span>
            <Badge variant="info">SSE Active</Badge>
          </div>

          {activeSteps.length > 0 ? (
            <div className="mb-3 flex flex-wrap gap-2">
              {activeSteps.map((step) => (
                <div
                  key={step.step}
                  className="inline-flex items-center gap-1.5 rounded-md border border-[var(--border)] bg-[var(--surface)] px-2.5 py-1 text-[11px] text-[var(--muted)]"
                >
                  {step.status === "completed" ? (
                    <CheckCircle2 className="h-3 w-3 text-emerald-400" />
                  ) : (
                    <Loader2 className="h-3 w-3 animate-spin text-blue-400" />
                  )}
                  <span>{step.label}</span>
                </div>
              ))}
            </div>
          ) : null}

          <div className="whitespace-pre-wrap text-sm leading-relaxed text-[var(--foreground)]">
            {streamingContent || "Preparing response..."}
          </div>

          {streamingCitations.length > 0 ? <CitationStrip citations={streamingCitations} /> : null}
          {streamingVerification ? (
            <VerificationStrip verification={streamingVerification} />
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

function CitationStrip({ citations }: { citations: CitationRef[] }) {
  return (
    <div className="mt-3 border-t border-[var(--border)] pt-3">
      <p className="mb-2 text-[11px] font-semibold uppercase tracking-wider text-[var(--muted)]">
        Supporting Sources
      </p>
      <div className="space-y-2">
        <div className="flex flex-wrap gap-2">
          {citations.map((cit, idx) => {
            const pageSpan = formatPageSpan(cit.page_start, cit.page_end);
            const locationParts = [
              `${cit.source_type} · v${cit.version}`,
              cit.section ?? null,
              pageSpan,
            ].filter(Boolean);
            return (
              <Link
                key={cit.chunk_id ? `${cit.document_id}-${cit.chunk_id}` : `${cit.document_id}-v${cit.version}-${idx}`}
                href={`/library?doc=${encodeURIComponent(cit.document_id)}`}
                title={cit.excerpt ?? undefined}
                className="inline-flex items-center gap-1.5 rounded-md border border-[var(--border)] bg-[var(--surface)] px-2.5 py-1 text-xs text-blue-300 transition-colors hover:border-blue-500/60 hover:bg-blue-500/10"
              >
                <FileText className="h-3 w-3 shrink-0" />
                <span>{cit.title}</span>
                <span className="text-[10px] text-[var(--muted)]">
                  {locationParts.join(" · ")}
                </span>
              </Link>
            );
          })}
        </div>

        {citations.some((cit) => Boolean(cit.excerpt)) ? (
          <div className="space-y-1">
            {citations
              .filter((cit) => Boolean(cit.excerpt))
              .slice(0, 3)
              .map((cit, idx) => (
                <p
                  key={`excerpt-${cit.chunk_id ?? cit.document_id}-${idx}`}
                  className="rounded-md border border-[var(--border)]/70 bg-[var(--surface)]/60 px-2.5 py-1.5 text-[11px] text-[var(--muted)]"
                >
                  <span className="font-medium text-white">{cit.title}</span>
                  {cit.section ? <span className="text-blue-300"> ({cit.section})</span> : null}
                  {": "}
                  {cit.excerpt}
                </p>
              ))}
          </div>
        ) : null}
      </div>
    </div>
  );
}

function VerificationStrip({ verification }: { verification: VerificationReport }) {
  const confidencePct = Math.round(verification.confidence * 100);
  const hasWarnings =
    verification.invalid_citations.length > 0 || verification.unsupported_warnings.length > 0;
  return (
    <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-[var(--border)]/70 pt-2.5 text-[11px]">
      {verification.verified ? (
        <Badge variant="success">
          <ShieldCheck className="mr-1 h-3 w-3" />
          Verified · {confidencePct}% confidence
        </Badge>
      ) : (
        <Badge variant="warning">
          <AlertTriangle className="mr-1 h-3 w-3" />
          Unverified · {confidencePct}% confidence
        </Badge>
      )}
      {verification.cited_documents.length > 0 ? (
        <span className="text-[var(--muted)]">
          Grounded in {verification.cited_documents.length}{" "}
          {verification.cited_documents.length === 1 ? "source" : "sources"}
          {verification.retrieval_attempts > 1
            ? ` · ${verification.retrieval_attempts} retrieval passes`
            : ""}
        </span>
      ) : null}
      {verification.prompt_injection_detected ? (
        <Badge variant="warning">
          <ShieldAlert className="mr-1 h-3 w-3" />
          Untrusted Prompt Guard Active
        </Badge>
      ) : null}
      {hasWarnings ? (
        <span
          className="text-amber-300"
          title={[...verification.invalid_citations, ...verification.unsupported_warnings].join(" | ")}
        >
          {verification.invalid_citations[0] ?? verification.unsupported_warnings[0]}
        </span>
      ) : null}
    </div>
  );
}
