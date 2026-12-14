"""Unit tests for multi-format document parsers and section-aware chunker."""

from pathlib import Path
from typing import Any
from uuid import uuid4

import docx
import pymupdf
import pytest
from pptx import Presentation

from app.ingestion.chunker import chunk_document
from app.ingestion.parsers import DocumentParseError, normalize_text, parse_file


def test_normalize_text_strips_nul_and_excess_whitespace() -> None:
    raw = "Line one\x00  \r\n\r\n\r\n\r\nLine two\t  \rLine three"
    assert normalize_text(raw) == "Line one\n\nLine two\nLine three"


def test_pdf_parser_preserves_pages_and_sections(tmp_path: Path) -> None:
    pdf_path = tmp_path / "arch.pdf"
    pdf_lib: Any = pymupdf
    doc = pdf_lib.open()
    page1 = doc.new_page()
    page1.insert_text((72, 72), "System Architecture", fontsize=18)
    page1.insert_text((72, 110), "Personal AI OS uses FastAPI and PostgreSQL.", fontsize=11)

    page2 = doc.new_page()
    page2.insert_text((72, 72), "Retrieval Layer", fontsize=18)
    page2.insert_text((72, 110), "Exact ticket reference ATG-1042 is indexed here.", fontsize=11)
    doc.save(pdf_path)
    doc.close()

    parsed = parse_file(pdf_path, "pdf")
    assert parsed.page_count == 2
    assert len(parsed.blocks) >= 2
    assert parsed.blocks[0].page_start == 1
    assert any(b.page_start == 2 and "ATG-1042" in b.text for b in parsed.blocks)

    chunks = chunk_document(
        parsed,
        document_id=uuid4(),
        document_version_id=uuid4(),
        source_type="pdf",
        project_id=None,
    )
    assert any(c.page_start == 1 and "FastAPI" in c.content for c in chunks)
    assert any(c.page_start == 2 and "ATG-1042" in c.content for c in chunks)


def test_docx_parser_preserves_headings_and_tables_in_order(tmp_path: Path) -> None:
    docx_path = tmp_path / "spec.docx"
    document = docx.Document()
    document.add_heading("Architecture", level=1)
    document.add_heading("Database", level=2)
    document.add_paragraph("PostgreSQL is the canonical system of record.")
    table = document.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "Engine"
    table.cell(0, 1).text = "Role"
    table.cell(1, 0).text = "Qdrant"
    table.cell(1, 1).text = "Vector Index"
    document.save(str(docx_path))

    parsed = parse_file(docx_path, "docx")
    assert len(parsed.blocks) == 2
    assert parsed.blocks[0].section == "Architecture > Database"
    assert "PostgreSQL" in parsed.blocks[0].text
    assert "Qdrant | Vector Index" in parsed.blocks[1].text


def test_pptx_parser_extracts_slides_tables_and_notes(tmp_path: Path) -> None:
    pptx_path = tmp_path / "deck.pptx"
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[1])
    if slide.shapes.title:
        slide.shapes.title.text = "Phase 2 Roadmap"
    body = slide.placeholders[1]
    body.text = "Implement section-aware chunking and FTS."
    notes_frame = slide.notes_slide.notes_text_frame
    if notes_frame:
        notes_frame.text = "Mention ATG benchmark metrics."
    prs.save(str(pptx_path))

    parsed = parse_file(pptx_path, "pptx")
    assert parsed.page_count == 1
    assert parsed.blocks[0].section == "Phase 2 Roadmap"
    assert parsed.blocks[0].page_start == 1
    assert "section-aware chunking" in parsed.blocks[0].text
    assert "Speaker notes: Mention ATG benchmark metrics." in parsed.blocks[0].text


def test_markdown_html_csv_json_and_txt_parsers(tmp_path: Path) -> None:
    md_path = tmp_path / "notes.md"
    md_path.write_text(
        "# Overview\nIntro text.\n\n## Security\nLocal-first policy.\n",
        encoding="utf-8",
    )
    md_parsed = parse_file(md_path, "markdown")
    assert md_parsed.blocks[0].section == "Overview"
    assert md_parsed.blocks[1].section == "Overview > Security"

    html_path = tmp_path / "page.html"
    html_path.write_text(
        "<html><head><script>alert(1)</script></head>"
        "<body><h1>Guide</h1><p>Clean paragraph.</p></body></html>",
        encoding="utf-8",
    )
    html_parsed = parse_file(html_path, "html")
    assert len(html_parsed.blocks) == 1
    assert html_parsed.blocks[0].section == "Guide"
    assert "alert(1)" not in html_parsed.blocks[0].text

    csv_path = tmp_path / "metrics.csv"
    csv_path.write_text("metric,value\nRecall@5,0.91\n", encoding="utf-8")
    csv_parsed = parse_file(csv_path, "csv")
    assert "Recall@5 | 0.91" in csv_parsed.blocks[0].text

    json_path = tmp_path / "config.json"
    json_path.write_text('{"database": {"engine": "postgres"}}', encoding="utf-8")
    json_parsed = parse_file(json_path, "json")
    assert json_parsed.blocks[0].section == "database"

    txt_path = tmp_path / "plain.txt"
    txt_path.write_text("1. Introduction\n\nPlain body content.\n", encoding="utf-8")
    txt_parsed = parse_file(txt_path, "txt")
    assert txt_parsed.blocks[0].section == "1. Introduction"


def test_chunker_splits_oversized_section_with_overlap(tmp_path: Path) -> None:
    txt_path = tmp_path / "long.md"
    long_para_a = "Alpha " * 120
    long_para_b = "Beta " * 120
    txt_path.write_text(f"# Deep Dive\n\n{long_para_a}\n\n{long_para_b}", encoding="utf-8")

    parsed = parse_file(txt_path, "markdown")
    chunks = chunk_document(
        parsed,
        document_id=uuid4(),
        document_version_id=uuid4(),
        source_type="markdown",
        project_id=None,
        max_chars=500,
        overlap_chars=60,
    )
    assert len(chunks) >= 3
    assert all(c.section == "Deep Dive" for c in chunks)
    assert [c.chunk_index for c in chunks] == list(range(len(chunks)))


def test_corrupt_pdf_raises_document_parse_error(tmp_path: Path) -> None:
    bad_pdf = tmp_path / "corrupt.pdf"
    bad_pdf.write_bytes(b"not-a-valid-pdf-stream")
    with pytest.raises(DocumentParseError):
        parse_file(bad_pdf, "pdf")
