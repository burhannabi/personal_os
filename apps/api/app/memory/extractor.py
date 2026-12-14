"""Rule-based and optional Ollama structured memory candidate extractor."""

import json
import re
from dataclasses import dataclass
from typing import Any

import httpx

from app.ai.ollama_client import OllamaClient, OllamaError
from app.schemas.memory import MemoryType

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+|\n+")

_REPLACE_TECH_RE = re.compile(
    r"\b(?:decided\s+to\s+replace|replaced?|switch(?:ed|ing)?(?:\s+from)?|migrat(?:ed|ing)\s+from)\s+"
    r"(?P<old>[A-Za-z0-9_+.-]{2,40})\s+(?:with|to|for)\s+(?P<new>[A-Za-z0-9_+.-]{2,40})\b",
    re.IGNORECASE,
)
_DECIDE_USE_RE = re.compile(
    r"\b(?:i|we)(?:'ve|\s+have)?\s+(?:decided\s+to\s+use|chosen|selected|adopted|using|use)\s+"
    r"(?P<obj>[A-Za-z0-9_+.-]{2,40})(?:\s+(?:as|for)\s+(?P<role>[^.,;\n]{3,60}))?",
    re.IGNORECASE,
)
_PREFER_RE = re.compile(
    r"\b(?:i\s+prefer|my\s+preferred\s+(?P<kind>[a-z0-9 _-]{2,30})\s+is|"
    r"remember\s+(?:that\s+)?(?:i|we)\s+(?:prefer|use))\s+(?P<obj>[A-Za-z0-9_ +.-]{2,80})",
    re.IGNORECASE,
)
_SUBJECT_USES_RE = re.compile(
    r"\b(?P<subj>[A-Z][A-Za-z0-9 _-]{2,40})\s+(?:uses|runs\s+on|stores\s+in|relies\s+on)\s+"
    r"(?P<obj>[A-Za-z0-9_+.-]{2,40})(?:\s+for\s+(?P<role>[^.,;\n]{3,60}))?",
)
_PROCEDURAL_RE = re.compile(
    r"^(?:when\s+[^.,;\n]{4,80},\s*(?:always\s+)?|always\s+|rule:\s*)(?P<inst>.{8,240})$",
    re.IGNORECASE,
)
_EPISODIC_RE = re.compile(
    r"^(?:on\s+(?P<when>(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+\d{1,2}(?:,\s*\d{4})?|\d{4}-\d{2}-\d{2}),\s*)(?P<what>.{6,240})$",
    re.IGNORECASE,
)

_DB_TOKENS = frozenset(
    {"postgresql", "postgres", "mongodb", "sqlite", "mysql", "mariadb", "dynamodb", "cockroachdb"}
)
_VECTOR_TOKENS = frozenset({"qdrant", "pinecone", "milvus", "weaviate", "chroma", "pgvector"})
_GRAPH_TOKENS = frozenset({"neo4j", "memgraph", "neptune"})
_FRAMEWORK_TOKENS = frozenset(
    {"fastapi", "django", "flask", "nextjs", "next.js", "react", "langgraph", "celery"}
)


@dataclass(frozen=True, slots=True)
class ExtractedCandidate:
    """Normalized candidate memory prepared for duplicate/conflict resolution."""

    memory_type: MemoryType
    subject: str
    predicate: str
    object: str
    content: str
    confidence: float
    replaces_object: str | None = None


def infer_role_predicate(obj: str, role_hint: str | None = None) -> str:
    """Map technology or domain entities to canonical predicates so conflicts align cleanly."""
    low_obj = obj.strip().lower()
    low_role = (role_hint or "").strip().lower()
    if low_obj in _VECTOR_TOKENS or "vector" in low_role or "embedding" in low_role:
        return "uses_vector_database"
    if low_obj in _GRAPH_TOKENS or "graph" in low_role:
        return "uses_graph_database"
    if low_obj in _DB_TOKENS or "database" in low_role or "storage" in low_role:
        return "uses_database"
    if low_obj in _FRAMEWORK_TOKENS or "framework" in low_role or "orchestration" in low_role:
        return "uses_framework"
    if low_role:
        slug = re.sub(r"[^a-z0-9]+", "_", low_role).strip("_")
        if slug:
            return f"uses_for_{slug[:48]}"
    return "uses_technology"


def normalize_predicate(predicate: str) -> str:
    """Normalize arbitrary predicate text into canonical snake_case."""
    return re.sub(r"[^a-z0-9]+", "_", predicate.strip().lower()).strip("_") or "related_to"


def _extract_deterministic(
    text: str,
    *,
    has_project: bool,
) -> list[ExtractedCandidate]:
    default_scope_type: MemoryType = "project" if has_project else "semantic"
    default_subject = "Project" if has_project else "Workspace"
    found: list[ExtractedCandidate] = []
    seen_keys: set[tuple[str, str, str]] = set()

    def add_candidate(cand: ExtractedCandidate) -> None:
        key = (
            cand.subject.strip().lower(),
            normalize_predicate(cand.predicate),
            cand.object.strip().lower(),
        )
        if key not in seen_keys:
            seen_keys.add(key)
            found.append(cand)

    for raw_sentence in _SENTENCE_SPLIT_RE.split(text):
        sentence = " ".join(raw_sentence.split()).strip()
        if len(sentence) < 8:
            continue

        # Ignore questions ("What database do I use?") so interrogatives don't save fake facts
        if sentence.endswith("?"):
            continue

        m_rep = _REPLACE_TECH_RE.search(sentence)
        if m_rep:
            old_tech = m_rep.group("old").strip()
            new_tech = m_rep.group("new").strip()
            pred = infer_role_predicate(new_tech)
            add_candidate(
                ExtractedCandidate(
                    memory_type=default_scope_type,
                    subject=default_subject,
                    predicate=pred,
                    object=new_tech,
                    content=f"{default_subject} switched from {old_tech} to {new_tech}.",
                    confidence=0.94,
                    replaces_object=old_tech,
                )
            )
            continue

        m_ep = _EPISODIC_RE.match(sentence)
        if m_ep:
            when = m_ep.group("when").strip()
            what = m_ep.group("what").strip().rstrip(".")
            add_candidate(
                ExtractedCandidate(
                    memory_type="episodic",
                    subject=when,
                    predicate="recorded_event",
                    object=what[:200],
                    content=f"On {when}, {what}.",
                    confidence=0.90,
                )
            )
            continue

        m_proc = _PROCEDURAL_RE.match(sentence)
        if m_proc:
            inst = m_proc.group("inst").strip().rstrip(".")
            add_candidate(
                ExtractedCandidate(
                    memory_type="procedural",
                    subject="Workflow",
                    predicate="workflow_rule",
                    object=inst[:200],
                    content=sentence if sentence.endswith(".") else f"{sentence}.",
                    confidence=0.88,
                )
            )
            continue

        m_pref = _PREFER_RE.search(sentence)
        if m_pref:
            kind = (m_pref.group("kind") or "preference").strip()
            obj = m_pref.group("obj").strip(" .")
            pred = f"prefers_{normalize_predicate(kind)}"
            add_candidate(
                ExtractedCandidate(
                    memory_type="semantic",
                    subject="User",
                    predicate=pred,
                    object=obj[:200],
                    content=f"User prefers {obj}.",
                    confidence=0.91,
                )
            )
            continue

        m_dec = _DECIDE_USE_RE.search(sentence)
        if m_dec:
            obj = m_dec.group("obj").strip(" .")
            role = m_dec.group("role")
            pred = infer_role_predicate(obj, role)
            if obj.lower() not in {"it", "this", "that", "them"}:
                add_candidate(
                    ExtractedCandidate(
                        memory_type=default_scope_type,
                        subject=default_subject,
                        predicate=pred,
                        object=obj,
                        content=(
                            f"{default_subject} uses {obj} ({role.strip()})."
                            if role
                            else f"{default_subject} uses {obj}."
                        ),
                        confidence=0.92,
                    )
                )
            continue

        m_subj = _SUBJECT_USES_RE.search(sentence)
        if m_subj:
            subj = m_subj.group("subj").strip()
            obj = m_subj.group("obj").strip(" .")
            role = m_subj.group("role")
            pred = infer_role_predicate(obj, role)
            add_candidate(
                ExtractedCandidate(
                    memory_type="project" if has_project else "semantic",
                    subject=subj,
                    predicate=pred,
                    object=obj,
                    content=f"{subj} uses {obj}" + (f" for {role.strip()}." if role else "."),
                    confidence=0.89,
                )
            )

    return found


async def _extract_with_ollama(
    *,
    text: str,
    ollama_client: OllamaClient,
) -> list[ExtractedCandidate]:
    prompt = (
        "Extract durable factual, project, procedural, or episodic memories from the user text. "
        "Do NOT extract questions or speculative guesses. Return ONLY a JSON array of objects "
        'with keys: "memory_type" (episodic|semantic|procedural|project), "subject", "predicate", '
        '"object", "content", "confidence" (0.0-1.0).\n\n'
        f"Text:\n{text[:3000]}"
    )
    try:
        chunks: list[str] = []
        async for delta in ollama_client.stream_chat(
            [{"role": "user", "content": prompt}],
            temperature=0.0,
        ):
            chunks.append(delta)
        raw = "".join(chunks).strip()
        start = raw.find("[")
        end = raw.rfind("]")
        if start == -1 or end == -1 or end <= start:
            return []
        parsed: Any = json.loads(raw[start : end + 1])
        if not isinstance(parsed, list):
            return []

        candidates: list[ExtractedCandidate] = []
        for item in parsed[:10]:
            if not isinstance(item, dict):
                continue
            mtype = str(item.get("memory_type", "semantic")).lower()
            if mtype not in {"episodic", "semantic", "procedural", "project"}:
                mtype = "semantic"
            subj = str(item.get("subject", "")).strip()
            pred = normalize_predicate(str(item.get("predicate", "")))
            obj = str(item.get("object", "")).strip()
            content = str(item.get("content", "")).strip()
            conf_raw = item.get("confidence", 0.75)
            conf = float(conf_raw) if isinstance(conf_raw, (int, float)) else 0.75
            if not (subj and pred and obj and content) or conf < 0.65:
                continue
            candidates.append(
                ExtractedCandidate(
                    memory_type=mtype,  # type: ignore[arg-type]
                    subject=subj[:255],
                    predicate=pred[:255],
                    object=obj[:512],
                    content=content[:2000],
                    confidence=round(min(max(conf, 0.0), 1.0), 2),
                )
            )
        return candidates
    except (OllamaError, httpx.HTTPError, ValueError):
        return []


async def extract_memory_candidates(
    *,
    text: str,
    has_project: bool = False,
    use_llm: bool = False,
    ollama_client: OllamaClient | None = None,
) -> list[ExtractedCandidate]:
    """Extract normalized memory candidates deterministically and optionally via Ollama."""
    rule_hits = _extract_deterministic(text, has_project=has_project)
    if not use_llm or ollama_client is None:
        return rule_hits

    llm_hits = await _extract_with_ollama(text=text, ollama_client=ollama_client)
    seen = {
        (c.subject.lower(), normalize_predicate(c.predicate), c.object.lower()) for c in rule_hits
    }
    merged = list(rule_hits)
    for cand in llm_hits:
        key = (cand.subject.lower(), normalize_predicate(cand.predicate), cand.object.lower())
        if key not in seen:
            seen.add(key)
            merged.append(cand)
    return merged
