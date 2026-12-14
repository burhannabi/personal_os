# 03 — Data Model, Synchronization & Backend API Specification

> Covers Layer 2 (Backend API) and Layer 5 (PostgreSQL, Qdrant, Neo4j, Redis): canonical database schemas, transactional outbox synchronization, and REST/SSE contracts.

---

## 1. Storage Engine Responsibilities

Do not collapse everything into a single JSON blob or vector collection. Assign clear ownership per datastore:

| Engine | Role | Source of Truth? | Key Responsibilities |
|---|---|---|---|
| **PostgreSQL** | Primary System of Record | **Yes (Canonical)** | Users, projects, connectors, sources, documents, versions, chunks (+ FTS), conversations, messages, memories, memory evidence, tasks, actions, audit logs, outbox events, eval runs, LangGraph checkpoints |
| **Qdrant** | Vector & Hybrid Index | Derived (Rebuildable) | Dense embeddings (and optional sparse/BM25 vectors) for chunks and memory items |
| **Neo4j** | Knowledge Graph | Derived (Rebuildable) | Entities (`Person`, `Project`, `Decision`, etc.) and typed/temporal relationships |
| **Redis** | Coordination & Ephemeral State | Ephemeral | Caching, Celery broker/result backend, short-lived SSE run-event streaming |

---

## 2. Canonical PostgreSQL Schema

> **Hardening Note**: All 13 tables from the original specification are preserved below, supplemented with **Specification Extensions** (`projects`, `outbox_events`, `eval_runs`/`eval_results`, bitemporal/privacy columns on `memories`, and version/citation columns on `chunks`) required by other sections of the architecture.

### Core Tables

| Table | Core Fields (Original Spec) | Required Hardening Additions |
|---|---|---|
| `users` | `id`, `email`, `password_hash` | `role`, `is_active`, `created_at` |
| `projects` *(extension)* | — | `id`, `user_id`, `name`, `slug`, `description`, `status`, `created_at` |
| `connectors` | `id`, `user_id`, `provider`, `config` | `permission_scope`, `status`, `last_synced_at`, `created_at` |
| `sources` | `id`, `connector_id`, `external_id` | `project_id`, `remote_version`, `access_policy`, `excluded`, `updated_at` |
| `documents` | `id`, `title`, `source_id`, `content_hash` | `user_id`, `project_id`, `source_type`, `storage_uri`, `index_status`, `is_confidential`, `deleted_at`, `created_at` |
| `document_versions` | `id`, `document_id`, `version`, `created_at` | `content_hash`, `is_current` |
| `chunks` | `id`, `document_id`, `content`, `metadata` | `document_version_id`, `section`, `page_start`, `page_end`, `access_scope`, `search_vector` (`tsvector`) |
| `conversations` | `id`, `user_id`, `title` | `project_id`, `created_at`, `updated_at` |
| `messages` | `id`, `conversation_id`, `role`, `content` | `run_id`, `citations_json`, `created_at` |
| `memories` | `id`, `type`, `content`, `confidence`, `status` | `user_id`, `project_id`, `subject`, `predicate`, `object`, `valid_from`, `valid_until`, `superseded_by`, `is_confidential`, `retention_policy`, `created_at`, `deleted_at` |
| `memory_evidence` | `memory_id`, `source_id`, `evidence_location` | `document_id`, `chunk_id`, `message_id`, `excerpt`, `created_at` |
| `tasks` | `id`, `title`, `status`, `due_at` | `user_id`, `project_id`, `source_action_id`, `priority`, `created_at` |
| `actions` | `id`, `tool_name`, `arguments`, `approval_status` | `user_id`, `run_id`, `mcp_server`, `permission_tier`, `approved_by`, `executed_at`, `result_json`, `created_at` |
| `audit_logs` | `id`, `user_id`, `action`, `timestamp` | `resource_type`, `resource_id`, `actor_type`, `outcome`, `details_json` |
| `outbox_events` *(extension)* | — | `id`, `aggregate_type`, `aggregate_id`, `event_type`, `payload_json`, `status`, `retry_count`, `next_retry_at`, `created_at`, `processed_at` |
| `eval_runs` *(extension)* | — | `id`, `suite_name`, `git_sha`, `metrics_json`, `created_at` |
| `eval_results` *(extension)* | — | `id`, `eval_run_id`, `case_id`, `passed`, `score_json`, `details_json` |

**Indexing & Integrity Rules**:
* Unique constraints for idempotency: `(connector_id, external_id)` on `sources`, `(document_id, version)` on `document_versions`, `(user_id, content_hash, source_id)` where appropriate.
* Foreign keys with explicit deletion/cascade policies across `documents -> document_versions -> chunks` and `memories -> memory_evidence`.
* GIN index on `chunks.search_vector` (plus `pg_trgm` on exact identifiers) and B-tree indexes on `user_id`, `project_id`, `status`, `valid_from`, `valid_until`, and `outbox_events(status, next_retry_at)`.

---

## 3. Neo4j Knowledge Graph Schema

### Node Types (9 Labels)
`Person`, `Project`, `Document`, `Concept`, `Technology`, `Decision`, `Task`, `Event`, `Memory`.

### Core Relationship Types
```cypher
(Person)-[:WORKED_ON]->(Project)
(Project)-[:USES]->(Technology)
(Project)-[:DOCUMENTED_IN]->(Document)
(Person)-[:MADE]->(Decision)
(Decision)-[:SUPERSEDES]->(Decision)
(Task)-[:BELONGS_TO]->(Project)
(Document)-[:MENTIONS]->(Concept)
```

**Provenance & Rebuildability Rules**:
* Every derived graph node/edge stores `source_pg_id` (and `source_type` / `valid_from` / `valid_until`) linking back to PostgreSQL so Neo4j can be audited or wiped and rebuilt deterministically from PostgreSQL.

---

## 4. Transactional Outbox Synchronization

Never let an AI agent perform uncoordinated writes directly across PostgreSQL, Qdrant, and Neo4j (distributed 2PC across all three will fail under partial outages). Use the **Transactional Outbox Pattern**:

```mermaid
sequenceDiagram
    participant API as FastAPI / Service
    participant PG as PostgreSQL
    participant OB as outbox_events (PG)
    participant W as Outbox Worker (Celery)
    participant Q as Qdrant
    participant N as Neo4j

    API->>PG: BEGIN TRANSACTION
    API->>PG: Insert/Update/Soft-Delete canonical record
    API->>OB: Insert outbox event (pending)
    API->>PG: COMMIT
    W->>OB: Poll pending / due events
    W->>Q: Upsert or idempotent delete vectors
    W->>N: Upsert or detach-delete nodes/edges
    alt Both succeed
        W->>OB: Mark event processed
    else Transient failure
        W->>OB: Increment retry_count & schedule backoff
    end
```

* **Idempotent Deletions**: Delete handlers (`memory.deleted`, `document.deleted`, `user.purge_all`) must succeed cleanly even if the target point or node was already removed from Qdrant, Neo4j, or Redis.

---

## 5. Backend Architecture & Modules (FastAPI)

**Rule**: Keep FastAPI route handlers thin—validate Pydantic request/response models, enforce authentication/permissions, and delegate business logic to `services/` and `workflows/`.

### Ten Core Backend Modules

| Module | Responsibilities |
|---|---|
| `Authentication` | Users, sessions, RBAC, token/session checks |
| `Conversations` | Chat history, threads, message storage |
| `Ingestion` | File uploads, validation, connector imports, incremental hashing |
| `Retrieval` | Hybrid semantic/lexical/graph/temporal search and reranking |
| `Memory` | Extraction, consolidation, provenance, lifecycle ops, cascading deletion |
| `Agents` | Execute LangGraph workflows and handle HITL interrupts/resumes |
| `MCP Manager` | Discover, scope, validate, timeout, and invoke connected MCP servers |
| `Actions` | Persist proposed actions, enforce permission tiers, execute approved writes |
| `Audit` | Immutable tracking of sensitive reads, writes, tool calls, and deletions |
| `Evaluation` | Run repeatable RAG, memory, and agent benchmarks and serve quality metrics |

---

## 6. REST & SSE API Contract (`/api/v1`)

### Core Endpoints (Original Blueprint)

| Method | Endpoint | Purpose |
|---|---|---|
| `POST` | `/api/v1/auth/login` | User authentication |
| `POST` | `/api/v1/chat` | Start a conversation turn (returns `run_id`) |
| `GET` | `/api/v1/chat/stream/{run_id}` | Stream SSE response tokens, agent progress, and approval interrupts |
| `GET` | `/api/v1/conversations` | List conversations |
| `POST` | `/api/v1/documents/upload` | Upload documents |
| `GET` | `/api/v1/documents` | Retrieve document library |
| `GET` | `/api/v1/search` | Hybrid search across indexed information |
| `GET` | `/api/v1/memories` | Retrieve memory items |
| `PATCH` | `/api/v1/memories/{id}` | Edit, approve, or toggle confidentiality on a memory |
| `DELETE` | `/api/v1/memories/{id}` | Delete a memory (triggers cascading outbox purge) |
| `GET` | `/api/v1/graph` | Retrieve knowledge graph nodes & edges |
| `GET` | `/api/v1/timeline` | Retrieve chronological historical events |
| `GET` | `/api/v1/actions` | List proposed & historical actions |
| `POST` | `/api/v1/actions/{id}/approve` | Approve an action and resume LangGraph execution |
| `POST` | `/api/v1/connectors` | Connect/configure a data source |

### Recommended Spec Extensions (Closing Feature Gaps)

| Method | Endpoint | Purpose |
|---|---|---|
| `POST` | `/api/v1/auth/logout` | Terminate active session |
| `GET` | `/api/v1/conversations/{id}` | Retrieve thread messages & citations |
| `GET` | `/api/v1/documents/{id}/content` | Fetch original file/page excerpt for clickable citation previews |
| `DELETE` | `/api/v1/documents/{id}` | Delete document & propagate chunk/vector/graph purge |
| `POST` | `/api/v1/memories/merge` | Merge duplicate memories while retaining provenance |
| `GET` | `/api/v1/memories/export` | Export all memories + provenance JSON |
| `DELETE` | `/api/v1/memories` | Delete all user memories / execute privacy purge |
| `POST` | `/api/v1/actions/{id}/reject` | Reject a pending action and resume workflow |
| `GET` / `POST` / `PATCH` | `/api/v1/projects`, `/api/v1/tasks` | Manage projects and productivity tasks |
| `DELETE` | `/api/v1/connectors/{id}` | Revoke and disconnect a source |
| `GET` | `/api/v1/audit` | Query audit logs |
| `GET` / `POST` | `/api/v1/evals`, `/api/v1/evals/run` | Inspect AI Quality Dashboard metrics and trigger eval runs |
