# 01 — Multi-Agent Orchestration, LangGraph Workflow & Local LLM Routing

> Covers Layer 3 (Agent Orchestration & Local LLMs): specialist agent responsibilities, reconstructed LangGraph state machine, persistence/HITL mechanics, and Ollama model routing.

---

## 1. Agent Topology & Role Clarification

> **Clarification Note**: The original blueprint describes *"seven specialist agents plus one orchestrator"*, numbers Agents 1–7 (1 Orchestrator + 6 specialists), and additionally calls out a **Reasoning Agent** in Section 3 and the Section 7 execution plan. To make the topology unambiguous in code, this architecture models **1 Orchestrator + 7 Specialist Steps/Agents** (6 domain specialists plus the **Synthesis / Reasoning Agent** node that drafts grounded responses from combined evidence).

**Core Design Rule**: Do **not** run every agent on every prompt. The Orchestrator selectively dispatches only the agents needed for the classified intent.

### Agent 1 — Orchestrator Agent
The control plane of the graph.
* **Responsibilities**:
  * Classify user intent and request complexity (simple lookup vs. cross-source research vs. action request).
  * Build a selective `execution_plan` choosing only required agents.
  * Dispatch subtasks and track execution progress via `run_id` SSE events.
  * Decide whether human-in-the-loop (HITL) approval is required before executing external or mutating actions.
* **Example Plan** (*"Summarize my last three months of work and identify unfinished tasks."*):
  1. Retrieve work history -> **Research Agent**
  2. Retrieve relevant memories -> **Memory Agent**
  3. Retrieve tasks and project relationships -> **Knowledge Graph Agent**
  4. Reconstruct chronological activity -> **Timeline Agent**
  5. Synthesize and verify summary -> **Reasoning + Verification Agents**

### Agent 2 — Memory Management Agent
Determines what information should enter, update, or leave long-term memory.
* **Identifies**: Long-term preferences, personal/professional facts, project metadata, architectural decisions, deadlines, repeated behaviors, changed facts, and stale/obsolete facts.
* **Conflict/Supersession Example**:
  * Turn 1: *"I'm developing an application using FastAPI and PostgreSQL."*
  * Turn 2: *"I've decided to replace PostgreSQL with MongoDB for this application."*
  * **Behavior**: Preserves both historical events in the timeline/evidence log, creates the new fact, and marks the prior database decision as `superseded` rather than storing contradictory active truths.

### Agent 3 — Research Agent
Searches the unified knowledge base and authorized external connectors.
* **Capabilities**: Dense semantic search, lexical/keyword search, hybrid RRF search, document retrieval, date/source/folder/permission filtering, multi-document synthesis, and read-only MCP tool invocations (e.g., searching GitHub or local files).

### Agent 4 — Knowledge Graph Agent
Reasons over explicit multi-hop relationships in Neo4j.
* **Example Entities**: `Project: Personal AI OS`, `Technology: LangGraph`, `Document: Architecture specification`, `Decision: Use PostgreSQL for structured storage`, `Task: Implement long-term memory`.
* **Questions Answered**:
  * *"Which projects use LangGraph?"*
  * *"Which decisions are related to PostgreSQL?"*
  * *"What tasks belong to project X?"*
  * *"Which documents support this architecture decision?"*

### Agent 5 — Timeline Agent
Reasons over bitemporal history and state evolution.
* **Identifies**: When an event or decision occurred (`valid_from` / `valid_until`) vs. when a document was uploaded/indexed (`created_at`), what is currently active, what superseded what, and what remains open.
* **Example**: *"What was my original plan, and how has it evolved?"*

### Agent 6 — Planning & Action Agent
Converts retrieved knowledge into structured proposals and executable actions.
* **Capabilities**: Generate project task lists, draft GitHub issues/PRs, prepare meeting notes, create productivity tasks, propose weekly plans, or suggest document categorization.
* **Constraint**: Can autonomously *propose* actions (`Prepare` tier), but execution (`Write` tier) must pass application-level permission checks and explicit human approval.

### Agent 7 — Synthesis / Reasoning Agent
Combines `retrieved_memories`, `retrieved_documents`, `graph_context`, and `timeline_events` into a coherent, structured `draft_answer` grounded exclusively in retrieved evidence with inline source references.

### Agent 8 — Verification Agent
Quality and grounding gate before streaming the final answer.
* **Responsibilities**:
  * Verify important factual claims against retrieved evidence.
  * Confirm every citation points to an actual retrieved source passage/page.
  * Flag unsupported statements, low-confidence findings, missing context, and conflicting versions (e.g., Research returns a MongoDB chunk while the latest architecture doc specifies PostgreSQL).
  * Trigger an **Additional Retrieval** loop if evidence is insufficient.
* **Hardening Note**: Pair deterministic structural checks (verifying cited `document_id`, `chunk_id`, page bounds, and exact identifiers exist in `evidence`) with LLM-based faithfulness verification so verification remains fast and catchable on local hardware.

---

## 2. LangGraph Workflow Architecture

LangGraph is chosen because the workflow requires shared typed state, conditional branching, bounded retrieval retries, durable execution checkpoints, and pause/resume HITL approvals.

### Reconstructed Execution Graph

```mermaid
flowchart TD
    U["User Question"] --> IC["Intent Classification"]
    IC --> BEP["Build Execution Plan"]

    BEP --> RM["Retrieve Memory"]
    BEP --> RS["Research Sources"]
    BEP --> EKG["Explore Knowledge Graph"]
    BEP --> RT["Retrieve Timeline"]

    RM --> CE["Combine Evidence"]
    RS --> CE
    EKG --> CE
    RT --> CE

    CE --> GA["Generate Answer (Reasoning)"]
    GA --> VS["Verify Sources"]
    VS --> ES{"Evidence Sufficient?"}

    ES -->|"No"| AR["Additional Retrieval"]
    AR --> CE

    ES -->|"Yes"| ACT{"Action Requested?"}
    ACT -->|"No"| SFA["Stream Final Answer"]
    ACT -->|"Yes"| PA["Prepare Action"]
    PA --> HA{"Human Approval"}

    HA -->|"Approved"| EMT["Execute MCP Tool"]
    EMT --> SFA
    HA -->|"Rejected"| SFA

    SFA --> FIN["Finish"]
```

> **Routing Note**: `BEP` dispatches selectively to the subset of `[RM, RS, EKG, RT]` specified in `execution_plan` (via LangGraph conditional edges or `Send()` fan-out), rather than invoking all four unconditionally. Bounded retry tracking (`retrieval_attempts`) should cap the `Evidence Sufficient? -> No -> Additional Retrieval` loop (e.g., max 2 retries) to avoid infinite loops on local models.

---

## 3. Workflow State, Node Contracts & Persistence

### Shared State Definition

```python
from typing import Any, Literal, Optional, TypedDict


class PersonalOSState(TypedDict):
    user_id: str
    conversation_id: str
    run_id: str

    question: str
    intent: str

    execution_plan: list[str]
    retrieval_attempts: int

    retrieved_memories: list[dict[str, Any]]
    retrieved_documents: list[dict[str, Any]]
    graph_context: list[dict[str, Any]]
    timeline_events: list[dict[str, Any]]

    evidence: list[dict[str, Any]]

    draft_answer: str
    verification_result: dict[str, Any]

    proposed_actions: list[dict[str, Any]]
    approval_status: Literal["not_required", "pending", "approved", "rejected"]

    final_answer: str
```

> **Implementation Guidance**: Replace raw `dict` payloads inside nodes with strict Pydantic v2 models (`EvidenceItem`, `VerificationReport`, `ProposedAction`) and enforce tenant/user authorization filters (`user_id`, `allowed_scopes`) inside services—never pass unrestricted user data between nodes.

### Example Node Implementation

```python
def retrieve_memory(state: PersonalOSState) -> dict[str, Any]:
    query = state["question"]
    memories = memory_service.search(
        user_id=state["user_id"],
        query=query,
    )
    return {"retrieved_memories": memories}
```

### Conditional Routing Examples
1. **Read-Only Status Query**: *"What's the status of my projects?"* -> Orchestrator schedules `memory + research + timeline`, skips graph/action nodes, verifies, and streams final answer.
2. **Action Request**: *"Create a task to complete the authentication module tomorrow."* -> Orchestrator routes to `planning -> prepare_action`, persists a `pending` action record, triggers a LangGraph `interrupt()` checkpoint, and waits until the user approves or rejects via `POST /api/v1/actions/{id}/approve` (or `/reject`).

### Persistence Separation & SSE Execution Mechanics

| Mechanism | Responsibility | Backing Store |
|---|---|---|
| **LangGraph Checkpointer** | Per-thread/per-`run_id` execution state, mid-workflow recovery if browser closes, pause/resume across HITL approval checkpoints | PostgreSQL (`AsyncPostgresSaver`) |
| **Long-Term Store / Memory Engine** | Durable cross-conversation facts, decisions, preferences, and project context | PostgreSQL + Qdrant + Neo4j |
| **SSE Event Stream (`run_id`)** | Live step status (`intent`, `research`, `verify`), token chunks, and `interrupt` prompts | Redis Streams/PubSub or PostgreSQL event log supporting `Last-Event-ID` reconnects |

* **HITL Resume Flow**: `POST /api/v1/actions/{id}/approve` or `POST /api/v1/actions/{id}/reject` validates RBAC ownership, updates the `actions` table + `audit_logs`, and invokes LangGraph `Command(resume=...)` on the checkpointed `thread_id`/`run_id`.

---

## 4. Local LLM Architecture & Ollama Model Routing

All inference runs locally via **Ollama** (supporting tool calling and structured JSON outputs) so core features incur zero external LLM API cost.

### Task-to-Model Requirement Matrix

| Task | Model Requirement |
|---|---|
| Intent classification | Small, fast instruction model |
| Memory extraction | Strong structured-output model |
| Entity extraction | Small or medium instruction model |
| Complex research | Strong reasoning model |
| Answer generation | Good instruction-following model |
| Verification | Independent model or deterministic + rule-based checks |
| Embeddings | Dedicated embedding model (e.g., `nomic-embed-text`) |
| Reranking | Lightweight cross-encoder / local reranker (enabled only when evals show lift) |

### `ModelRouter` Interface

```python
class ModelRouter:
    def get_model(self, task: str):
        if task == "classification":
            return self.small_model
        if task == "memory_extraction":
            return self.structured_model
        if task == "reasoning":
            return self.reasoning_model
        if task == "verification":
            return self.verification_model
        raise ValueError(f"Unsupported task: {task}")
```

### Structured Memory Extraction Schema

```python
from typing import Literal, Optional
from pydantic import BaseModel


class MemoryCandidate(BaseModel):
    memory_type: Literal["episodic", "semantic", "procedural", "project"]
    subject: str
    predicate: str
    object: str
    confidence: float
    source_reference: str
    valid_from: Optional[str] = None
```

Validation rules before persistence: check `confidence` threshold, verify `source_reference` resolves to an authorized message/chunk ID, and evaluate user memory policy (e.g., auto-extract enabled vs. manual approval).

### MacBook Unified-Memory Performance Guidance (Critical)

Because MacBooks share unified memory between CPU/GPU and OS workloads:
* **Avoid Model-Swap Thrashing**: Calling 3–4 distinct generation models in one turn forces Ollama to unload and reload multi-GB model weights from disk, degrading a ~8s trace to 30–90s+.
* **Recommended Local Profile**:
  * **Default Dev Profile**: Map `classification`, `memory_extraction`, `reasoning`, and `answer_generation` in `ModelRouter` to **one resident compact quantized model** (e.g., a quantized Qwen3 or Llama 3.2 model fitting comfortably in RAM) plus **one tiny resident embedding model** (`nomic-embed-text`), differentiating tasks via system prompts and Pydantic schemas.
  * **Verification Optimization**: Run deterministic citation/entity matching in Python first; invoke an LLM faithfulness pass only on claims with low overlap or detected conflicts.
  * **Scaled Profile**: Enable distinct models in `ModelRouter` only on high-memory machines (`OLLAMA_MAX_LOADED_MODELS` tuned appropriately) or dedicated inference hosts.
