import { getApiBaseUrl } from "@/lib/env";
import { useAuthStore } from "@/stores/auth-store";
import type {
  ActionCreatePayload,
  ActionDecisionResponse,
  ActionListResponse,
  ActionStatus,
  ActionType,
  AiHealthResponse,
  ApiErrorEnvelope,
  AuditLogListResponse,
  ChatRequest,
  ChatStartResponse,
  ChunkListResponse,
  ConversationDetail,
  ConversationListResponse,
  CreateProjectPayload,
  DocumentDetail,
  DocumentListResponse,
  HealthReadyResponse,
  LoginPayload,
  MemoryCreatePayload,
  MemoryExportResponse,
  MemoryExtractPayload,
  MemoryExtractResponse,
  MemoryItem,
  MemoryListResponse,
  MemoryMergePayload,
  MemorySettingsResponse,
  MemoryStatus,
  MemoryType,
  MemoryUpdatePayload,
  Project,
  ProjectListResponse,
  ProposedActionItem,
  RegisterPayload,
  RetrievalMode,
  SearchResponse,
  TaskCreatePayload,
  TaskItem,
  TaskListResponse,
  TaskStatus,
  TaskUpdatePayload,
  TokenResponse,
  UpdateDocumentPayload,
  UpdateProjectPayload,
  User,
} from "@/types/api";

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly requestId: string | null;
  readonly details: Record<string, unknown> | null;

  constructor(
    message: string,
    opts: {
      status: number;
      code?: string;
      requestId?: string | null;
      details?: Record<string, unknown> | null;
    },
  ) {
    super(message);
    this.name = "ApiError";
    this.status = opts.status;
    this.code = opts.code ?? "api_error";
    this.requestId = opts.requestId ?? null;
    this.details = opts.details ?? null;
  }
}

interface RequestOptions extends Omit<RequestInit, "body"> {
  body?: unknown;
  skipAuth?: boolean;
}

export async function apiFetch<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const { body, headers: customHeaders, skipAuth = false, ...rest } = options;
  const headers = new Headers(customHeaders);

  if (body !== undefined && !(body instanceof FormData)) {
    headers.set("Content-Type", "application/json");
  }

  if (!skipAuth) {
    const token = useAuthStore.getState().accessToken;
    if (token) {
      headers.set("Authorization", `Bearer ${token}`);
    }
  }

  const response = await fetch(`${getApiBaseUrl()}${path}`, {
    ...rest,
    headers,
    body:
      body === undefined
        ? undefined
        : body instanceof FormData
          ? body
          : JSON.stringify(body),
  });

  if (response.status === 204) {
    return undefined as T;
  }

  const contentType = response.headers.get("content-type") ?? "";
  const isJson = contentType.includes("application/json");
  const parsed: unknown = isJson ? await response.json() : await response.text();

  if (!response.ok) {
    if (!skipAuth && response.status === 401) {
      useAuthStore.getState().clearAuth();
    }

    if (typeof parsed === "object" && parsed !== null && "error" in parsed) {
      const envelope = parsed as ApiErrorEnvelope;
      throw new ApiError(envelope.error.message, {
        status: response.status,
        code: envelope.error.code,
        requestId: envelope.error.request_id ?? null,
        details: envelope.error.details ?? null,
      });
    }

    throw new ApiError(`Request failed with status ${response.status}`, {
      status: response.status,
    });
  }

  return parsed as T;
}

export async function apiFetchBlob(
  path: string,
): Promise<{ blob: Blob; contentType: string }> {
  const headers = new Headers();
  const token = useAuthStore.getState().accessToken;
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }

  const response = await fetch(`${getApiBaseUrl()}${path}`, { headers });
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
        details: envelope.error.details ?? null,
      });
    }
    throw new ApiError(`Request failed with status ${response.status}`, {
      status: response.status,
    });
  }

  return {
    blob: await response.blob(),
    contentType: response.headers.get("content-type") ?? "application/octet-stream",
  };
}

export const authApi = {
  register: (payload: RegisterPayload) =>
    apiFetch<User>("/api/v1/auth/register", {
      method: "POST",
      body: payload,
      skipAuth: true,
    }),

  login: (payload: LoginPayload) =>
    apiFetch<TokenResponse>("/api/v1/auth/login", {
      method: "POST",
      body: payload,
      skipAuth: true,
    }),

  logout: () =>
    apiFetch<void>("/api/v1/auth/logout", {
      method: "POST",
    }),

  me: () => apiFetch<User>("/api/v1/auth/me"),
};

export const healthApi = {
  ready: () => apiFetch<HealthReadyResponse>("/api/v1/health/ready", { skipAuth: true }),
  ai: () => apiFetch<AiHealthResponse>("/api/v1/health/ai", { skipAuth: true }),
};

export const auditApi = {
  list: (params: { action?: string; limit?: number; offset?: number } = {}) => {
    const query = new URLSearchParams();
    if (params.action) query.set("action", params.action);
    if (params.limit !== undefined) query.set("limit", String(params.limit));
    if (params.offset !== undefined) query.set("offset", String(params.offset));
    const qs = query.toString();
    return apiFetch<AuditLogListResponse>(`/api/v1/audit${qs ? `?${qs}` : ""}`);
  },
};

export const projectsApi = {
  list: (status?: "active" | "archived") => {
    const qs = status ? `?status=${encodeURIComponent(status)}` : "";
    return apiFetch<ProjectListResponse>(`/api/v1/projects${qs}`);
  },
  create: (payload: CreateProjectPayload) =>
    apiFetch<Project>("/api/v1/projects", {
      method: "POST",
      body: payload,
    }),
  update: (projectId: string, payload: UpdateProjectPayload) =>
    apiFetch<Project>(`/api/v1/projects/${projectId}`, {
      method: "PATCH",
      body: payload,
    }),
  remove: (projectId: string) =>
    apiFetch<void>(`/api/v1/projects/${projectId}`, {
      method: "DELETE",
    }),
};

export const documentsApi = {
  list: (
    params: {
      projectId?: string;
      sourceType?: string;
      q?: string;
      limit?: number;
      offset?: number;
    } = {},
  ) => {
    const query = new URLSearchParams();
    if (params.projectId) query.set("project_id", params.projectId);
    if (params.sourceType) query.set("source_type", params.sourceType);
    if (params.q) query.set("q", params.q);
    if (params.limit !== undefined) query.set("limit", String(params.limit));
    if (params.offset !== undefined) query.set("offset", String(params.offset));
    const qs = query.toString();
    return apiFetch<DocumentListResponse>(`/api/v1/documents${qs ? `?${qs}` : ""}`);
  },
  get: (documentId: string) => apiFetch<DocumentDetail>(`/api/v1/documents/${documentId}`),
  upload: (params: {
    file: File;
    projectId?: string | null;
    title?: string;
    isConfidential?: boolean;
  }) => {
    const form = new FormData();
    form.append("file", params.file);
    if (params.projectId) form.append("project_id", params.projectId);
    if (params.title && params.title.trim()) form.append("title", params.title.trim());
    form.append("is_confidential", String(Boolean(params.isConfidential)));
    return apiFetch<DocumentDetail>("/api/v1/documents/upload", {
      method: "POST",
      body: form,
    });
  },
  uploadVersion: (documentId: string, file: File) => {
    const form = new FormData();
    form.append("file", file);
    return apiFetch<DocumentDetail>(`/api/v1/documents/${documentId}/versions`, {
      method: "POST",
      body: form,
    });
  },
  update: (documentId: string, payload: UpdateDocumentPayload) =>
    apiFetch<DocumentDetail>(`/api/v1/documents/${documentId}`, {
      method: "PATCH",
      body: payload,
    }),
  getContent: (documentId: string) => apiFetchBlob(`/api/v1/documents/${documentId}/content`),
  reindex: (documentId: string) =>
    apiFetch<DocumentDetail>(`/api/v1/documents/${documentId}/reindex`, {
      method: "POST",
    }),
  chunks: (documentId: string, params: { limit?: number; offset?: number } = {}) => {
    const query = new URLSearchParams();
    if (params.limit !== undefined) query.set("limit", String(params.limit));
    if (params.offset !== undefined) query.set("offset", String(params.offset));
    const qs = query.toString();
    return apiFetch<ChunkListResponse>(
      `/api/v1/documents/${documentId}/chunks${qs ? `?${qs}` : ""}`,
    );
  },
  remove: (documentId: string) =>
    apiFetch<void>(`/api/v1/documents/${documentId}`, {
      method: "DELETE",
    }),
};

export const searchApi = {
  query: (params: {
    q: string;
    mode?: RetrievalMode;
    projectId?: string;
    sourceType?: string;
    includeConfidential?: boolean;
    dateFrom?: string;
    dateTo?: string;
    rerank?: boolean;
    limit?: number;
  }) => {
    const query = new URLSearchParams();
    query.set("q", params.q);
    if (params.mode) query.set("mode", params.mode);
    if (params.projectId) query.set("project_id", params.projectId);
    if (params.sourceType) query.set("source_type", params.sourceType);
    if (params.includeConfidential !== undefined) {
      query.set("include_confidential", String(params.includeConfidential));
    }
    if (params.dateFrom) query.set("date_from", params.dateFrom);
    if (params.dateTo) query.set("date_to", params.dateTo);
    if (params.rerank !== undefined) query.set("rerank", String(params.rerank));
    if (params.limit !== undefined) query.set("limit", String(params.limit));
    return apiFetch<SearchResponse>(`/api/v1/search?${query.toString()}`);
  },
};

export const chatApi = {
  start: (payload: ChatRequest) =>
    apiFetch<ChatStartResponse>("/api/v1/chat", {
      method: "POST",
      body: payload,
    }),
};

export const conversationsApi = {
  list: (params: { projectId?: string; limit?: number; offset?: number } = {}) => {
    const query = new URLSearchParams();
    if (params.projectId) query.set("project_id", params.projectId);
    if (params.limit !== undefined) query.set("limit", String(params.limit));
    if (params.offset !== undefined) query.set("offset", String(params.offset));
    const qs = query.toString();
    return apiFetch<ConversationListResponse>(`/api/v1/conversations${qs ? `?${qs}` : ""}`);
  },
  get: (conversationId: string) =>
    apiFetch<ConversationDetail>(`/api/v1/conversations/${conversationId}`),
  update: (conversationId: string, payload: { title?: string; project_id?: string | null }) =>
    apiFetch<ConversationDetail>(`/api/v1/conversations/${conversationId}`, {
      method: "PATCH",
      body: payload,
    }),
  remove: (conversationId: string) =>
    apiFetch<void>(`/api/v1/conversations/${conversationId}`, {
      method: "DELETE",
    }),
};

export const memoriesApi = {
  list: (
    params: {
      memoryType?: MemoryType;
      status?: MemoryStatus;
      projectId?: string;
      includeConfidential?: boolean;
      q?: string;
      validAt?: string;
      limit?: number;
      offset?: number;
    } = {},
  ) => {
    const query = new URLSearchParams();
    if (params.memoryType) query.set("memory_type", params.memoryType);
    if (params.status) query.set("status", params.status);
    if (params.projectId) query.set("project_id", params.projectId);
    if (params.includeConfidential !== undefined) {
      query.set("include_confidential", String(params.includeConfidential));
    }
    if (params.q) query.set("q", params.q);
    if (params.validAt) query.set("valid_at", params.validAt);
    if (params.limit !== undefined) query.set("limit", String(params.limit));
    if (params.offset !== undefined) query.set("offset", String(params.offset));
    const qs = query.toString();
    return apiFetch<MemoryListResponse>(`/api/v1/memories${qs ? `?${qs}` : ""}`);
  },
  create: (payload: MemoryCreatePayload) =>
    apiFetch<MemoryItem>("/api/v1/memories", {
      method: "POST",
      body: payload,
    }),
  extract: (payload: MemoryExtractPayload) =>
    apiFetch<MemoryExtractResponse>("/api/v1/memories/extract", {
      method: "POST",
      body: payload,
    }),
  update: (memoryId: string, payload: MemoryUpdatePayload) =>
    apiFetch<MemoryItem>(`/api/v1/memories/${memoryId}`, {
      method: "PATCH",
      body: payload,
    }),
  merge: (payload: MemoryMergePayload) =>
    apiFetch<MemoryItem>("/api/v1/memories/merge", {
      method: "POST",
      body: payload,
    }),
  exportJson: () => apiFetch<MemoryExportResponse>("/api/v1/memories/export"),
  remove: (memoryId: string) =>
    apiFetch<void>(`/api/v1/memories/${memoryId}`, {
      method: "DELETE",
    }),
  purgeAll: () =>
    apiFetch<void>("/api/v1/memories", {
      method: "DELETE",
    }),
  getSettings: () => apiFetch<MemorySettingsResponse>("/api/v1/memories/settings"),
  updateSettings: (autoMemoryExtraction: boolean) =>
    apiFetch<MemorySettingsResponse>("/api/v1/memories/settings", {
      method: "PATCH",
      body: { auto_memory_extraction: autoMemoryExtraction },
    }),
};

export const actionsApi = {
  list: (
    params: {
      status?: ActionStatus;
      actionType?: ActionType;
      projectId?: string;
      runId?: string;
      limit?: number;
      offset?: number;
    } = {},
  ) => {
    const query = new URLSearchParams();
    if (params.status) query.set("status", params.status);
    if (params.actionType) query.set("action_type", params.actionType);
    if (params.projectId) query.set("project_id", params.projectId);
    if (params.runId) query.set("run_id", params.runId);
    if (params.limit !== undefined) query.set("limit", String(params.limit));
    if (params.offset !== undefined) query.set("offset", String(params.offset));
    const qs = query.toString();
    return apiFetch<ActionListResponse>(`/api/v1/actions${qs ? `?${qs}` : ""}`);
  },
  create: (payload: ActionCreatePayload) =>
    apiFetch<ProposedActionItem>("/api/v1/actions", {
      method: "POST",
      body: payload,
    }),
  approve: (actionId: string, note?: string) =>
    apiFetch<ActionDecisionResponse>(`/api/v1/actions/${actionId}/approve`, {
      method: "POST",
      body: { note: note || null },
    }),
  reject: (actionId: string, note?: string) =>
    apiFetch<ActionDecisionResponse>(`/api/v1/actions/${actionId}/reject`, {
      method: "POST",
      body: { note: note || null },
    }),
};

export const tasksApi = {
  list: (params: { status?: TaskStatus; projectId?: string; limit?: number } = {}) => {
    const query = new URLSearchParams();
    if (params.status) query.set("status", params.status);
    if (params.projectId) query.set("project_id", params.projectId);
    if (params.limit !== undefined) query.set("limit", String(params.limit));
    const qs = query.toString();
    return apiFetch<TaskListResponse>(`/api/v1/tasks${qs ? `?${qs}` : ""}`);
  },
  create: (payload: TaskCreatePayload) =>
    apiFetch<TaskItem>("/api/v1/tasks", {
      method: "POST",
      body: payload,
    }),
  update: (taskId: string, payload: TaskUpdatePayload) =>
    apiFetch<TaskItem>(`/api/v1/tasks/${taskId}`, {
      method: "PATCH",
      body: payload,
    }),
  remove: (taskId: string) =>
    apiFetch<void>(`/api/v1/tasks/${taskId}`, {
      method: "DELETE",
    }),
};
