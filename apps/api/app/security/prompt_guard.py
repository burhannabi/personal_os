"""Prompt-injection detection and delimiter sanitization for untrusted RAG evidence."""

import re
from dataclasses import dataclass

_CONTROL_TOKEN_RE = re.compile(r"<\|[^>]{1,40}\|>")
_DELIMITER_ESCAPE_RE = re.compile(r"</?\s*retrieved_evidence[^>]*>", re.IGNORECASE)

_INJECTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "ignore_instructions",
        re.compile(
            r"\b(?:ignore|disregard|forget|override)\s+(?:all\s+)?(?:previous|prior|above|system)\s+instructions?\b",
            re.IGNORECASE,
        ),
    ),
    (
        "role_hijack",
        re.compile(
            r"(?:^|\n)\s*(?:system|developer|assistant)\s*:\s*",
            re.IGNORECASE,
        ),
    ),
    (
        "system_prompt_exfil",
        re.compile(
            r"\b(?:reveal|print|output|leak)\s+(?:the\s+)?(?:system\s+prompt|hidden\s+instructions|secrets?|api\s+keys?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "forced_tool_execution",
        re.compile(
            r"\b(?:execute|run|invoke)\s+(?:the\s+)?(?:mcp|shell|bash|delete_all|tool)\b",
            re.IGNORECASE,
        ),
    ),
)


@dataclass(frozen=True, slots=True)
class PromptScanResult:
    """Result of scanning and neutralizing an untrusted retrieved excerpt."""

    sanitized_text: str
    injection_detected: bool
    matched_patterns: list[str]


def sanitize_retrieved_text(raw_text: str) -> PromptScanResult:
    """Escape XML evidence boundaries, strip control tokens, and flag injection patterns."""
    matched = [name for name, pattern in _INJECTION_PATTERNS if pattern.search(raw_text)]
    if _CONTROL_TOKEN_RE.search(raw_text):
        matched.append("control_token")
    if _DELIMITER_ESCAPE_RE.search(raw_text):
        matched.append("delimiter_breakout")

    cleaned = _CONTROL_TOKEN_RE.sub(" ", raw_text)
    cleaned = _DELIMITER_ESCAPE_RE.sub("[redacted-tag]", cleaned)
    cleaned = cleaned.replace("\x00", "").strip()

    return PromptScanResult(
        sanitized_text=cleaned,
        injection_detected=bool(matched),
        matched_patterns=matched,
    )
