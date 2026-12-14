"""Verification Agent enforcing citation structural validity and answer grounding."""

import json
import re
from collections.abc import Sequence
from typing import Any

import httpx

from app.ai.ollama_client import OllamaClient, OllamaError
from app.schemas.conversation import VerificationReport
from app.services.retrieval_service import RetrievedChunk

_BRACKET_REF_RE = re.compile(r"\[([^\[\]\n]{2,120})\](?!\()")
_ID_TOKEN_RE = re.compile(r"\b[A-Z]{2,}[_-]\d{2,}\b")
_WORD_RE = re.compile(r"[a-z0-9]{3,}")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+|\n+")

_STOPWORDS = frozenset(
    {
        "about",
        "after",
        "before",
        "behind",
        "could",
        "does",
        "explain",
        "from",
        "have",
        "into",
        "please",
        "should",
        "summarize",
        "summary",
        "tell",
        "that",
        "their",
        "there",
        "these",
        "this",
        "what",
        "when",
        "where",
        "which",
        "with",
        "would",
        "your",
    }
)


def build_retry_query(question: str) -> str | None:
    """Build a simplified keyword retry query if natural phrasing can be distilled."""
    cleaned = " ".join(question.split()).strip()
    tokens: list[str] = []
    seen: set[str] = set()
    for match in re.findall(r"[A-Za-z0-9][A-Za-z0-9._-]{1,}", cleaned):
        low = match.lower()
        if low in _STOPWORDS or len(low) < 3 or low in seen:
            continue
        seen.add(low)
        tokens.append(match)
    candidate = " ".join(tokens[:8])
    if not candidate or candidate.lower() == cleaned.lower():
        return None
    return candidate


def _extract_claim_sentences(answer_text: str) -> list[str]:
    sentences: list[str] = []
    for raw in _SENTENCE_SPLIT_RE.split(answer_text):
        cleaned = raw.strip(" -*#\t\r\n")
        if len(cleaned) < 20:
            continue
        # Skip meta status / structural boilerplate headings cleanly
        low = cleaned.lower()
        if low.startswith(
            (
                "start local ollama",
                "upload project documents",
                "received your prompt:",
                "evidence retrieved for",
                "no indexed knowledge",
                "retrieved knowledge excerpts",
                "matching knowledge library",
                "workspace status",
                "remembered long-term context",
                "remembered context",
                "long-term memory context",
            )
        ):
            continue
        sentences.append(cleaned)
    return sentences


async def _run_llm_faithfulness_check(
    *,
    question: str,
    answer_text: str,
    evidence_text: str,
    ollama_client: OllamaClient,
) -> tuple[bool, list[str]] | None:
    prompt = (
        "Check if the assistant answer contains any factual claim unsupported by the retrieved "
        'evidence. Return ONLY JSON: {"supported": true/false, "warnings": ["..."]}.\n\n'
        f"Question: {question}\n\n"
        f"Evidence:\n{evidence_text[:3000]}\n\n"
        f"Answer:\n{answer_text[:2000]}"
    )
    try:
        chunks: list[str] = []
        async for delta in ollama_client.stream_chat(
            [{"role": "user", "content": prompt}],
            temperature=0.0,
        ):
            chunks.append(delta)
        raw = "".join(chunks).strip()
        start = raw.find("{")
        end = raw.rfind("}")
        if start == -1 or end == -1 or end <= start:
            return None
        parsed: Any = json.loads(raw[start : end + 1])
        if not isinstance(parsed, dict):
            return None
        supported = bool(parsed.get("supported", True))
        raw_warnings = parsed.get("warnings", [])
        warnings = [str(w) for w in raw_warnings if isinstance(w, str) and w.strip()]
        return supported, warnings
    except (OllamaError, httpx.HTTPError, ValueError):
        return None


async def verify_answer_grounding(
    *,
    question: str,
    answer_text: str,
    citations: Sequence[dict[str, Any]],
    retrieved_chunks: Sequence[RetrievedChunk],
    retrieved_memories: Sequence[dict[str, Any]] = (),
    prompt_injection_detected: bool = False,
    retrieval_attempts: int = 1,
    llm_verification_enabled: bool = False,
    ollama_client: OllamaClient | None = None,
) -> VerificationReport:
    """Validate structural citations, identifier grounding, and sentence claim support."""
    chunk_by_id = {str(c.chunk_id): c for c in retrieved_chunks}
    valid_titles_lower = {c.document_title.lower(): c.document_title for c in retrieved_chunks}
    for cit in citations:
        title = str(cit.get("title") or "").strip()
        if title:
            valid_titles_lower.setdefault(title.lower(), title)

    invalid_citations: list[str] = []
    cited_documents: list[str] = []
    for cit in citations:
        title = str(cit.get("title") or "Untitled")
        cid = cit.get("chunk_id")
        if cid is not None and retrieved_chunks and str(cid) not in chunk_by_id:
            invalid_citations.append(f"Unretrieved chunk citation: {title} ({cid})")
            continue
        p_start = cit.get("page_start")
        p_end = cit.get("page_end")
        if isinstance(p_start, int) and isinstance(p_end, int) and p_end < p_start:
            invalid_citations.append(f"Invalid page span in citation: {title} ({p_start}-{p_end})")
            continue
        if title not in cited_documents:
            cited_documents.append(title)

    # Verify named bracketed citations inside answer text resolve to retrieved documents
    for raw_ref in _BRACKET_REF_RE.findall(answer_text):
        stripped = raw_ref.strip()
        if stripped.isdigit():
            continue
        candidate_title = stripped.split(",", 1)[0].strip().lower()
        if candidate_title not in valid_titles_lower and not any(
            candidate_title in known for known in valid_titles_lower
        ):
            invalid_citations.append(f"Inline bracket citation not in evidence: [{stripped}]")

    evidence_corpus = "\n".join(
        f"{c.document_title} {c.section or ''} {c.content}" for c in retrieved_chunks
    )
    if retrieved_memories:
        mem_text = "\n".join(str(m.get("content", "")) for m in retrieved_memories)
        evidence_corpus = f"{evidence_corpus}\n{mem_text}".strip()
        for idx, _mem in enumerate(retrieved_memories, start=1):
            label = f"Memory #{idx}"
            if label not in cited_documents:
                cited_documents.append(label)
    if not evidence_corpus and citations:
        evidence_corpus = "\n".join(
            f"{c.get('title', '')} {c.get('excerpt', '')}" for c in citations
        )
    evidence_words = set(_WORD_RE.findall(evidence_corpus.lower()))
    question_words = set(_WORD_RE.findall(question.lower()))
    known_corpus_lower = f"{question}\n{evidence_corpus}".lower()

    unsupported_warnings: list[str] = []
    if retrieved_chunks:
        for id_tok in set(_ID_TOKEN_RE.findall(answer_text)):
            if id_tok.lower() not in known_corpus_lower:
                unsupported_warnings.append(
                    f"Identifier '{id_tok}' in answer was not found in retrieved evidence."
                )

    claims = _extract_claim_sentences(answer_text)
    supported_claims = 0
    if claims and evidence_words:
        for claim in claims:
            claim_words = set(_WORD_RE.findall(claim.lower())) - question_words - _STOPWORDS
            if not claim_words:
                supported_claims += 1
                continue
            overlap = len(claim_words & evidence_words) / len(claim_words)
            if overlap >= 0.25:
                supported_claims += 1
            else:
                unsupported_warnings.append(
                    f'Low evidence lexical overlap for claim: "{claim[:80]}..."'
                )
    elif retrieved_chunks:
        supported_claims = len(claims)

    total_claims = len(claims)
    verification_mode = "deterministic"

    if (
        llm_verification_enabled
        and ollama_client is not None
        and retrieved_chunks
        and answer_text.strip()
    ):
        llm_res = await _run_llm_faithfulness_check(
            question=question,
            answer_text=answer_text,
            evidence_text=evidence_corpus,
            ollama_client=ollama_client,
        )
        if llm_res is not None:
            verification_mode = "deterministic+llm"
            llm_supported, llm_warnings = llm_res
            if not llm_supported:
                unsupported_warnings.extend(llm_warnings or ["LLM faithfulness check flagged gap."])

    if not retrieved_chunks and not citations and not retrieved_memories:
        confidence = 0.4
        verified = False
    else:
        claim_ratio = (supported_claims / total_claims) if total_claims > 0 else 1.0
        penalty = 0.25 * len(invalid_citations) + 0.1 * len(unsupported_warnings)
        confidence = round(max(0.0, min(claim_ratio - penalty, 1.0)), 2)
        has_evidence = bool(retrieved_chunks or retrieved_memories)
        verified = len(invalid_citations) == 0 and (
            confidence >= 0.5 or (has_evidence and len(unsupported_warnings) == 0)
        )

    return VerificationReport(
        verified=verified,
        confidence=confidence,
        supported_claims=supported_claims,
        total_claims=total_claims,
        cited_documents=cited_documents,
        invalid_citations=invalid_citations,
        unsupported_warnings=unsupported_warnings[:5],
        prompt_injection_detected=prompt_injection_detected,
        verification_mode=verification_mode,
        retrieval_attempts=retrieval_attempts,
    )
