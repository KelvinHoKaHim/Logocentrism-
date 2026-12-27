"""Tests for PyMuPDF4LLM PDF parser, page-number stripping, and scanned fallback hook (T1.2)."""

from __future__ import annotations

import pymupdf
import pytest

from app.services.parsers.models import ParsedBook, ParsedChapter
from app.services.parsers.pdf_parser import LowTextPDFError, parse_pdf


def _build_multipage_pdf() -> bytes:
    doc = pymupdf.open()
    doc.set_metadata({"title": "Monetary History Notes", "author": "A. Economist"})

    # Page 1: repeating running header, heading, mid-sentence break, page number
    p1 = doc.new_page()
    p1.insert_text((72, 36), "MONETARY HISTORY NOTES", fontsize=9)
    p1.insert_text((72, 110), "Ch. 1: Monetary Policy", fontsize=22)
    p1.insert_text(
        (72, 160),
        "Central banks expanded reserves rapidly during the early decade while policymakers",
        fontsize=11,
    )
    p1.insert_text((280, 760), "1", fontsize=9)

    # Page 2: repeating header, continuation of sentence, subheading, footnote, page number
    p2 = doc.new_page()
    p2.insert_text((72, 36), "MONETARY HISTORY NOTES", fontsize=9)
    p2.insert_text(
        (72, 110),
        "debated how quickly supply shocks would ripple through consumer prices.",
        fontsize=11,
    )
    p2.insert_text((72, 160), "1970s Stagflation", fontsize=16)
    p2.insert_text(
        (72, 200),
        "Inflation climbed alongside rising unemployment across major industrial economies.",
        fontsize=11,
    )
    p2.insert_text((280, 760), "2", fontsize=9)

    # Page 3: repeating header, continuation paragraph, "Page 3" footer
    p3 = doc.new_page()
    p3.insert_text((72, 36), "MONETARY HISTORY NOTES", fontsize=9)
    p3.insert_text(
        (72, 110),
        "By the end of the decade, credibility had become the central anchor of policy.",
        fontsize=11,
    )
    p3.insert_text((260, 760), "Page 3", fontsize=9)

    pdf_bytes = doc.tobytes()
    doc.close()
    return pdf_bytes


def _build_blank_scanned_pdf() -> bytes:
    doc = pymupdf.open()
    doc.new_page()
    pdf_bytes = doc.tobytes()
    doc.close()
    return pdf_bytes


class _MockFallbackParser:
    def __init__(self) -> None:
        self.called = False

    def parse(self, pdf_bytes: bytes) -> ParsedBook:
        self.called = True
        assert len(pdf_bytes) > 0
        return ParsedBook(
            title="Scanned Book",
            chapters=[
                ParsedChapter(
                    chapter_index=0,
                    title="OCR Chapter 1",
                    heading_path="OCR Chapter 1",
                    paragraphs=["Recovered via Docling/MinerU fallback."],
                    text="Recovered via Docling/MinerU fallback.",
                )
            ],
        )


def test_parse_multipage_pdf_strips_headers_and_page_numbers() -> None:
    pdf_bytes = _build_multipage_pdf()
    parsed = parse_pdf(pdf_bytes)

    assert parsed.title == "Monetary History Notes"
    assert parsed.author == "A. Economist"
    assert len(parsed.chapters) >= 1

    full_text = "\n\n".join(ch.text for ch in parsed.chapters)
    assert "MONETARY HISTORY NOTES" not in full_text
    assert "Page 3" not in full_text
    assert (
        "policymakers debated how quickly supply shocks would ripple through consumer prices."
        in full_text
    )
    assert "\n1\n" not in full_text
    assert "\n2\n" not in full_text
    assert "credibility had become the central anchor of policy." in full_text


def test_parse_scanned_pdf_routes_to_fallback_or_raises() -> None:
    blank_pdf = _build_blank_scanned_pdf()
    fallback = _MockFallbackParser()

    parsed = parse_pdf(blank_pdf, fallback_parser=fallback)
    assert fallback.called is True
    assert parsed.title == "Scanned Book"
    assert parsed.chapters[0].text == "Recovered via Docling/MinerU fallback."

    with pytest.raises(LowTextPDFError):
        parse_pdf(blank_pdf, fallback_parser=None)
