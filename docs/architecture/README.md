# AI Personal Data OS — Architecture Specification

> **Source Document**: Normalized and engineering-hardened from [AI Personal Data OS.pages](../../AI%20Personal%20Data%20OS.pages).
> **Scope**: Self-hostable, local-first multi-agent Personal Knowledge & Action Operating System.

---

## Table of Contents

| Document | Focus |
|---|---|
| [README.md](./README.md) | Vision, canonical 7-layer architecture, monorepo layout, stack, and spec normalization log |
| [01-agents-and-orchestration.md](./01-agents-and-orchestration.md) | Multi-agent roles, reconstructed LangGraph workflow, state/HITL mechanics, and Ollama routing |
| [02-memory-rag-and-ingestion.md](./02-memory-rag-and-ingestion.md) | 4-type memory system, 4-way hybrid/temporal RAG, 8-step ingestion, and incremental indexing |
| [03-data-model-and-apis.md](./03-data-model-and-apis.md) | PostgreSQL canonical schema, Neo4j KG schema, transactional outbox, backend modules, and REST/SSE APIs |
| [04-mcp-and-security.md](./04-mcp-and-security.md) | Custom MCP servers, client-host-server diagram, prompt-injection defense, and 3-tier permissions |
| [05-frontend-devops-evals-and-roadmap.md](./05-frontend-devops-evals-and-roadmap.md) | UI surfaces, Docker/Kubernetes, CI/CD, observability, eval suites, advanced features, roadmap, and MVP |

---

## 1. Product Vision & Differentiation

**Personal AI OS** turns scattered digital artifacts—documents, PDFs, notes, code repositories, tasks, emails, calendar events, and prior conversations—into a searchable, connected, time-aware knowledge system with evidence-backed reasoning and permission-gated execution.

### Why It Goes Beyond Conventional RAG

A standard RAG chatbot retrieves top-$k$ text chunks per turn without memory, graph structure, or temporal awareness. Personal AI OS integrates six coupled capabilities into one coherent system:

1. **Universal Data Ingestion**: Processes documents, local folders, GitHub repositories, notes, conversation archives, and (later) email/calendar connectors.
2. **Intelligent Hybrid Retrieval**: Fuses dense semantic search, exact keyword/lexical search, metadata filtering, graph traversal, temporal validity filtering, and reranking.
3. **Knowledge Graph**: Connects people, projects, decisions, concepts, technologies, documents, events, tasks, and memories.
4. **Long-Term Structured Memory**: Extracts, classifies, updates, consolidates, supersedes, and deletes memories with full source provenance.
5. **Selective Multi-Agent Reasoning**: Orchestrator routes requests only to the specialist agents needed, backed by a Verification step.
6. **Permission-Gated Autonomous Actions**: Converts insights into tasks, drafts, file organization, or GitHub issues via MCP tools subject to strict human approval policies.

### Illustrative End-to-End Scenario (`ATG` Project)

When a user asks: *"Give me a complete overview of ATG. Explain its architecture, important decisions, current limitations and pending improvements."*
1. Frontend posts the prompt to FastAPI and opens an SSE stream.
2. **Orchestrator Agent** classifies the query as cross-source project research and builds an execution plan.
3. **Memory Agent** loads known facts/decisions for `ATG`.
4. **Research Agent** runs semantic, keyword, and metadata search across `ATG_Architecture.pdf`, `ATG_Requirements.docx`, `meeting_notes_november.md`, and repo docs.
5. **Knowledge Graph Agent** traverses relationships between `ATG`, architecture documents, decisions, and tasks.
6. **Timeline Agent** distinguishes original specs from later November revisions.
7. **Synthesis / Answer Generation** compiles an evidence-backed report (`Architecture`, `Important decisions`, `Historical changes`, `Pending work`).
8. **Verification Agent** checks factual claims against retrieved sources and flags any inconsistencies.
9. Frontend renders the streamed answer with clickable page/section citations and relationship visuals.

---

## 2. Canonical 7-Layer System Architecture

> **Normalization Note**: The source draft listed one 7-layer stack in Section 4 and shifted layer numbers in Sections 8–11. This specification standardizes on the canonical Section 4 layering below while grouping Memory, RAG, Ingestion, and MCP cleanly inside their respective layers.

```mermaid
flowchart TD
    L1["Layer 1: Frontend — Next.js · React · TypeScript · Tailwind · shadcn/ui · React Flow"]
    L2["Layer 2: Backend API — Python · FastAPI · Pydantic · SSE · Auth & RBAC"]
    L3["Layer 3: Agent Orchestration & Local LLMs — LangGraph · Ollama · ModelRouter · Multi-Agent Workflow"]
    L4["Layer 4: Integration & Actions — MCP Client Manager · 5 Custom MCP Servers"]
    L5["Layer 5: Knowledge, Memory & Retrieval — PostgreSQL (Truth) · Qdrant (Vectors) · Neo4j (Graph) · Redis (State/Queue)"]
    L6["Layer 6: Ingestion & Background Workers — Celery · Outbox Sync · Parsers · Heading-Aware Chunking · Hash Indexing"]
    L7["Layer 7: Infrastructure, Security & Quality — Docker · GitHub Actions · Kubernetes/Helm · Prometheus · Grafana · OTel · Langfuse · Evals"]

    L1 -->|"REST + SSE"| L2
    L2 --> L3
    L2 --> L5
    L3 --> L4
    L3 --> L5
    L6 --> L5
    L4 -->|"Authorized External Systems"| EXT["Local FS · GitHub · Tasks · Email/Calendar"]
    L7 -.->|"Governs, Observes & Tests"| L1
    L7 -.-> L2
    L7 -.-> L3
    L7 -.-> L4
    L7 -.-> L5
    L7 -.-> L6
```

---

## 3. Monorepo Structure

```text
personal-ai-os/
├── apps/
│   ├── web/                        # Next.js App Router frontend
│   │   ├── app/
│   │   ├── components/
│   │   ├── hooks/
│   │   └── lib/
│   └── api/                        # FastAPI backend & LangGraph core
│       ├── app/
│       │   ├── api/                # Thin HTTP/SSE route handlers
│       │   ├── core/               # Config, logging, settings
│       │   ├── models/             # SQLAlchemy/ORM & Pydantic schemas
│       │   ├── services/           # Business logic
│       │   ├── repositories/       # DB access & outbox writers
│       │   ├── agents/             # Specialist agent logic
│       │   ├── workflows/          # LangGraph state & graphs
│       │   ├── memory/             # Extraction, consolidation, deletion
│       │   ├── retrieval/          # Hybrid search, RRF, reranking
│       │   ├── ingestion/          # Parsers, chunkers, hashers
│       │   ├── graph/              # Neo4j extraction & traversal
│       │   ├── mcp/                # MCP client manager & policy gate
│       │   └── security/           # RBAC, prompt-injection guards, audit
│       └── tests/
├── workers/                        # Async Celery workers
│   ├── ingestion/
│   ├── memory/
│   └── indexing/                   # Outbox consumers for Qdrant/Neo4j
├── mcp-servers/                    # Isolated narrow-scope MCP servers
│   ├── filesystem/
│   ├── knowledge/
│   ├── github/
│   ├── productivity/
│   └── communication/
├── infrastructure/
│   ├── docker/
│   ├── kubernetes/
│   ├── helm/
│   ├── terraform/
│   └── monitoring/
├── evals/                          # Repeatable RAG, memory, and agent evals
│   ├── retrieval/
│   ├── memory/
│   ├── agents/
│   └── datasets/
├── docs/
│   ├── architecture/
│   ├── api/
│   └── security/
├── docker-compose.yml
├── Makefile
└── README.md
```

---

## 4. Final Technology Stack

| Layer | Technology | MVP (Phase 1–4) | Full Platform |
|---|---|---|---|
| Frontend | Next.js, React, TypeScript | Yes | Yes |
| UI & Visualization | Tailwind CSS, `shadcn/ui`, React Flow, Recharts | Tailwind + `shadcn/ui` | Full (+ React Flow, Recharts) |
| Frontend State | TanStack Query, Zustand, SSE | Yes | Yes |
| Backend API | Python, FastAPI, Pydantic | Yes | Yes |
| AI Orchestration | LangGraph | Yes (Phase 4) | Yes |
| LLM Runtime | Ollama (local) | Single compact model | Multi-task `ModelRouter` |
| Embeddings | `nomic-embed-text` (via Ollama) | Yes | Yes (+ optional local reranker) |
| Primary System of Record | PostgreSQL (+ `tsvector`/`pg_trgm`) | Yes | Yes |
| Vector Database | Qdrant | Yes | Yes |
| Knowledge Graph | Neo4j (`neo4j-graphrag-python`) | Deferred to Phase 5 | Yes |
| Cache & Task Queue | Redis, Celery | Optional / Phase 3+ | Yes |
| Integrations | Custom MCP Servers | Filesystem + Knowledge | + GitHub, Productivity, Communication |
| File Parsing | `PyMuPDF`, `python-docx`, `BeautifulSoup`, `python-pptx`, `pandas`, `markdown-it-py` | PDF, DOCX, TXT, MD | All + later local OCR |
| Testing & Static Analysis | `pytest`, `pytest-asyncio`, `FastAPI TestClient`, `Playwright`, `Testcontainers`, `Ruff`, `mypy` | Core unit + API + CI | Full E2E + integration |
| Containers & Orchestration | Docker Compose -> Kubernetes (`k3d`), Helm | Docker Compose | Compose + K8s/Helm |
| CI/CD | GitHub Actions | Yes | Yes |
| Observability & Evals | Prometheus, Grafana, Loki, OpenTelemetry, Langfuse, Custom Eval Framework | Basic tracing/logs | Full observability + Quality Dashboard |

---

## 5. Specification Normalization & Engineering Hardening Log

The following defects and omissions identified in the original `AI Personal Data OS.pages` draft have been resolved across this specification:

1. **Mermaid Diagrams Reconstructed**: Replaced the three pasted `#chatgpt-mermaid-*` CSS/text dumps (Sections 11.D, 14, 16.C) with valid Mermaid flowcharts preserving every original node and edge.
2. **Layer Numbering Unified**: Resolved the conflict between Section 4 (`Layer 4 = Integration`, `Layer 5 = Knowledge & Memory`, `Layer 6 = Ingestion`, `Layer 7 = Infrastructure`) and Sections 8–11.
3. **Agent Topology Clarified**: Resolved the *"7 specialists + 1 orchestrator"* vs. 7-numbered-agents vs. *Reasoning Agent* inconsistency by explicitly documenting the Orchestrator, 6 specialists, and how Answer Synthesis / Reasoning fits into the graph.
4. **Ingestion Step 7 Restored**: Fixed the step jump from `6. Parallel enrichment` to `8. Mark indexing complete` by explicitly naming Step 7 (`Persist across PostgreSQL + transactional outbox -> Qdrant, Neo4j, and Memory Store`).
5. **Decision Intelligence Table Fixed**: Corrected the copy-paste typo in Section 18 Feature 5 that marked `Use PostgreSQL` as `Superseded`; clarified it with the document's actual PostgreSQL -> MongoDB example vs. canonical PostgreSQL stack.
6. **Canonical Schema & API Gaps Closed**: Added `outbox_events`, `projects`, `eval_runs`/`eval_results`, bitemporal/soft-delete columns on `memories`, version/page lineage on `chunks`, and missing CRUD/delete/reject/file-preview/eval/audit endpoints in [03-data-model-and-apis.md](./03-data-model-and-apis.md).
7. **MacBook Ollama Latency Safeguard**: Added explicit single-generation-model resident guidance in [01-agents-and-orchestration.md](./01-agents-and-orchestration.md) to prevent multi-GB Ollama weight thrashing during a single LangGraph turn.
8. **Stray Web Clipping Noise Removed**: Stripped pasted reference link-card titles, `GitHub+1`/`Next.js+1` citation badges, and UI placeholder strings (`0/15`, `Reset checklist`).
