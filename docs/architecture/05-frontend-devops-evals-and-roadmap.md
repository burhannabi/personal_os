# 05 — Frontend UI, DevOps, Observability, Evals & Execution Roadmap

> Covers Layer 1 (Frontend), Layer 7 (DevOps, CI/CD, Observability, Testing/Evals), post-MVP differentiators, the 16-week build plan, and the 15-item MVP checklist.

---

## 1. Frontend Architecture (Layer 1)

Designed to feel like a synthesis of ChatGPT, Notion, Obsidian, and a project management workspace, built with **Next.js App Router** (combining server and client components cleanly).

### Technology Choices

| Technology | Purpose |
|---|---|
| `Next.js + TypeScript` | Application framework (App Router) |
| `Tailwind CSS` | Styling |
| `shadcn/ui` | Accessible UI component primitives |
| `React Flow` | Interactive agent execution & knowledge graph visualization |
| `TanStack Query` | Server state caching, pagination & mutations |
| `Zustand` | Lightweight client/UI state |
| `Recharts` | Analytics and AI evaluation charts |
| `SSE` | Live streaming responses & agent progress events |

### Core Views (MVP) vs. Full Product Navigation

* **Six Core MVP/Core Surfaces (Section 5)**:
  1. **AI Workspace**: Main conversational UI with conversation history, streaming answers, live agent execution trace, source previews, clickable page citations, and follow-up suggestions.
  2. **Knowledge Library**: Indexed files, repositories, notes, and connectors; upload, tags, filters, version history, indexing status, and source-level permissions.
  3. **Knowledge Graph Explorer**: Interactive React Flow graph connecting projects, concepts, people, documents, decisions, and tasks.
  4. **Memory Center**: Inspect what the AI remembers, exact source provenance, last verified date; edit, approve, merge, mark confidential, disable, or delete memories.
  5. **Timeline**: Chronological feed of events, discussions, decisions, and task updates supporting historical diffs (*"What changed between August and November?"*).
  6. **Action Center**: AI-proposed tasks, pending human approvals, connector status, and audit trail of executed actions.
* **Full 11-Section Navigation (Section 20)**:
  `1. Dashboard` · `2. AI Workspace` · `3. Knowledge Library` · `4. Knowledge Graph` · `5. Memory Center` · `6. Timeline` · `7. Projects` · `8. Tasks and Actions` · `9. Integrations` · `10. AI Evaluation Dashboard` · `11. Settings and Security`.

---

## 2. DevOps, Containers, CI/CD & Observability (Layer 7)

### A. Docker Compose (Development Baseline)

Start with Docker Compose rather than Kubernetes—get the full application stable before adding cluster orchestration.

| Service | Purpose | Adoption Timing |
|---|---|---|
| `web` (Next.js) | Frontend UI | Phase 1 |
| `api` (FastAPI) | Backend API & LangGraph runtime | Phase 1 |
| `postgres` (PostgreSQL) | Canonical system of record (+ FTS & checkpoints) | Phase 1 |
| `ollama` (or host Ollama) | Local LLM & embedding inference | Phase 2 |
| `qdrant` | Vector & hybrid retrieval index | Phase 2 |
| `redis` | Cache, SSE event relay & Celery broker | Phase 3 / when async workers added |
| `worker` (Celery) | Ingestion, memory extraction & outbox index sync | Phase 3 / when async workers added |
| `neo4j` | Knowledge graph traversal | Phase 5 |

> **Cost & Resource Tip**: Keep a single compact quantized Ollama model loaded during local MacBook development, and introduce Neo4j, Celery/Redis, and Kubernetes progressively rather than running every service on day one.

### B. GitHub Actions CI/CD Pipeline (Reconstructed Flow)

```mermaid
flowchart TD
    DP["Developer Push"] --> GHA["GitHub Actions"]
    GHA --> LTC["Lint and Type Checks"]
    LTC --> UT["Unit Tests"]
    UT --> IT["Integration Tests"]
    IT --> SEC["Security Scans"]
    SEC --> DB["Docker Build"]
    DB --> CST["Container Smoke Tests"]
    CST --> PASS{"All Checks Passed?"}
    PASS -->|"No"| FAIL["Fail Pipeline"]
    PASS -->|"Yes"| PUB["Publish Image"]
    PUB --> DEP["Deploy"]
    DEP --> HC["Health Checks"]
```

9 automated CI stages per push/PR:
1. Dependency install · 2. Formatting checks · 3. Static type checks (`mypy`, TypeScript) · 4. Python unit tests (`pytest`) · 5. Frontend tests · 6. Integration tests (`Testcontainers`) · 7. Security scans · 8. Docker image builds · 9. Container smoke tests.

### C. Staged Kubernetes Deployment (`k3d` -> Production K8s)
Once Docker Compose is solid:
* Stage 1: Run stateless workloads (`Web Deployment`, `API Deployment`, `Ingestion Worker Deployment`, `Background Worker Deployment`) in local `k3d` against Compose-managed stateful databases if desired.
* Stage 2: Full Kubernetes-native manifests/Helm charts with StatefulSets/managed DBs, `Services`, `ConfigMaps`, `Secrets`, `Persistent Volumes`, `Ingress`, readiness/liveness probes, resource limits, and Horizontal Pod Autoscaling (HPA).

### D. Observability Stack

| Technology | What to Observe |
|---|---|
| `Prometheus` | CPU, RAM, API latency, Celery queue length |
| `Grafana` | Operational & latency dashboards |
| `Loki` | Structured application and worker logs |
| `OpenTelemetry` | Distributed traces across FastAPI, workers, DBs, and MCP calls |
| `Langfuse` | LLM calls, token usage, per-node latency, traces, and evaluation tracking |

Illustrative per-query trace breakdown (`Trace ID: abc-123`):
* Intent classification (`0.8s`) -> Memory retrieval (`0.4s`) -> Vector retrieval (`0.7s`) -> Knowledge graph query (`0.3s`) -> Timeline retrieval (`0.2s`) -> Answer generation (`4.5s`) -> Citation verification (`1.1s`) -> **Total: `8.0s`**.

---

## 3. Testing & Repeatable AI Evaluation Suite

### A. Traditional Software Engineering Testing

| Tool | Scope |
|---|---|
| `pytest` | Python unit tests |
| `pytest-asyncio` | Async services, LangGraph nodes & streams |
| `FastAPI TestClient` | REST/SSE endpoint contracts & auth |
| `Playwright` | Frontend end-to-end tests |
| `Testcontainers` | Real PostgreSQL, Qdrant, Neo4j, Redis integration tests |
| `Ruff` | Python linting & formatting |
| `mypy` | Static type safety |

Tests must cover CRUD operations, RBAC/permission boundaries, connector failures, outbox consistency, indexing retries, and cascading deletions.

### B. RAG Evaluation Dataset & Metrics

Example evaluation cases:

| Question | Expected Evidence |
|---|---|
| *"Which database did the project originally use?"* | Original architecture document |
| *"Which technology replaced it?"* | Latest decision record |
| *"Which project uses LangGraph?"* | Project documentation |
| *"What is the latest authentication decision?"* | Latest valid decision |
| *"Which task is still pending?"* | Open task record |

Metrics tracked: **Retrieval Recall@K**, **Mean Reciprocal Rank (MRR)**, **Citation correctness**, **Answer faithfulness**, **Context relevance**, and **Unsupported claim rate**.

### C. Memory Evaluation
Test multi-turn conversations containing: (1) new facts, (2) repeated facts, (3) contradictory facts, (4) updated facts, (5) temporary info, (6) explicit deletion requests, and (7) ambiguous statements.
Metrics tracked: **Memory extraction precision**, **Memory extraction recall**, **Duplicate rate**, **Conflict detection accuracy**, **Update correctness**, and **Deletion propagation correctness** (verifying Qdrant & Neo4j purge).

### D. Agent Routing & Deliberate Failure Evaluation

| User Request | Expected Orchestration |
|---|---|
| *"Summarize my PDF"* | `Research` |
| *"What do you remember about Project A?"* | `Memory + Research` |
| *"What changed last month?"* | `Timeline + Research` |
| *"Find related projects"* | `Knowledge Graph` |
| *"Create a GitHub issue"* | `Planning + MCP + Approval` |

Deliberate chaos/failure test cases:
* MCP server unavailable · LLM timeout · Corrupted PDF · Invalid tool arguments · Missing source evidence · Database unavailable · Duplicate ingestion events · Conflicting source documents.

### E. AI Quality Evaluation Dashboard
Displays live measured scores from `eval_runs` (never static or claimed numbers):
* `Retrieval Recall@5` · `Citation accuracy` · `Memory precision` · `Tool execution success`.

---

## 4. Seven Post-Core Differentiator Features

1. **Contradiction Detection Engine**: Detects conflicts (e.g., Doc A: *"backend uses FastAPI"* vs. Doc B: *"backend uses Django"*), inspects provenance/dates, determines supersession vs. version scoping, and prompts the user when unresolved.
2. **Automatic Knowledge Discovery**: Runs community detection + similarity over new documents to suggest grouping unrelated notes under a project.
3. **Personal Knowledge Graph Evolution**: Resolves aliases (e.g., *"Personal AI OS"*, *"AI Second Brain"*, *"Personal Knowledge Assistant"*), merges duplicates, archives stale edges, and detects isolated clusters.
4. **Personal Knowledge Gap Detector**: Audits a new project against engineering checklists (architecture, database, deployment, testing, security) and asks targeted questions to assemble a spec.
5. **Decision Intelligence**: Tracks decision history, rationale, and supersession chains.
   *(Corrected illustrative example matching Section 7's MongoDB switch vs. canonical PostgreSQL stack):*

   | Decision | Reason | Status |
   |---|---|---|
   | Use PostgreSQL | Relational & structured storage | Active (or Superseded in the Sec 7 MongoDB scenario) |
   | Adopt Qdrant | Dedicated vector retrieval | Active |
   | Add Neo4j | Graph relationships | Active |

6. **Proactive Knowledge Assistant**: User-controlled scheduled workflows (e.g., weekly digest summarizing updates, open tasks, changed decisions, upcoming deadlines, inactive projects, and priority suggestions).
7. **Cross-Application Action Automation**: Multi-MCP workflow (retrieve project notes -> list GitHub issues -> generate weekly engineering report -> prepare email draft -> hold at HITL approval gate).

---

## 5. Implementation Roadmap (8 Phases / 16 Weeks) & MVP Scope

> **Pacing Note**: The 16-week plan is a target for a disciplined solo build; prioritize the **15-item MVP checklist** first before adding GitHub/Email/Calendar connectors, GraphRAG polish, and Kubernetes.

### Phase Breakdown

| Phase | Weeks | Key Deliverables | Success Criteria |
|---|---|---|---|
| **1. Application Foundation** | 1–2 | Next.js, FastAPI, PostgreSQL, Auth, Chat UI, Doc Upload, Docker Compose, GitHub CI | User signs in, uploads files, views library |
| **2. Document Ingestion & RAG** | 3–4 | PDF/DOCX/TXT/MD parsing, section chunking, Ollama embeddings, Qdrant, hybrid search, reranking, citations | Cited answers over uploaded documents |
| **3. Memory Engine** | 5–6 | Extraction, episodic/semantic/project memory, approval flow, dedup, updates, Memory Center UI | Approved facts persist across conversations |
| **4. Agent Orchestration** | 7–8 | LangGraph, Orchestrator, Memory, Research, Verification agents, persistent state, conditional routing, Activity UI | Different query types route to tailored agent graphs |
| **5. GraphRAG & Temporal** | 9–10 | Neo4j, entity/relation extraction, KG construction/retrieval, Timeline UI, conflict detection | Multi-hop relational & historical queries succeed |
| **6. MCP Integrations** | 11–12 | Filesystem, Knowledge, GitHub, Productivity MCP servers, MCP Client Manager, permission tiers, HITL approval | Agents safely execute scoped external tools via MCP |
| **7. DevOps & Observability** | 13–14 | Full GitHub Actions CI/CD, tests, prod Docker builds, K8s manifests, Prometheus/Grafana/OTel/Langfuse, backups | Reproducible deployment with full traces & metrics |
| **8. Evaluation & Polish** | 15–16 | RAG/Memory/Agent eval suites, benchmarking, security tests, docs, demo video, README | Measured quality dashboard & reproducible demo |

### 15-Item MVP Acceptance Checklist
1. Working Next.js + FastAPI application
2. Local document upload and indexing
3. PostgreSQL document and conversation storage
4. Qdrant semantic and hybrid retrieval
5. Local Ollama model integration
6. Source-cited conversational RAG
7. LangGraph Orchestrator + Memory Agent + Research Agent
8. Persistent long-term memory with user controls
9. One working custom Filesystem MCP server
10. One working custom Knowledge MCP server
11. Knowledge graph and timeline
12. Agent execution observability
13. Automated tests and GitHub Actions CI
14. Docker Compose deployment
15. Security and data deletion workflow

---

## 6. Portfolio Positioning, Competencies & Final Demo Script

### Engineering Competencies Demonstrated

| Competency | Demonstrated By |
|---|---|
| Python Backend | FastAPI, async programming, API design |
| Generative AI | Local LLMs (Ollama), prompt engineering, structured outputs |
| Agentic AI | Multi-agent LangGraph orchestration, planning, memory |
| RAG | Hybrid search, reranking, GraphRAG, Temporal RAG |
| MCP | Custom narrow-scope MCP servers & client manager |
| Database Engineering | PostgreSQL (+ outbox), Qdrant, Neo4j, Redis |
| Full-Stack | Next.js, React, TypeScript, React Flow |
| Distributed Systems | Background workers, outbox events, retries |
| DevOps | Docker, Kubernetes, GitHub Actions CI/CD |
| Observability | Prometheus, Grafana, OpenTelemetry, Langfuse |
| Testing | `pytest`, Playwright, Testcontainers, custom AI evals |
| Security | RBAC, prompt-injection barriers, HITL approvals, audit logging |

### 5–10 Minute End-to-End Demo Script
1. Upload project docs, meeting notes, and Markdown files.
2. Ask: *"Build a knowledge profile of my projects."* -> Show entity, technology, and decision extraction.
3. Ask: *"What did I change in my project architecture over the last three months?"* -> Show temporal retrieval + graph traversal.
4. Ask: *"What do you remember about my projects?"* -> Show Memory Center & source provenance.
5. Connect GitHub via MCP and ask: *"Find the pending issues in my repository and suggest what I should work on next."*
6. Ask to prepare a task from those findings -> Show the HITL approval gate.
7. Open the observability & evaluation dashboard -> Show LangGraph execution traces, retrieval scores, MCP calls, latency, and measured eval metrics.

*(Resume guardrail: Only publish measured latency, document counts, or recall/accuracy figures obtained from actual `eval_runs`.)*
