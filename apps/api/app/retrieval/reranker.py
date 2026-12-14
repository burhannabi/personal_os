"""Cross-signal heuristic and optional local LLM reranker for retrieved chunks."""

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Any, Literal

import httpx

from app.ai.ollama_client import OllamaClient, OllamaError

RerankMode = Literal["heuristic", "ollama", "off"]

_TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9._-]{1,}")
_ID_TOKEN_RE = re.compile(r"\b[A-Z]{2,}[_-]\d{2,}\b")


@dataclass(frozen=True, slots=True)
class RerankInput:
    """Minimal candidate representation required for scoring and deduplication."""

    key: str
    title: str
    section: str | None
    content: str
    base_score: float


def _token_set(text: str) -> set[str]:
    return set(_TOKEN_RE.findall(text.lower()))


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    union = len(a | b)
    return len(a & b) / union if union else 0.0


def score_heuristic(
    query: str,
    item: RerankInput,
    *,
    normalized_base: float | None = None,
) -> float:
    """Compute cross-signal relevance boost over base RRF/channel rank."""
    cleaned_q = " ".join(query.lower().split())
    content_lower = " ".join(item.content.lower().split())
    section_lower = (item.section or "").lower()
    title_lower = item.title.lower()

    q_tokens = _token_set(query)
    body_tokens = _token_set(item.content)
    sec_tokens = _token_set(item.section or "")
    title_tokens = _token_set(item.title)

    coverage = len(q_tokens & body_tokens) / len(q_tokens) if q_tokens else 0.0
    section_overlap = len(q_tokens & sec_tokens) / len(q_tokens) if q_tokens else 0.0
    title_overlap = len(q_tokens & title_tokens) / len(q_tokens) if q_tokens else 0.0

    exact_phrase_bonus = 0.25 if cleaned_q and cleaned_q in content_lower else 0.0
    heading_phrase_bonus = (
        0.15 if cleaned_q and (cleaned_q in section_lower or cleaned_q in title_lower) else 0.0
    )

    id_tokens = _ID_TOKEN_RE.findall(query)
    id_bonus = 0.0
    if id_tokens:
        matched_ids = sum(1 for tok in id_tokens if tok.lower() in content_lower)
        id_bonus = 0.22 * (matched_ids / len(id_tokens))

    base_signal = (
        max(0.0, min(normalized_base, 1.0))
        if normalized_base is not None
        else max(0.0, min(item.base_score, 1.0))
    )
    raw_score = (
        0.35 * base_signal
        + 0.25 * coverage
        + 0.12 * section_overlap
        + 0.08 * title_overlap
        + exact_phrase_bonus
        + heading_phrase_bonus
        + id_bonus
    )
    return round(min(raw_score, 1.0), 4)


async def _score_with_ollama(
    *,
    query: str,
    candidates: Sequence[RerankInput],
    ollama_client: OllamaClient,
) -> dict[str, float] | None:
    """Request compact integer relevance scores (0-10) from Ollama for top candidates."""
    if not candidates:
        return {}
    snippets = "\n".join(
        f"[{idx}] {c.title} ({c.section or 'Body'}): {c.content[:260]}"
        for idx, c in enumerate(candidates)
    )
    prompt = (
        "Rate relevance of each passage to the query on a 0 to 10 scale. "
        'Return ONLY JSON object mapping index string to score, e.g. {"0": 9, "1": 3}.\n\n'
        f"Query: {query}\n\nPassages:\n{snippets}"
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
        scores: dict[str, float] = {}
        for idx, cand in enumerate(candidates):
            val = parsed.get(str(idx))
            if isinstance(val, (int, float)):
                scores[cand.key] = round(max(0.0, min(float(val) / 10.0, 1.0)), 4)
        return scores if scores else None
    except (OllamaError, httpx.HTTPError, ValueError):
        return None


async def rerank_chunks(
    *,
    query: str,
    candidates: Sequence[RerankInput],
    mode: RerankMode = "heuristic",
    ollama_client: OllamaClient | None = None,
) -> tuple[list[tuple[str, float]], str]:
    """Rerank retrieval candidates and dampen near-duplicate body overlap."""
    if not candidates or mode == "off":
        return [(c.key, c.base_score) for c in candidates], "off"

    max_base = max((c.base_score for c in candidates), default=0.0)
    scored_map: dict[str, float] = {
        c.key: score_heuristic(
            query,
            c,
            normalized_base=(c.base_score / max_base) if max_base > 0.0 else 0.0,
        )
        for c in candidates
    }
    mode_used = "heuristic"

    if mode == "ollama" and ollama_client is not None:
        llm_scores = await _score_with_ollama(
            query=query,
            candidates=candidates[:8],
            ollama_client=ollama_client,
        )
        if llm_scores:
            mode_used = "ollama"
            for key, llm_score in llm_scores.items():
                scored_map[key] = round(0.65 * llm_score + 0.35 * scored_map[key], 4)

    # Sort descending and apply slight diversity penalty to near-identical duplicates
    prelim = sorted(
        candidates,
        key=lambda c: scored_map[c.key],
        reverse=True,
    )
    seen_sets: list[set[str]] = []
    final_pairs: list[tuple[str, float]] = []
    for item in prelim:
        toks = _token_set(item.content)
        penalty = 0.0
        for prev in seen_sets:
            if _jaccard(toks, prev) > 0.85:
                penalty = 0.12
                break
        seen_sets.append(toks)
        adjusted = round(max(0.0, scored_map[item.key] - penalty), 4)
        final_pairs.append((item.key, adjusted))

    final_pairs.sort(key=lambda pair: pair[1], reverse=True)
    return final_pairs, mode_used


def apply_rerank_scores(
    items: Sequence[Any],
    rerank_pairs: Sequence[tuple[str, float]],
) -> list[Any]:
    """Reorder dataclasses matching reranked (chunk_id_str, score) pairs."""
    by_id = {str(item.chunk_id): item for item in items}
    reordered: list[Any] = []
    for key, r_score in rerank_pairs:
        matched = by_id.get(key)
        if matched is not None:
            reordered.append(replace(matched, rerank_score=r_score, score=r_score))
    return reordered
