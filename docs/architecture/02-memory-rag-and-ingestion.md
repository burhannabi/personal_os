# 02 — Memory Engine, Hybrid/Temporal RAG & Data Ingestion Pipeline

> Covers Layers 5 and 6: application-level memory architecture, 4-way hybrid/temporal retrieval, and incremental ingestion.

---

## 1. Structured Long-Term Memory Architecture

Unlike conventional RAG (which only stores raw document chunks), Personal AI OS maintains an explicit, provenance-backed memory store separate from document chunks.

### A. Four Application Memory Categories

| Category | Focus | Example |
|---|---|---|
| **Episodic Memory** | Events & timestamps | *"On December 1, the application architecture was changed to use FastAPI."* |
| **Semantic Memory** | Facts, concepts, entities & preferences | *"Personal AI OS uses LangGraph for agent orchestration."* |
| **Procedural Memory** | Learned workflows & instructions | *"When importing a document, extract metadata before splitting it into chunks."* |
| **Project Memory** | Consolidated per-project context | *"Personal AI OS uses PostgreSQL for structured data and Qdrant for vector retrieval."* |

*(Note: These four categories are application-level domain semantics rather than constraints imposed by LangGraph.)*

### B. Memory Extraction & Approval Pipeline

When a user states *"I have decided to use Qdrant for storing document embeddings in this project"*, the pipeline executes:

1. **User message** -> 2. **Memory extraction** (`MemoryCandidate` schema) -> 3. **Fact classification** -> 4. **Duplicate & conflict detection** -> 5. **Confidence & provenance evaluation** -> 6. **Memory approval / policy check** -> 7. **Save to PostgreSQL + emit outbox event to update Qdrant & Neo4j relationships**.

Illustrative memory record:

```json
{
  "memory_type": "semantic",
  "subject": "Personal AI OS",
  "predicate": "uses_vector_database",
  "object": "Qdrant",
  "confidence": 0.97,
  "status": "active",
  "source_type": "conversation",
  "created_at": "2026-12-06",
  "valid_from": "2026-12-06",
  "valid_until": null
}
```

### C. Memory Consolidation

Repeated discussions across dozens of turns are periodically distilled into concise canonical summaries rather than retrieving 50 raw conversations on every query:
* **Before**: *"Uses FastAPI"*, *"Considering FastAPI"*, *"Discussed FastAPI backend"*, *"FastAPI selected for backend"*, *"Discussed asynchronous API implementation"*.
* **After**: *"Project backend uses FastAPI with asynchronous request handling."*
* **Provenance Rule**: Original conversation turns and passages are retained in `memory_evidence` as auditable evidence, never discarded. Every memory must answer *"Why do you remember this?"* with exact source references.

### D. Lifecycle Management & Cascading Deletion

Supported operations: **Create, Read, Update, Merge, Supersede, Archive, Delete, Export**.

* **Genuine Deletion Propagation**: Forgetting a memory or deleting a source must remove/invalidate records across **PostgreSQL**, **Qdrant** vector points, **Neo4j** nodes/edges, workflow caches, and derived indexes (via idempotent outbox delete events). Deleting only the SQL row while leaving embeddings in Qdrant is unacceptable.

---

## 2. Hybrid & Temporal RAG Retrieval Architecture

### Four Complementary Retrieval Channels

1. **Semantic Search (Qdrant Dense Vectors)**:
   * Embeds chunks and queries locally via Ollama (`nomic-embed-text`) and indexes vectors in Qdrant.
   * Handles conceptual phrasing mismatches (e.g., *"retain information between conversations"* -> *"long-term store"*).
2. **Lexical / Keyword Search + Metadata Filtering**:
   * Handles exact tokens/identifiers (`"ATG-1042"`) that dense embeddings blur.
   * Mandatory metadata filters: `project`, `document_type`, `date_range`, `source`, `folder`, and `permission` scope.
   * **Implementation Choice**: Early phases can run lexical search via **PostgreSQL `tsvector` + `pg_trgm`** (zero extra sparse-embedding pipeline) or **Qdrant sparse/BM25 hybrid search**, fused via Reciprocal Rank Fusion (RRF).
3. **Knowledge Graph Search (Neo4j)**:
   * Multi-hop structural traversal (via `neo4j-graphrag-python`), e.g.:
     `(Project A)-[:USES]->(LangGraph)`, `(Project A)-[:DOCUMENTED_IN]->(Architecture Decision)-[:SPECIFIES]->(PostgreSQL)`.
   * Answers relational queries (*"What decisions did I make about the database used by projects involving LangGraph?"*) that would otherwise require cross-document joins.
4. **Temporal Retrieval (Bitemporal Filtering)**:
   * Separates system ingestion time (`created_at`) from real-world applicability (`valid_from`, `valid_until`).
   * Resolves historical vs. current state (*"What database was I planning to use originally, and what do I use now?"*).

### End-to-End Retrieval & Citation Pipeline

```mermaid
flowchart TD
    Q["User Question + Filters"] --> S["Semantic: Qdrant Dense Search"]
    Q --> L["Lexical: BM25 / PostgreSQL FTS"]
    Q --> G["Graph: Neo4j Multi-Hop Traversal"]
    Q --> T["Temporal: valid_from / valid_until Filtering"]

    S --> RRF["Rank Fusion (RRF) + Deduplication"]
    L --> RRF
    G --> RRF
    T --> RRF

    RRF --> RR["Cross-Encoder Reranking (Local)"]
    RR --> CTX["Context Assembly + Source Citations"]
    CTX --> LLM["Grounded Answer Generation"]
    LLM --> VER["Verification Agent Check"]
```

* **Source-Level Citations**: Citations must link to original source passages (document ID, section heading, page start/end, or message/file path)—never opaque vector IDs—so clicking a citation opens the source at the exact location.

---

## 3. Universal Data Ingestion Pipeline

### A. Supported Data Sources & Phased Rollout

| Source | Formats / Scope | Rollout Phase |
|---|---|---|
| **Documents** | PDF, DOCX, TXT, Markdown, CSV, JSON (+ HTML, PPTX parsers) | Phase 1–2 |
| **Local Filesystem** | User-authorized folders, project files, notes | Phase 2 / 6 |
| **GitHub** | Authorized repositories, READMEs, issues, PRs, discussions | Phase 6 |
| **Notes Applications** | Exported notes or connected note platforms | Phase 2+ |
| **Conversation Archives** | Imported conversations / user-provided chat exports | Phase 3+ |
| **Email & Calendar** | Selected messages, calendar events, meeting notes | Later Phase (strict privacy/consent scope) |

### B. Internal Processing Pipeline (8-Step Flow)

> **Normalization Note**: Step 7 (`Persist canonical records & emit outbox sync`) was missing its header in the original draft between Step 6 and Step 8 and is restored below.

1. **Upload / Fetch**: FastAPI or connector worker receives file/remote item.
2. **Validate & Classify**: Check file type, max size, source, access policy, and compute SHA-256 `content_hash`.
3. **Extract Content**: Parse raw text, tables, document metadata, and page numbers.
4. **Clean & Normalize**: Strip noise while preserving structural hierarchy.
5. **Intelligent Section-Aware Chunking**: Split along headings and semantic boundaries instead of blind fixed-token slicing.
6. **Parallel Enrichment**: Generate embeddings, extract graph entities/relationships, and detect candidate memories.
7. **Transactional Persistence & Outbox Sync**: Store canonical document, version, and chunk rows in **PostgreSQL** and emit `outbox_events` in the same SQL transaction so workers update **Qdrant** vectors, **Neo4j** entities/relationships, and **Memory Store** records.
8. **Mark Indexing Complete**: Transition document status to `indexed` (or `failed` with structured retry metadata).

### C. Document Parsing Libraries

| Library | Role | Notes |
|---|---|---|
| `PyMuPDF` | PDF text, layout & page extraction | Fast; note AGPL-3.0 license (`pypdf`/`pdfplumber` as permissive alternatives if distributing) |
| `python-docx` | Word (`.docx`) documents | Headings, paragraphs, tables |
| `BeautifulSoup` | HTML extraction | Clean DOM text extraction |
| `python-pptx` | PowerPoint (`.pptx`) extraction | Slide text and speaker notes |
| `pandas` | CSV and tabular data | Structured table serialization |
| `markdown-it-py` | Markdown AST parsing | Preserves heading tree for section chunking |

*For scanned PDFs, add local OCR (e.g., Tesseract / local vision model) as a post-MVP capability.*

### D. Section-Aware Chunk Metadata

```json
{
  "document_id": "doc_123",
  "document_version_id": "ver_004",
  "chunk_id": "chunk_45",
  "section": "Database Design",
  "page_start": 12,
  "page_end": 14,
  "content": "The application uses PostgreSQL...",
  "source_type": "pdf",
  "project": "personal-ai-os"
}
```

### E. Incremental Indexing & Connector Reconciliation

* **Local Files**: Compute SHA-256 `content_hash` on modification detection; skip unchanged files; when changed, create a new `document_version`, supersede/delete obsolete chunks, refresh Qdrant embeddings, reconcile Neo4j entity links, and re-evaluate affected memories.
* **Docker Bind-Mount Note**: On macOS Docker Compose, containerized workers watching host folders (`watchfiles`) can miss VirtioFS filesystem events under heavy edits; pair bind-mounts with periodic hash sweeps or run the local FS watcher natively.
* **Remote Connectors**: Persist stable `external_id` and remote version/ETag markers in `sources` so upstream updates and deletions propagate cleanly without duplicate ingestion.
