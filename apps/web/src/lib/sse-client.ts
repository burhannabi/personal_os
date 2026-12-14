import { ApiError } from "@/lib/api-client";
import { getApiBaseUrl } from "@/lib/env";
import { useAuthStore } from "@/stores/auth-store";
import type {
  ApiErrorEnvelope,
  CitationRef,
  ProposedActionItem,
  SseMemoriesEvent,
  SseStepEvent,
  VerificationReport,
} from "@/types/api";

export interface StreamChatCallbacks {
  onStep?: (step: SseStepEvent) => void;
  onToken?: (delta: string) => void;
  onCitations?: (citations: CitationRef[]) => void;
  onVerification?: (verification: VerificationReport) => void;
  onMemories?: (memories: SseMemoriesEvent) => void;
  onInterrupt?: (action: ProposedActionItem) => void;
  onDone?: (payload: {
    run_id: string;
    conversation_id: string;
    assistant_message_id: string;
    status: string;
  }) => void;
  onErrorEvent?: (message: string) => void;
}

export async function streamChatRun(
  runId: string,
  callbacks: StreamChatCallbacks,
  options: { signal?: AbortSignal; lastEventId?: number } = {},
): Promise<void> {
  const headers = new Headers({ Accept: "text/event-stream" });
  const token = useAuthStore.getState().accessToken;
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }
  if (options.lastEventId !== undefined && options.lastEventId > 0) {
    headers.set("Last-Event-ID", String(options.lastEventId));
  }

  const response = await fetch(`${getApiBaseUrl()}/api/v1/chat/stream/${runId}`, {
    method: "GET",
    headers,
    signal: options.signal,
  });

  if (!response.ok) {
    if (response.status === 401) {
      useAuthStore.getState().clearAuth();
    }
    const contentType = response.headers.get("content-type") ?? "";
    if (contentType.includes("application/json")) {
      const envelope = (await response.json()) as ApiErrorEnvelope;
      throw new ApiError(envelope.error.message, {
        status: response.status,
        code: envelope.error.code,
        requestId: envelope.error.request_id ?? null,
      });
    }
    throw new ApiError(`SSE stream failed with status ${response.status}`, {
      status: response.status,
    });
  }

  if (!response.body) {
    throw new Error("Streaming response body is unavailable.");
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;

    buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, "\n");

    let separatorIdx = buffer.indexOf("\n\n");
    while (separatorIdx !== -1) {
      const rawBlock = buffer.slice(0, separatorIdx);
      buffer = buffer.slice(separatorIdx + 2);
      dispatchSseBlock(rawBlock, callbacks);
      separatorIdx = buffer.indexOf("\n\n");
    }
  }

  const trailing = buffer.trim();
  if (trailing.length > 0) {
    dispatchSseBlock(trailing, callbacks);
  }
}

function dispatchSseBlock(rawBlock: string, callbacks: StreamChatCallbacks): void {
  const trimmed = rawBlock.trim();
  if (!trimmed || trimmed.startsWith(":")) {
    return;
  }

  let eventType = "message";
  const dataLines: string[] = [];

  for (const line of trimmed.split("\n")) {
    if (line.startsWith("event:")) {
      eventType = line.slice(6).trim();
    } else if (line.startsWith("data:")) {
      dataLines.push(line.slice(5).trim());
    }
  }

  if (dataLines.length === 0) return;

  const rawData = dataLines.join("\n");
  const parsed = JSON.parse(rawData) as Record<string, unknown>;

  if (eventType === "step") {
    callbacks.onStep?.(parsed as unknown as SseStepEvent);
  } else if (eventType === "token") {
    const delta = typeof parsed.delta === "string" ? parsed.delta : "";
    if (delta) callbacks.onToken?.(delta);
  } else if (eventType === "citations") {
    const citations = Array.isArray(parsed.citations)
      ? (parsed.citations as CitationRef[])
      : [];
    callbacks.onCitations?.(citations);
  } else if (eventType === "verification") {
    if (parsed.verification && typeof parsed.verification === "object") {
      callbacks.onVerification?.(parsed.verification as VerificationReport);
    }
  } else if (eventType === "memories") {
    callbacks.onMemories?.({
      created: typeof parsed.created === "number" ? parsed.created : 0,
      updated: typeof parsed.updated === "number" ? parsed.updated : 0,
      superseded: typeof parsed.superseded === "number" ? parsed.superseded : 0,
      items: Array.isArray(parsed.items)
        ? (parsed.items as SseMemoriesEvent["items"])
        : [],
    });
  } else if (eventType === "interrupt") {
    if (parsed.action && typeof parsed.action === "object") {
      callbacks.onInterrupt?.(parsed.action as ProposedActionItem);
    }
  } else if (eventType === "done") {
    callbacks.onDone?.(
      parsed as {
        run_id: string;
        conversation_id: string;
        assistant_message_id: string;
        status: string;
      },
    );
  } else if (eventType === "error") {
    const msg = typeof parsed.message === "string" ? parsed.message : "Streaming error.";
    callbacks.onErrorEvent?.(msg);
  }
}
