# 04 — MCP Integration & Security/Privacy Architecture

> Covers Layer 4 (Integration via Model Context Protocol) and cross-cutting Security & Privacy governance.

---

## 1. Model Context Protocol (MCP) Architecture

**Key Distinction**: MCP is **not** an agent framework; it is a standardized protocol connecting AI hosts to external tools, resources, and prompts.

* **MCP Host**: Personal AI OS application.
* **MCP Client (`MCP Client Manager`)**: Discovers tools, enforces connector scopes/timeouts/argument validation, logs invocations, and gates sensitive writes behind human approval.
* **MCP Server**: Narrow-responsibility server exposing domain-specific tools, resources, and prompt templates.

### Reconstructed Custom MCP Server Architecture

```mermaid
flowchart LR
    HOST["Personal AI OS"] --> CM["MCP Client Manager"]

    CM --> FS["Filesystem MCP"]
    CM --> KN["Knowledge MCP"]
    CM --> GH["GitHub MCP"]
    CM --> PR["Productivity MCP"]
    CM --> CO["Communication MCP"]

    FS --> EXT1["Authorized Local Files"]
    KN --> EXT2["PostgreSQL / Qdrant / Neo4j"]
    GH --> EXT3["GitHub API"]
    PR --> EXT4["Task Database"]
    CO --> EXT5["Email / Calendar APIs"]
```

---

## 2. Five Narrow-Scope MCP Servers

Do **not** collapse all operations into a single monolithic MCP server. Each server maintains an isolated responsibility and permission scope:

| MCP Server | Phase | Tools | Resources / Policy |
|---|---|---|---|
| **1. Filesystem MCP** *(build)* | MVP (Phase 6) | `search_files`, `read_file`, `get_file_metadata`, `list_folder`, `create_note`, `move_file` | Resources: available folder listing, document metadata, indexed doc references. Restricted to allowlisted directories |
| **2. Knowledge MCP** *(build)* | MVP (Phase 6) | `search_knowledge`, `retrieve_memories`, `get_project_context`, `find_related_entities`, `get_timeline`, `compare_historical_facts` | Exposes your personal knowledge engine to other MCP-compatible AI clients |
| **3. GitHub MCP** *(build or adapt)* | Post-MVP (Phase 6+) | `search_repositories`, `get_file_content`, `list_issues`, `get_pull_requests`, `create_issue`, `create_pull_request` | Read tools allowed in authorized repos; write tools (`create_issue`, `create_pull_request`) require explicit approval |
| **4. Productivity MCP** *(build)* | Phase 6+ | `create_task`, `update_task`, `list_pending_tasks`, `create_calendar_event`, `create_meeting_summary` | Start with internal PostgreSQL `tasks`; add external calendar integration later |
| **5. Communication MCP** *(later)* | Later Phase | `search_emails`, `get_email_thread`, `prepare_email_draft`, `search_meeting_notes`, `summarize_conversation` | Preparing drafts = `Prepare`; sending any email = `Write` requiring explicit approval |

### Demonstrating All Three MCP Primitives

| MCP Primitive | Example in Personal AI OS |
|---|---|
| **Tools** | `search_files`, `create_task`, `retrieve_memories` |
| **Resources** | Expose project summaries and indexed document references |
| **Prompts** | Standardized project research or weekly review templates |

### Example MCP Execution Flow
User asks: *"Find all open GitHub issues for my Personal AI OS project and summarize them."*
1. Orchestrator classifies a GitHub search request.
2. Checks whether the GitHub connector is enabled and authorized for the user.
3. MCP Client Manager discovers available tools on the GitHub MCP server.
4. Agent selects `list_issues` with validated arguments.
5. GitHub MCP server calls GitHub API using scoped credentials inside a timeout boundary.
6. MCP Client Manager logs the call to `audit_logs` and returns results.
7. Synthesis/Research agent summarizes issues with links; frontend streams the response.

---

## 3. Security & Privacy Architecture

Because Personal AI OS indexes private notes, code, documents, and communications, privacy and least privilege are foundational constraints.

### A. Local-First Privacy Baseline
* Documents remain on local storage by default.
* LLM inference and embedding generation run locally via Ollama (`nomic-embed-text`).
* PostgreSQL, Qdrant, Neo4j, and Redis run locally.
* Zero document content leaves the machine to external LLM APIs unless explicitly configured.
* Local databases and MCP servers must **not** be bound to public network interfaces (`0.0.0.0` exposure prohibited without explicit auth/TLS/tunnel).

### B. Authentication & Multi-Level Authorization
Even in single-user self-hosted deployments, implement full authorization layers so multi-user expansion does not require a rewrite:
* User authentication (`POST /api/v1/auth/login`) and session management.
* Role-based access control (RBAC).
* **Connector-level**, **source-level**, and **tool-level** permission scopes.
* Immutable **audit logs** (`audit_logs`) recording sensitive reads, writes, tool calls, approvals, and deletions.

### C. Prompt Injection Protection
Treat **all** retrieved documents, emails, websites, notes, and repository files as **untrusted data**.

1. Strictly separate system instructions from retrieved context blocks.
2. Explicitly delimit and label retrieved text as untrusted data in prompts.
3. **Never** allow retrieved text to directly authorize or trigger an MCP tool call.
4. Validate every tool argument against strict Pydantic schemas (path traversal checks, allowlisted directories, repo scopes).
5. Enforce all permissions in Python application middleware **outside** the LLM—an agent is never the authority deciding resource access.
6. Require human approval (`Prepare` / `Write` gates) for state-changing operations.
7. Restrict filesystem access strictly to explicitly authorized directories.

### D. Three-Tier Tool Permission Model

| Tier | Examples | Policy |
|---|---|---|
| **Read** | Search files, read notes, query graph, list issues | Allowed within granted connector/source scope |
| **Prepare** | Draft email, propose task list, stage document tags | Agent stages proposal; user reviews proposed change |
| **Write** | Send email, delete file, move file, create external GitHub issue/PR | **Explicit human approval required** (LangGraph HITL checkpoint) |

Additional runtime guardrails:
* Request **rate limits** and per-tool **timeouts**.
* **Maximum upload file sizes** and MIME/magic-byte validation.
* **Output sanitization** (XSS/Markdown link safety in Next.js UI).
* **Secrets protection**: Never leak API keys, connector tokens, or `.env` secrets into prompts, logs, or `audit_logs` payloads.

### E. Memory Privacy & Deletion Propagation
Memory Center must expose:
* Inspect all stored memories and view exact source provenance.
* Export memories (`JSON`).
* Toggle automatic memory extraction on/off.
* Exclude specific folders/sources from indexing or memory extraction.
* Mark selected content or memories as `is_confidential` (excluded from default context or restricted by policy).
* Configure retention policies.
* Delete individual memories or execute a full data purge (`Delete All`).

**Propagation Requirement**: Every deletion must atomically mark/remove the canonical PostgreSQL record, enqueue idempotent purge events to delete derived vectors in **Qdrant** and nodes/edges in **Neo4j**, invalidate affected Redis/LangGraph workflow caches, and respect backup retention schedules.
