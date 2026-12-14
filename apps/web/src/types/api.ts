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
  auto_memory_extraction?: boolean;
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

export interface AiHealthResponse {
  qdrant: {
    enabled: boolean;
    reachable: boolean;
    collection_name: string;
    collection_exists: boolean;
    points_count: number | null;
    vector_size: number | null;
    error: string | null;
  };
  ollama: {
    enabled: boolean;
    reachable: boolean;
    embed_model: string;
    chat_model: string;
    embed_model_available: boolean;
    chat_model_available: boolean;
    models: string[];
    error: string | null;
  };
}

export type RetrievalMode = "hybrid" | "lexical" | "semantic";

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
  chunk_id?: string | null;
  section?: string | null;
  page_start?: number | null;
  page_end?: number | null;
  excerpt?: string | null;
}

export interface ChunkItem {
  id: string;
  document_id: string;
  document_version_id: string;
  chunk_index: number;
  section: string | null;
  page_start: number | null;
  page_end: number | null;
  content: string;
  access_scope: string;
  metadata_json: Record<string, unknown>;
  created_at: string;
}

export interface ChunkListResponse {
  items: ChunkItem[];
  total: number;
  limit: number;
  offset: number;
}

export interface SearchHit {
  chunk_id: string;
  document_id: string;
  document_title: string;
  source_type: string;
  project_id: string | null;
  section: string | null;
  page_start: number | null;
  page_end: number | null;
  snippet: string;
  score: number;
  lexical_score?: number | null;
  semantic_score?: number | null;
  rerank_score?: number | null;
  match_sources?: string[];
  is_confidential: boolean;
  current_version: number;
}

export interface SearchResponse {
  query: string;
  mode?: RetrievalMode | string;
  mode_used?: string;
  rerank_mode_used?: string;
  lexical_available?: boolean;
  semantic_available?: boolean;
  degraded_reason?: string | null;
  items: SearchHit[];
  total: number;
}

export interface VerificationReport {
  verified: boolean;
  confidence: number;
  supported_claims: number;
  total_claims: number;
  cited_documents: string[];
  invalid_citations: string[];
  unsupported_warnings: string[];
  prompt_injection_detected: boolean;
  verification_mode: string;
  retrieval_attempts: number;
}

export interface MessageItem {
  id: string;
  conversation_id: string;
  role: "user" | "assistant" | string;
  content: string;
  run_id: string | null;
  citations_json: CitationRef[] | null;
  verification_json?: VerificationReport | null;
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
  intent?: string;
  execution_plan?: string[];
}

export type MemoryType = "episodic" | "semantic" | "procedural" | "project";
export type MemoryStatus = "pending" | "active" | "superseded" | "archived" | "disabled";
export type RetentionPolicy = "retain" | "session" | "30_days" | "90_days" | "365_days";

export interface MemoryEvidence {
  id: string;
  memory_id: string;
  source_id: string | null;
  document_id: string | null;
  chunk_id: string | null;
  message_id: string | null;
  evidence_location: string | null;
  excerpt: string | null;
  created_at: string;
}

export interface MemoryItem {
  id: string;
  user_id: string;
  project_id: string | null;
  memory_type: MemoryType;
  subject: string;
  predicate: string;
  object: string;
  content: string;
  confidence: number;
  status: MemoryStatus;
  source_type: string;
  valid_from: string;
  valid_until: string | null;
  superseded_by: string | null;
  consolidated_from_json: string[] | null;
  is_confidential: boolean;
  retention_policy: RetentionPolicy;
  last_verified_at: string | null;
  created_at: string;
  updated_at: string;
  evidence: MemoryEvidence[];
}

export interface MemoryListResponse {
  items: MemoryItem[];
  total: number;
  limit: number;
  offset: number;
}

export interface MemoryCreatePayload {
  memory_type: MemoryType;
  subject: string;
  predicate: string;
  object: string;
  content?: string | null;
  project_id?: string | null;
  confidence?: number;
  is_confidential?: boolean;
  retention_policy?: RetentionPolicy;
  evidence_location?: string | null;
  excerpt?: string | null;
}

export interface MemoryUpdatePayload {
  memory_type?: MemoryType;
  subject?: string;
  predicate?: string;
  object?: string;
  content?: string;
  status?: MemoryStatus;
  project_id?: string | null;
  is_confidential?: boolean;
  retention_policy?: RetentionPolicy;
  mark_verified?: boolean;
}

export interface MemoryExtractPayload {
  text: string;
  project_id?: string | null;
  source_type?: string;
  document_id?: string | null;
  chunk_id?: string | null;
  message_id?: string | null;
  evidence_location?: string | null;
}

export interface MemoryExtractResponse {
  created_count: number;
  updated_count: number;
  superseded_count: number;
  items: MemoryItem[];
}

export interface MemoryMergePayload {
  memory_ids: string[];
  merged_content?: string | null;
  memory_type?: MemoryType | null;
}

export interface MemorySettingsResponse {
  auto_memory_extraction: boolean;
}

export interface MemoryExportResponse {
  exported_at: string;
  total: number;
  memories: MemoryItem[];
}

export interface SseMemorySummary {
  id: string;
  memory_type: MemoryType;
  content: string;
  status: MemoryStatus;
}

export interface SseMemoriesEvent {
  created: number;
  updated: number;
  superseded: number;
  items: SseMemorySummary[];
}

export type ActionType =
  | "create_task"
  | "create_memory"
  | "draft_github_issue"
  | "draft_email"
  | "project_note";
export type ActionStatus = "pending" | "approved" | "rejected" | "executed";
export type PermissionTier = "prepare" | "write";
export type TaskStatus = "todo" | "in_progress" | "done";
export type TaskPriority = "low" | "medium" | "high";

export interface ProposedActionItem {
  id: string;
  user_id?: string;
  project_id: string | null;
  conversation_id?: string | null;
  run_id: string | null;
  title: string;
  action_type: ActionType;
  permission_tier: PermissionTier;
  status: ActionStatus;
  target_tool: string;
  payload_json: Record<string, unknown>;
  rationale: string;
  decision_note?: string | null;
  execution_result_json?: Record<string, unknown> | null;
  decided_at?: string | null;
  created_at: string;
  updated_at?: string;
}

export interface ActionListResponse {
  items: ProposedActionItem[];
  total: number;
  limit: number;
  offset: number;
}

export interface ActionCreatePayload {
  title: string;
  action_type: ActionType;
  permission_tier?: PermissionTier;
  target_tool?: string;
  project_id?: string | null;
  payload?: Record<string, unknown>;
  rationale?: string;
}

export interface TaskItem {
  id: string;
  user_id: string;
  project_id: string | null;
  source_action_id: string | null;
  title: string;
  description: string;
  status: TaskStatus;
  priority: TaskPriority;
  due_date: string | null;
  created_at: string;
  updated_at: string;
}

export interface TaskListResponse {
  items: TaskItem[];
  total: number;
  limit: number;
  offset: number;
}

export interface TaskCreatePayload {
  title: string;
  description?: string;
  project_id?: string | null;
  priority?: TaskPriority;
  due_date?: string | null;
}

export interface TaskUpdatePayload {
  title?: string;
  description?: string;
  status?: TaskStatus;
  priority?: TaskPriority;
  project_id?: string | null;
  due_date?: string | null;
}

export interface ActionDecisionResponse {
  action: ProposedActionItem;
  created_task: TaskItem | null;
  resumed_run_status: string | null;
}
