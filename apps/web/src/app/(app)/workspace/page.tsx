"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Brain, CheckCircle2, ShieldAlert, Workflow, X, XCircle } from "lucide-react";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { ChatComposer } from "@/components/workspace/chat-composer";
import { ChatMessageList } from "@/components/workspace/chat-message-list";
import { ConversationSidebar } from "@/components/workspace/conversation-sidebar";
import {
  actionsApi,
  ApiError,
  chatApi,
  conversationsApi,
  healthApi,
  projectsApi,
} from "@/lib/api-client";
import { streamChatRun } from "@/lib/sse-client";
import type {
  CitationRef,
  MessageItem,
  ProposedActionItem,
  SseMemoriesEvent,
  SseStepEvent,
  VerificationReport,
} from "@/types/api";

export default function WorkspacePage() {
  const queryClient = useQueryClient();
  const abortRef = useRef<AbortController | null>(null);

  const [selectedConversationId, setSelectedConversationId] = useState<string | null>(null);
  const [selectedProjectId, setSelectedProjectId] = useState<string>("");
  const [optimisticUserMsg, setOptimisticUserMsg] = useState<MessageItem | null>(null);
  const [isStreaming, setIsStreaming] = useState(false);
  const [activeSteps, setActiveSteps] = useState<SseStepEvent[]>([]);
  const [streamingContent, setStreamingContent] = useState("");
  const [streamingCitations, setStreamingCitations] = useState<CitationRef[]>([]);
  const [streamingVerification, setStreamingVerification] = useState<VerificationReport | null>(
    null,
  );
  const [capturedMemoryNotice, setCapturedMemoryNotice] = useState<SseMemoriesEvent | null>(null);
  const [lastTraceSteps, setLastTraceSteps] = useState<SseStepEvent[]>([]);
  const [pendingAction, setPendingAction] = useState<ProposedActionItem | null>(null);
  const [actionDecisionNotice, setActionDecisionNotice] = useState<string | null>(null);
  const [streamError, setStreamError] = useState<string | null>(null);

  const approveActionMutation = useMutation({
    mutationFn: (actionId: string) => actionsApi.approve(actionId, "Approved from AI Workspace"),
    onSuccess: async (res) => {
      setPendingAction(null);
      setActionDecisionNotice(
        res.created_task
          ? `Approved & created task "${res.created_task.title}" (${res.created_task.priority}).`
          : `Approved & executed "${res.action.title}".`,
      );
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["actions"] }),
        queryClient.invalidateQueries({ queryKey: ["tasks"] }),
        queryClient.invalidateQueries({ queryKey: ["audit"] }),
      ]);
    },
    onError: (err) => {
      setStreamError(err instanceof ApiError ? err.message : "Failed to approve action.");
    },
  });

  const rejectActionMutation = useMutation({
    mutationFn: (actionId: string) => actionsApi.reject(actionId, "Rejected from AI Workspace"),
    onSuccess: async (res) => {
      setPendingAction(null);
      setActionDecisionNotice(`Rejected action "${res.action.title}".`);
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["actions"] }),
        queryClient.invalidateQueries({ queryKey: ["audit"] }),
      ]);
    },
    onError: (err) => {
      setStreamError(err instanceof ApiError ? err.message : "Failed to reject action.");
    },
  });

  const projectsQuery = useQuery({
    queryKey: ["projects", "list"],
    queryFn: () => projectsApi.list(),
  });

  const aiHealthQuery = useQuery({
    queryKey: ["health", "ai"],
    queryFn: healthApi.ai,
  });

  const conversationsQuery = useQuery({
    queryKey: ["conversations", "list"],
    queryFn: () => conversationsApi.list({ limit: 50 }),
  });

  const conversationDetailQuery = useQuery({
    queryKey: ["conversations", "detail", selectedConversationId],
    queryFn: () => conversationsApi.get(selectedConversationId!),
    enabled: Boolean(selectedConversationId),
  });

  useEffect(() => {
    return () => {
      abortRef.current?.abort();
    };
  }, []);

  function resetStreamingState() {
    setOptimisticUserMsg(null);
    setActiveSteps([]);
    setStreamingContent("");
    setStreamingCitations([]);
    setStreamingVerification(null);
    setIsStreaming(false);
  }

  function handleNewChat() {
    abortRef.current?.abort();
    resetStreamingState();
    setCapturedMemoryNotice(null);
    setLastTraceSteps([]);
    setPendingAction(null);
    setActionDecisionNotice(null);
    setStreamError(null);
    setSelectedConversationId(null);
  }

  function handleSelectConversation(convId: string) {
    abortRef.current?.abort();
    resetStreamingState();
    setCapturedMemoryNotice(null);
    setLastTraceSteps([]);
    setPendingAction(null);
    setActionDecisionNotice(null);
    setStreamError(null);
    setSelectedConversationId(convId);
  }

  async function handleSendPrompt(promptText: string) {
    setCapturedMemoryNotice(null);
    setLastTraceSteps([]);
    setPendingAction(null);
    setActionDecisionNotice(null);
    setStreamError(null);
    setActiveSteps([]);
    setStreamingContent("");
    setStreamingCitations([]);
    setStreamingVerification(null);
    setIsStreaming(true);

    const controller = new AbortController();
    abortRef.current = controller;

    try {
      const startRes = await chatApi.start({
        message: promptText,
        conversation_id: selectedConversationId,
        project_id: selectedConversationId ? undefined : selectedProjectId || null,
      });

      setSelectedConversationId(startRes.conversation_id);
      setOptimisticUserMsg(startRes.user_message);

      await streamChatRun(
        startRes.run_id,
        {
          onStep: (stepEvent) => {
            setActiveSteps((prev) => {
              const filtered = prev.filter((item) => item.step !== stepEvent.step);
              const next = [...filtered, stepEvent];
              setLastTraceSteps(next);
              return next;
            });
          },
          onToken: (delta) => {
            setStreamingContent((prev) => prev + delta);
          },
          onCitations: (citations) => {
            setStreamingCitations(citations);
          },
          onVerification: (verification) => {
            setStreamingVerification(verification);
          },
          onMemories: (memoriesPayload) => {
            if (
              memoriesPayload.created +
                memoriesPayload.updated +
                memoriesPayload.superseded >
              0
            ) {
              setCapturedMemoryNotice(memoriesPayload);
            }
          },
          onInterrupt: (action) => {
            setPendingAction(action);
          },
          onErrorEvent: (msg) => {
            setStreamError(msg);
          },
          onDone: () => {
            // Final persistence refetch happens immediately below after stream closes.
          },
        },
        { signal: controller.signal },
      );

      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["conversations", "list"] }),
        queryClient.invalidateQueries({
          queryKey: ["conversations", "detail", startRes.conversation_id],
        }),
        queryClient.invalidateQueries({ queryKey: ["memories"] }),
        queryClient.invalidateQueries({ queryKey: ["actions"] }),
        queryClient.invalidateQueries({ queryKey: ["audit"] }),
      ]);
      resetStreamingState();
    } catch (err) {
      if ((err as Error).name === "AbortError") {
        resetStreamingState();
        return;
      }
      setStreamError(err instanceof ApiError ? err.message : "Failed to complete chat turn.");
      resetStreamingState();
    }
  }

  const projects = projectsQuery.data?.items ?? [];
  const conversations = conversationsQuery.data?.items ?? [];
  const detail = conversationDetailQuery.data;

  // Avoid duplicate user bubble once persisted conversation detail includes optimisticUserMsg
  const persistedMessages = detail?.messages ?? [];
  const messages: MessageItem[] =
    optimisticUserMsg && !persistedMessages.some((m) => m.id === optimisticUserMsg.id)
      ? [...persistedMessages, optimisticUserMsg]
      : persistedMessages;

  const effectiveProjectId = detail ? (detail.project_id ?? "") : selectedProjectId;
  const aiStatus = aiHealthQuery.data;
  const ollamaReady = Boolean(aiStatus?.ollama.reachable && aiStatus.ollama.chat_model_available);

  return (
    <div className="mx-auto max-w-7xl space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-white">AI Workspace</h1>
          <p className="mt-1 text-sm text-[var(--muted)]">
            Hybrid RAG (PostgreSQL FTS + Qdrant) and local Ollama streaming backed by persisted SSE
            runs.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2 text-xs">
          <Badge variant={aiStatus?.qdrant.reachable ? "success" : "warning"}>
            Vector Index: {aiStatus?.qdrant.reachable ? "Qdrant Ready" : "FTS Only"}
          </Badge>
          <Badge variant={ollamaReady ? "success" : "warning"}>
            LLM:{" "}
            {ollamaReady
              ? aiStatus?.ollama.chat_model
              : aiStatus?.ollama.reachable
                ? `Model ${aiStatus.ollama.chat_model} missing`
                : "Ollama Offline (Excerpt Fallback)"}
          </Badge>
        </div>
      </div>

      <div className="grid gap-6 lg:grid-cols-12">
        <div className="lg:col-span-4">
          <ConversationSidebar
            conversations={conversations}
            projects={projects}
            selectedConversationId={selectedConversationId}
            onSelectConversation={handleSelectConversation}
            onNewChat={handleNewChat}
            onDeleted={(deletedId) => {
              if (selectedConversationId === deletedId) {
                handleNewChat();
              }
              void queryClient.invalidateQueries({ queryKey: ["conversations"] });
              void queryClient.invalidateQueries({ queryKey: ["audit"] });
            }}
          />
        </div>

        <div className="flex flex-col gap-4 lg:col-span-8">
          <Card className="flex min-h-[420px] flex-col">
            <CardHeader>
              <CardTitle>{detail ? detail.title : "New Conversation"}</CardTitle>
              <CardDescription>
                {detail
                  ? `${detail.message_count} messages persisted`
                  : "Select an optional project scope below and send a prompt"}
              </CardDescription>
            </CardHeader>
            <CardContent className="flex flex-1 flex-col gap-4">
              {streamError ? <Alert variant="error">{streamError}</Alert> : null}

              {actionDecisionNotice ? (
                <Alert variant="info">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span>{actionDecisionNotice}</span>
                    <Link href="/actions" className="font-medium underline">
                      Open Action Center
                    </Link>
                  </div>
                </Alert>
              ) : null}

              {!isStreaming && lastTraceSteps.length > 0 ? (
                <div
                  data-testid="agent-orchestration-trace"
                  className="flex flex-wrap items-center gap-1.5 rounded-lg border border-[var(--border)] bg-[var(--surface-elevated)] px-3 py-2 text-[11px] text-[var(--muted)]"
                >
                  <Workflow className="mr-1 h-3.5 w-3.5 text-emerald-400" />
                  <span className="font-medium text-white">Orchestration Trace:</span>
                  {lastTraceSteps.map((step) => (
                    <Badge key={step.step} variant="default" className="text-[11px]">
                      {step.label}
                    </Badge>
                  ))}
                </div>
              ) : null}

              {pendingAction ? (
                <div
                  data-testid="hitl-interrupt-card"
                  className="rounded-xl border border-amber-500/40 bg-amber-500/10 p-4 text-xs"
                >
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="space-y-1.5">
                      <div className="flex flex-wrap items-center gap-2">
                        <ShieldAlert className="h-4 w-4 text-amber-300" />
                        <span className="text-sm font-semibold text-white">
                          Approval Required: {pendingAction.title}
                        </span>
                        <Badge variant="warning">{pendingAction.action_type}</Badge>
                        <Badge variant="default">tier: {pendingAction.permission_tier}</Badge>
                        <Badge variant="default">tool: {pendingAction.target_tool}</Badge>
                      </div>
                      {pendingAction.rationale ? (
                        <p className="text-[var(--foreground)]">{pendingAction.rationale}</p>
                      ) : null}
                      <Link
                        href="/actions"
                        className="inline-block text-blue-300 underline hover:text-blue-200"
                      >
                        Review in Action Center
                      </Link>
                    </div>

                    <div className="flex items-center gap-2">
                      <Button
                        size="sm"
                        variant="primary"
                        isLoading={approveActionMutation.isPending}
                        disabled={rejectActionMutation.isPending}
                        onClick={() => approveActionMutation.mutate(pendingAction.id)}
                      >
                        <CheckCircle2 className="h-3.5 w-3.5" />
                        Approve & Execute
                      </Button>
                      <Button
                        size="sm"
                        variant="danger"
                        isLoading={rejectActionMutation.isPending}
                        disabled={approveActionMutation.isPending}
                        onClick={() => rejectActionMutation.mutate(pendingAction.id)}
                      >
                        <XCircle className="h-3.5 w-3.5" />
                        Reject
                      </Button>
                    </div>
                  </div>
                </div>
              ) : null}

              {capturedMemoryNotice ? (
                <div className="flex items-center justify-between gap-3 rounded-lg border border-blue-500/30 bg-blue-500/10 px-3 py-2 text-xs text-blue-100">
                  <div className="flex flex-wrap items-center gap-2">
                    <Brain className="h-3.5 w-3.5 shrink-0 text-blue-300" />
                    <span>
                      Long-term memory updated:{" "}
                      {[
                        capturedMemoryNotice.created > 0
                          ? `${capturedMemoryNotice.created} saved`
                          : null,
                        capturedMemoryNotice.updated > 0
                          ? `${capturedMemoryNotice.updated} reinforced`
                          : null,
                        capturedMemoryNotice.superseded > 0
                          ? `${capturedMemoryNotice.superseded} superseded`
                          : null,
                      ]
                        .filter(Boolean)
                        .join(", ")}
                      .
                    </span>
                    <Link
                      href="/memories"
                      className="font-medium text-blue-300 underline hover:text-blue-200"
                    >
                      Inspect in Memory Center
                    </Link>
                  </div>
                  <button
                    type="button"
                    aria-label="Dismiss memory capture notice"
                    onClick={() => setCapturedMemoryNotice(null)}
                    className="rounded p-0.5 text-blue-200/80 hover:bg-blue-500/20 hover:text-white"
                  >
                    <X className="h-3.5 w-3.5" />
                  </button>
                </div>
              ) : null}

              <ChatMessageList
                messages={messages}
                isStreaming={isStreaming}
                activeSteps={activeSteps}
                streamingContent={streamingContent}
                streamingCitations={streamingCitations}
                streamingVerification={streamingVerification}
              />
            </CardContent>
          </Card>

          <ChatComposer
            projects={projects}
            selectedProjectId={effectiveProjectId}
            lockProjectSelection={Boolean(selectedConversationId)}
            isStreaming={isStreaming}
            onProjectChange={setSelectedProjectId}
            onSend={handleSendPrompt}
            onStop={() => abortRef.current?.abort()}
          />
        </div>
      </div>
    </div>
  );
}
