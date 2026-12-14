"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { ChatComposer } from "@/components/workspace/chat-composer";
import { ChatMessageList } from "@/components/workspace/chat-message-list";
import { ConversationSidebar } from "@/components/workspace/conversation-sidebar";
import { ApiError, chatApi, conversationsApi, healthApi, projectsApi } from "@/lib/api-client";
import { streamChatRun } from "@/lib/sse-client";
import type {
  CitationRef,
  MessageItem,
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
  const [streamError, setStreamError] = useState<string | null>(null);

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
    setStreamError(null);
    setSelectedConversationId(null);
  }

  function handleSelectConversation(convId: string) {
    abortRef.current?.abort();
    resetStreamingState();
    setStreamError(null);
    setSelectedConversationId(convId);
  }

  async function handleSendPrompt(promptText: string) {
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
              return [...filtered, stepEvent];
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
