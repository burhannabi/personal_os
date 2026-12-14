export interface ApiErrorEnvelope {
  error: {
    code: string;
    message: string;
    request_id?: string | null;
    details?: Record<string, unknown> | null;
  };
}

export interface User {
  id: string;
  email: string;
  full_name: string | null;
  role: "admin" | "member" | string;
  is_active: boolean;
  created_at: string;
}

export interface RegisterPayload {
  email: string;
  password: string;
  full_name?: string | null;
}

export interface LoginPayload {
  email: string;
  password: string;
}

export interface TokenResponse {
  access_token: string;
  token_type: "bearer";
  expires_in: number;
  user: User;
}

export interface HealthReadyResponse {
  status: string;
  checks: Record<string, string>;
}

export interface AuditLogItem {
  id: string;
  user_id: string | null;
  action: string;
  resource_type: string;
  resource_id: string | null;
  actor_type: string;
  outcome: string;
  details_json: Record<string, unknown> | null;
  timestamp: string;
}

export interface AuditLogListResponse {
  items: AuditLogItem[];
  total: number;
  limit: number;
  offset: number;
}

export interface Project {
  id: string;
  user_id: string;
  name: string;
  slug: string;
  description: string | null;
  status: "active" | "archived" | string;
  document_count: number;
  created_at: string;
  updated_at: string;
}

export interface ProjectListResponse {
  items: Project[];
  total: number;
}

export interface CreateProjectPayload {
  name: string;
  slug?: string | null;
  description?: string | null;
}

export interface UpdateProjectPayload {
  name?: string;
  description?: string | null;
  status?: "active" | "archived";
}

export interface DocumentVersion {
  id: string;
  version: number;
  content_hash: string;
  is_current: boolean;
  created_at: string;
}

export interface DocumentItem {
  id: string;
  user_id: string;
  project_id: string | null;
  title: string;
  source_type: string;
  content_hash: string;
  file_size_bytes: number;
  mime_type: string;
  index_status: string;
  is_confidential: boolean;
  current_version: number;
  created_at: string;
  updated_at: string;
}

export interface DocumentDetail extends DocumentItem {
  versions: DocumentVersion[];
}

export interface DocumentListResponse {
  items: DocumentItem[];
  total: number;
  limit: number;
  offset: number;
}

export interface UpdateDocumentPayload {
  title?: string;
  project_id?: string | null;
  is_confidential?: boolean;
}

export interface CitationRef {
  document_id: string;
  title: string;
  source_type: string;
  version: number;
}

export interface MessageItem {
  id: string;
  conversation_id: string;
  role: "user" | "assistant" | string;
  content: string;
  run_id: string | null;
  citations_json: CitationRef[] | null;
  created_at: string;
}

export interface ChatRequest {
  message: string;
  conversation_id?: string | null;
  project_id?: string | null;
}

export interface ChatStartResponse {
  conversation_id: string;
  run_id: string;
  user_message: MessageItem;
  status: "running";
}

export interface ConversationItem {
  id: string;
  user_id: string;
  project_id: string | null;
  title: string;
  message_count: number;
  created_at: string;
  updated_at: string;
}

export interface ConversationDetail extends ConversationItem {
  messages: MessageItem[];
}

export interface ConversationListResponse {
  items: ConversationItem[];
  total: number;
  limit: number;
  offset: number;
}

export interface SseStepEvent {
  step: string;
  label: string;
  status: "in_progress" | "completed" | string;
  matched_documents?: number;
}
