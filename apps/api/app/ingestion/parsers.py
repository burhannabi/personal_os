"""Multi-format document parsers preserving sections, tables, and page numbers."""

import json
import re
from collections.abc import Callable
from pathlib import Path
from statistics import median
from typing import Any

import docx
import pandas as pd
import pymupdf
from bs4 import BeautifulSoup, Tag
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.table import Table
from docx.text.paragraph import Paragraph
from markdown_it import MarkdownIt
from pptx import Presentation

from app.ingestion.models import ParsedBlock, ParsedDocument

_MULTI_BLANK_RE = re.compile(r"\n{3,}")
_NUMBERED_HEADING_RE = re.compile(r"^(?:\d+(?:\.\d+)*\.?\s+[A-Z].*|#{1,6}\s+.+)$")


class DocumentParseError(Exception):
    """Raised when a file cannot be decoded or parsed safely."""


def normalize_text(raw: str) -> str:
    """Normalize line endings, strip PostgreSQL-unsafe NUL bytes, and trim noise."""
    cleaned = raw.replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.rstrip() for line in cleaned.split("\n")]
    joined = "\n".join(lines).strip()
    return _MULTI_BLANK_RE.sub("\n\n", joined)


def _format_table_rows(rows: list[list[str]]) -> str:
    """Render tabular cells as compact pipe-delimited rows."""
    formatted: list[str] = []
    for row in rows:
        cells = [normalize_text(cell).replace("\n", " ") for cell in row]
        if any(cells):
            formatted.append(" | ".join(cells))
    return "\n".join(formatted)


def _parse_pdf(path: Path) -> ParsedDocument:
    blocks: list[ParsedBlock] = []
    saw_images = False
    pdf_lib: Any = pymupdf

    with pdf_lib.open(path) as pdf:
        page_count = len(pdf)
        for page_idx, page in enumerate(pdf, start=1):
            if page.get_images(full=False):
                saw_images = True
            page_dict = page.get_text("dict")
            text_spans: list[tuple[str, float, bool]] = []
            font_sizes: list[float] = []

            for raw_block in page_dict.get("blocks", []):
                if raw_block.get("type") != 0:
                    continue
                for raw_line in raw_block.get("lines", []):
                    line_parts: list[str] = []
                    max_size = 0.0
                    any_bold = False
                    for span in raw_line.get("spans", []):
                        txt = str(span.get("text", ""))
                        if txt.strip():
                            size = float(span.get("size", 11.0))
                            flags = int(span.get("flags", 0))
                            font_sizes.append(size)
                            max_size = max(max_size, size)
                            if flags & 16:  # PyMuPDF bold bit
                                any_bold = True
                        line_parts.append(txt)
                    line_text = normalize_text("".join(line_parts))
                    if line_text:
                        text_spans.append((line_text, max_size, any_bold))

            body_size = median(font_sizes) if font_sizes else 11.0
            current_section: str | None = None
            buffer: list[str] = []

            for line_text, size, is_bold in text_spans:
                is_heading = len(line_text) <= 100 and (
                    size >= body_size * 1.18 or (is_bold and _NUMBERED_HEADING_RE.match(line_text))
                )
                if is_heading:
                    if buffer:
                        blocks.append(
                            ParsedBlock(
                                text=normalize_text("\n".join(buffer)),
                                section=current_section,
                                page_start=page_idx,
                                page_end=page_idx,
                            )
                        )
                        buffer = []
                    current_section = line_text
                else:
                    buffer.append(line_text)

            if buffer:
                blocks.append(
                    ParsedBlock(
                        text=normalize_text("\n".join(buffer)),
                        section=current_section,
                        page_start=page_idx,
                        page_end=page_idx,
                    )
                )
            elif current_section is not None:
                blocks.append(
                    ParsedBlock(
                        text=current_section,
                        section=current_section,
                        page_start=page_idx,
                        page_end=page_idx,
                    )
                )

    metadata: dict[str, Any] = {}
    if not blocks and saw_images:
        metadata["ocr_recommended"] = True
    return ParsedDocument(blocks=blocks, page_count=page_count, metadata=metadata)


def _parse_docx(path: Path) -> ParsedDocument:
    document = docx.Document(str(path))
    blocks: list[ParsedBlock] = []
    current_section: str | None = None
    heading_stack: dict[int, str] = {}

    for child in document.element.body.iterchildren():
        if isinstance(child, CT_P):
            para = Paragraph(child, document)
            text = normalize_text(para.text)
            if not text:
                continue
            style_name = (para.style.name if para.style else "") or ""
            if style_name.startswith("Heading"):
                parts = style_name.split()
                level = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 1
                heading_stack = {k: v for k, v in heading_stack.items() if k < level}
                heading_stack[level] = text
                current_section = " > ".join(heading_stack[k] for k in sorted(heading_stack))
            else:
                blocks.append(ParsedBlock(text=text, section=current_section))
        elif isinstance(child, CT_Tbl):
            table = Table(child, document)
            rows = [[cell.text for cell in row.cells] for row in table.rows]
            formatted = _format_table_rows(rows)
            if formatted:
                blocks.append(ParsedBlock(text=formatted, section=current_section))

    return ParsedDocument(blocks=blocks)


def _parse_markdown(path: Path) -> ParsedDocument:
    raw = path.read_text(encoding="utf-8", errors="replace")
    md = MarkdownIt("commonmark")
    tokens = md.parse(raw)

    blocks: list[ParsedBlock] = []
    heading_stack: dict[int, str] = {}
    current_section: str | None = None
    i = 0

    while i < len(tokens):
        tok = tokens[i]
        if tok.type == "heading_open":
            level = int(tok.tag[1]) if len(tok.tag) > 1 and tok.tag[1].isdigit() else 1
            inline_tok = tokens[i + 1] if i + 1 < len(tokens) else None
            heading_text = normalize_text(inline_tok.content if inline_tok else "")
            if heading_text:
                heading_stack = {k: v for k, v in heading_stack.items() if k < level}
                heading_stack[level] = heading_text
                current_section = " > ".join(heading_stack[k] for k in sorted(heading_stack))
            i += 3
            continue

        if tok.type in {"fence", "code_block"}:
            code = normalize_text(tok.content)
            if code:
                blocks.append(ParsedBlock(text=code, section=current_section))
        elif tok.type == "inline" and tok.content.strip():
            # Skip inline inside heading (handled above)
            text = normalize_text(tok.content)
            if text:
                blocks.append(ParsedBlock(text=text, section=current_section))

        i += 1

    if not blocks:
        fallback = normalize_text(raw)
        if fallback:
            blocks.append(ParsedBlock(text=fallback, section=current_section))

    return ParsedDocument(blocks=blocks)


def _parse_txt(path: Path) -> ParsedDocument:
    raw = normalize_text(path.read_text(encoding="utf-8", errors="replace"))
    if not raw:
        return ParsedDocument(blocks=[])

    blocks: list[ParsedBlock] = []
    current_section: str | None = None
    for para in raw.split("\n\n"):
        cleaned = para.strip()
        if not cleaned:
            continue
        lines = cleaned.splitlines()
        if (
            len(lines) == 1
            and len(cleaned) <= 90
            and (_NUMBERED_HEADING_RE.match(cleaned) or cleaned.isupper())
        ):
            current_section = cleaned.lstrip("#").strip()
            continue
        blocks.append(ParsedBlock(text=cleaned, section=current_section))

    if not blocks and current_section:
        blocks.append(ParsedBlock(text=current_section, section=current_section))
    return ParsedDocument(blocks=blocks)


def _parse_html(path: Path) -> ParsedDocument:
    raw = path.read_text(encoding="utf-8", errors="replace")
    soup = BeautifulSoup(raw, "html.parser")
    for noise in soup(["script", "style", "noscript", "svg", "nav", "footer"]):
        noise.decompose()

    blocks: list[ParsedBlock] = []
    heading_stack: dict[int, str] = {}
    current_section: str | None = None

    root = soup.body if soup.body else soup
    tags = ["h1", "h2", "h3", "h4", "h5", "h6", "p", "li", "pre", "blockquote", "table"]
    for el in root.find_all(tags):
        if not isinstance(el, Tag):
            continue
        if el.name in {"p", "li"} and el.find_parent("table") is not None:
            continue
        if el.name.startswith("h") and el.name[1:].isdigit():
            level = int(el.name[1:])
            heading_text = normalize_text(el.get_text(" ", strip=True))
            if heading_text:
                heading_stack = {k: v for k, v in heading_stack.items() if k < level}
                heading_stack[level] = heading_text
                current_section = " > ".join(heading_stack[k] for k in sorted(heading_stack))
        elif el.name == "table":
            rows = [
                [cell.get_text(" ", strip=True) for cell in tr.find_all(["th", "td"])]
                for tr in el.find_all("tr")
            ]
            formatted = _format_table_rows(rows)
            if formatted:
                blocks.append(ParsedBlock(text=formatted, section=current_section))
        else:
            text = normalize_text(el.get_text(" ", strip=True))
            if text:
                blocks.append(ParsedBlock(text=text, section=current_section))

    return ParsedDocument(blocks=blocks)


def _parse_pptx(path: Path) -> ParsedDocument:
    prs = Presentation(str(path))
    blocks: list[ParsedBlock] = []
    slide_count = len(prs.slides)

    for slide_idx, slide in enumerate(prs.slides, start=1):
        title_shape = slide.shapes.title
        slide_title = (
            normalize_text(title_shape.text) if title_shape and title_shape.has_text_frame else ""
        )
        section = slide_title or f"Slide {slide_idx}"
        slide_parts: list[str] = []

        for shape in slide.shapes:
            if shape == title_shape:
                continue
            if shape.has_text_frame:
                txt = normalize_text(shape.text_frame.text)
                if txt:
                    slide_parts.append(txt)
            if shape.has_table:
                rows = [[cell.text for cell in row.cells] for row in shape.table.rows]
                formatted = _format_table_rows(rows)
                if formatted:
                    slide_parts.append(formatted)

        if slide.has_notes_slide and slide.notes_slide.notes_text_frame:
            notes = normalize_text(slide.notes_slide.notes_text_frame.text)
            if notes:
                slide_parts.append(f"Speaker notes: {notes}")

        combined = normalize_text("\n\n".join(slide_parts)) or section
        blocks.append(
            ParsedBlock(
                text=combined,
                section=section,
                page_start=slide_idx,
                page_end=slide_idx,
            )
        )

    return ParsedDocument(blocks=blocks, page_count=slide_count)


def _parse_csv(path: Path) -> ParsedDocument:
    try:
        df = pd.read_csv(path, dtype=str, keep_default_na=False)
    except UnicodeDecodeError:
        df = pd.read_csv(path, dtype=str, keep_default_na=False, encoding="latin-1")

    if df.empty and len(df.columns) == 0:
        return ParsedDocument(blocks=[])

    headers = [str(col) for col in df.columns]
    header_line = " | ".join(headers)
    blocks: list[ParsedBlock] = []
    batch_size = 20

    if df.empty:
        return ParsedDocument(
            blocks=[ParsedBlock(text=f"Columns: {header_line}", section="CSV Header")]
        )

    for start in range(0, len(df), batch_size):
        batch = df.iloc[start : start + batch_size]
        rows_text = [
            " | ".join(str(val) for val in row) for row in batch.itertuples(index=False, name=None)
        ]
        end_row = start + len(batch)
        block_text = normalize_text(f"{header_line}\n" + "\n".join(rows_text))
        blocks.append(
            ParsedBlock(
                text=block_text,
                section=f"Rows {start + 1}-{end_row}",
            )
        )

    return ParsedDocument(blocks=blocks, metadata={"row_count": int(len(df)), "columns": headers})


def _parse_json(path: Path) -> ParsedDocument:
    raw = path.read_text(encoding="utf-8", errors="replace")
    try:
        loaded = json.loads(raw)
    except json.JSONDecodeError:
        cleaned = normalize_text(raw)
        return ParsedDocument(blocks=[ParsedBlock(text=cleaned)] if cleaned else [])

    blocks: list[ParsedBlock] = []
    if isinstance(loaded, dict):
        for key, value in loaded.items():
            pretty = normalize_text(json.dumps({key: value}, indent=2, ensure_ascii=False))
            if pretty:
                blocks.append(ParsedBlock(text=pretty, section=str(key)))
    else:
        pretty = normalize_text(json.dumps(loaded, indent=2, ensure_ascii=False))
        if pretty:
            blocks.append(ParsedBlock(text=pretty, section="JSON Root"))
    return ParsedDocument(blocks=blocks)


_PARSER_REGISTRY: dict[str, Callable[[Path], ParsedDocument]] = {
    "pdf": _parse_pdf,
    "docx": _parse_docx,
    "markdown": _parse_markdown,
    "txt": _parse_txt,
    "html": _parse_html,
    "pptx": _parse_pptx,
    "csv": _parse_csv,
    "json": _parse_json,
}


def parse_file(path: Path, source_type: str) -> ParsedDocument:
    """Parse a document on disk using the parser matching source_type."""
    parser = _PARSER_REGISTRY.get(source_type)
    if parser is None:
        raise DocumentParseError(f"No parser registered for source_type '{source_type}'.")
    try:
        return parser(path)
    except DocumentParseError:
        raise
    except Exception as exc:
        raise DocumentParseError(f"Failed to parse {source_type} file: {exc}") from exc
