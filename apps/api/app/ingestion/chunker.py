"""Section-aware semantic boundary chunker preserving headings and page spans."""

from uuid import UUID

from app.ingestion.models import ChunkCandidate, ParsedBlock, ParsedDocument


def _split_oversized_text(text: str, *, max_chars: int, overlap_chars: int) -> list[str]:
    """Split a single oversized section along paragraph, line, sentence, or word boundaries."""
    if len(text) <= max_chars:
        return [text]

    segments: list[str] = []
    paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
    current = ""

    for para in paragraphs:
        if len(para) > max_chars:
            if current:
                segments.append(current)
                current = ""
            # Hard-split long paragraph on whitespace near max_chars
            start = 0
            while start < len(para):
                end = min(start + max_chars, len(para))
                if end < len(para):
                    space_idx = para.rfind(" ", start + max_chars // 2, end)
                    if space_idx > start:
                        end = space_idx
                piece = para[start:end].strip()
                if piece:
                    segments.append(piece)
                if end >= len(para):
                    break
                next_start = max(end - overlap_chars, start + 1)
                start = next_start
            continue

        candidate = f"{current}\n\n{para}" if current else para
        if len(candidate) <= max_chars:
            current = candidate
        else:
            if current:
                segments.append(current)
            if overlap_chars > 0 and current:
                tail = current[-overlap_chars:].lstrip()
                combined = f"{tail}\n\n{para}" if tail else para
                current = combined if len(combined) <= max_chars else para
            else:
                current = para

    if current:
        segments.append(current)
    return segments


def _merge_page_span(blocks: list[ParsedBlock]) -> tuple[int | None, int | None]:
    pages = [p for b in blocks for p in (b.page_start, b.page_end) if p is not None]
    if not pages:
        return None, None
    return min(pages), max(pages)


def chunk_document(
    parsed: ParsedDocument,
    *,
    document_id: UUID,
    document_version_id: UUID,
    source_type: str,
    project_id: UUID | None,
    max_chars: int = 1200,
    overlap_chars: int = 150,
) -> list[ChunkCandidate]:
    """Group parsed blocks into section-intact chunks with provenance metadata."""
    if not parsed.blocks:
        return []

    chunks: list[ChunkCandidate] = []
    group_blocks: list[ParsedBlock] = []
    group_section: str | None = parsed.blocks[0].section
    group_len = 0

    def flush_group() -> None:
        nonlocal group_blocks, group_len
        if not group_blocks:
            return
        body = "\n\n".join(b.text for b in group_blocks if b.text.strip()).strip()
        if not body:
            group_blocks = []
            group_len = 0
            return

        prefix = f"## {group_section}\n\n" if group_section else ""
        full_text = f"{prefix}{body}" if not body.startswith(prefix) else body
        page_start, page_end = _merge_page_span(group_blocks)

        for piece in _split_oversized_text(
            full_text,
            max_chars=max_chars,
            overlap_chars=overlap_chars,
        ):
            idx = len(chunks)
            chunks.append(
                ChunkCandidate(
                    chunk_index=idx,
                    section=group_section,
                    page_start=page_start,
                    page_end=page_end,
                    content=piece,
                    metadata_json={
                        "document_id": str(document_id),
                        "document_version_id": str(document_version_id),
                        "section": group_section,
                        "page_start": page_start,
                        "page_end": page_end,
                        "source_type": source_type,
                        "project_id": str(project_id) if project_id else None,
                        "char_count": len(piece),
                    },
                )
            )
        group_blocks = []
        group_len = 0

    for block in parsed.blocks:
        if not block.text.strip():
            continue
        section_changed = block.section != group_section
        would_overflow = group_blocks and (group_len + len(block.text) + 2 > max_chars)
        if section_changed or would_overflow:
            flush_group()
            group_section = block.section
        group_blocks.append(block)
        group_len += len(block.text) + 2

    flush_group()
    return chunks
