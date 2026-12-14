"""Intermediate dataclasses produced by document parsers and chunkers."""

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True, slots=True)
class ParsedBlock:
    """Logical content unit extracted from a document with section and page provenance."""

    text: str
    section: str | None = None
    page_start: int | None = None
    page_end: int | None = None


@dataclass(frozen=True, slots=True)
class ParsedDocument:
    """Normalized structural representation of a parsed file."""

    blocks: list[ParsedBlock]
    page_count: int | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ChunkCandidate:
    """Section-aware chunk ready for PostgreSQL FTS persistence and downstream indexing."""

    chunk_index: int
    section: str | None
    page_start: int | None
    page_end: int | None
    content: str
    metadata_json: dict[str, Any]
