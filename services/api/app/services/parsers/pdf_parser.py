"""PDF document parser using PyMuPDF4LLM with header/footer stripping & fallback hook (T1.2)."""

from __future__ import annotations

import re
import threading
from collections import Counter
from pathlib import Path
from typing import Literal, Protocol

import pymupdf
import pymupdf4llm

from app.services.parsers.control import (
    ParseCancelled,
    ProgressCallback,
    emit_progress,
    raise_if_cancelled,
)
from app.services.parsers.models import ParsedBook, ParsedChapter

_STANDALONE_PAGE_NUM_RE = re.compile(
    r"^\s*(?:page\s*\d+(?:\s*of\s*\d+)?|-\s*\d+\s*-|\d+|第\s*\d+\s*[頁页])\s*$",
    re.IGNORECASE,
)
_DIGIT_NORM_RE = re.compile(r"\d+")
_HYPHEN_WRAP_RE = re.compile(r"([A-Za-z])-\s*\n\s*([a-z])")
_HEADING_RE = re.compile(r"^(#{1,3})\s+(.+?)\s*$")
_TERMINAL_PUNCT = frozenset({".", "!", "?", '"', "'", "”", "’", "。", "！", "？", "…", "」", "』"})
_FOOTNOTE_LINE_RE = re.compile(r"^\s*(?:\[\d+\]|\d+\.)\s*(?:Note|See|Cf\.|Source|Ibid\.)", re.I)


class LowTextPDFError(ValueError):
    """Raised when a PDF appears scanned/empty and no fallback parser is provided."""


class ComplexPDFFallbackParser(Protocol):
    """Protocol for Docling/MinerU fallback parsers handling scanned or complex CJK PDFs."""

    def parse(self, pdf_bytes: bytes) -> ParsedBook:
        """Parse raw PDF bytes into a ParsedBook."""


def _normalize_edge_line(line: str) -> str:
    stripped = re.sub(r"[#*_`]+", "", line).strip()
    stripped = re.sub(r"\s+", " ", stripped)
    return _DIGIT_NORM_RE.sub("#", stripped).lower()


def _detect_repeating_headers_footers(doc: pymupdf.Document) -> set[str]:
    """Identify top/bottom 10% text lines repeated across 2+ pages."""
    if len(doc) < 2:
        return set()

    counts: Counter[str] = Counter()
    for page in doc:
        page_height = float(page.rect.height) or 1.0
        top_cutoff = page_height * 0.12
        bottom_cutoff = page_height * 0.88
        seen_on_page: set[str] = set()
        for block in page.get_text("blocks"):
            _x0, y0, _x1, y1, text = block[0], block[1], block[2], block[3], str(block[4])
            if y1 <= top_cutoff or y0 >= bottom_cutoff:
                for raw_line in text.splitlines():
                    norm = _normalize_edge_line(raw_line)
                    if norm and norm not in seen_on_page:
                        seen_on_page.add(norm)
        for item in seen_on_page:
            counts[item] += 1

    return {pattern for pattern, count in counts.items() if count >= 2}


def _should_use_fallback(doc: pymupdf.Document, min_chars_per_page: int) -> tuple[bool, bool]:
    """Return (low_density, completely_empty) flags for scanned/complex PDF detection."""
    if len(doc) == 0:
        return True, True
    total_chars = 0
    for page in doc:
        text = page.get_text("text") or ""
        total_chars += len("".join(text.split()))
    avg_chars = total_chars / max(1, len(doc))
    return avg_chars < min_chars_per_page, total_chars == 0


def _clean_page_markdown(
    raw_md: str,
    *,
    repeating_edges: set[str],
    footnote_mode: Literal["skip", "inline"],
) -> list[str]:
    lines: list[str] = []
    for raw_line in raw_md.splitlines():
        stripped = raw_line.strip()
        if not stripped:
            lines.append("")
            continue
        plain = re.sub(r"[#*_`]+", "", stripped).strip()
        if _STANDALONE_PAGE_NUM_RE.fullmatch(plain):
            continue
        if _normalize_edge_line(stripped) in repeating_edges:
            continue
        if footnote_mode == "skip" and _FOOTNOTE_LINE_RE.match(plain):
            continue
        lines.append(stripped)

    # Collapse excess blank lines
    joined = "\n".join(lines)
    joined = _HYPHEN_WRAP_RE.sub(r"\1\2", joined)
    joined = re.sub(r"\n{3,}", "\n\n", joined).strip()
    return joined.splitlines() if joined else []


def _strip_inline_md(text: str) -> str:
    cleaned = re.sub(r"\*\*(.+?)\*\*", r"\1", text)
    cleaned = re.sub(r"\*(.+?)\*", r"\1", cleaned)
    cleaned = re.sub(r"`(.+?)`", r"\1", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def _merge_page_paragraphs(page_lines_list: list[list[str]]) -> list[tuple[str, str]]:
    """Return ordered list of ('heading', 'level|text') or ('para', text) items across pages."""
    items: list[tuple[str, str]] = []
    buffer: list[str] = []

    def _flush_buffer() -> None:
        if not buffer:
            return
        merged = " ".join(buffer)
        merged = re.sub(r"\s+", " ", merged).strip()
        if merged:
            items.append(("para", _strip_inline_md(merged)))
        buffer.clear()

    for page_lines in page_lines_list:
        for line in page_lines:
            if not line:
                # Preserve paragraph break only if current buffer ends a complete sentence
                if buffer and buffer[-1][-1] in _TERMINAL_PUNCT:
                    _flush_buffer()
                continue
            heading_match = _HEADING_RE.match(line)
            if heading_match:
                _flush_buffer()
                level = len(heading_match.group(1))
                title = _strip_inline_md(heading_match.group(2))
                if title:
                    items.append(("heading", f"{level}|{title}"))
                continue
            # If the previous line was a mid-sentence break across a page/line boundary, join it
            buffer.append(line)
    _flush_buffer()
    return items


def _build_chapters(items: list[tuple[str, str]], default_title: str) -> list[ParsedChapter]:
    chapters: list[ParsedChapter] = []
    heading_stack: list[tuple[int, str]] = []
    current_title = "Chapter 1" if default_title == "Untitled Book" else default_title
    current_path = current_title
    current_paras: list[str] = []

    def _flush_chapter() -> None:
        if not current_paras:
            return
        chapters.append(
            ParsedChapter(
                chapter_index=len(chapters),
                title=current_title,
                heading_path=current_path,
                paragraphs=list(current_paras),
                text="\n\n".join(current_paras),
            )
        )
        current_paras.clear()

    for kind, value in items:
        if kind == "heading":
            level_str, heading_text = value.split("|", 1)
            level = int(level_str)
            if current_paras:
                _flush_chapter()
            heading_stack = [(lvl, txt) for lvl, txt in heading_stack if lvl < level]
            heading_stack.append((level, heading_text))
            current_title = heading_text
            current_path = " > ".join(txt for _lvl, txt in heading_stack)
        else:
            current_paras.append(value)

    _flush_chapter()
    return chapters


def _extract_pdf_cover(doc: pymupdf.Document) -> tuple[bytes | None, str | None]:
    """Grab a cover from the first page: a large embedded image, else a page render."""
    if len(doc) == 0:
        return None, None
    page = doc[0]
    best_image: dict[str, object] | None = None
    best_area = 0
    for image in page.get_images(full=True):
        xref = int(image[0])
        try:
            info = doc.extract_image(xref)
        except Exception:
            continue
        width = int(info.get("width") or 0)
        height = int(info.get("height") or 0)
        area = width * height
        raw = info.get("image")
        if (
            area > best_area
            and width >= 200
            and height >= 200
            and isinstance(raw, (bytes, bytearray))
        ):
            best_image = info
            best_area = area
    if best_image is not None:
        ext = str(best_image.get("ext") or "jpeg").lower()
        mime = "image/png" if ext == "png" else "image/jpeg"
        image_bytes = best_image.get("image")
        if isinstance(image_bytes, (bytes, bytearray)):
            return bytes(image_bytes), mime
    pixmap = page.get_pixmap(matrix=pymupdf.Matrix(1.4, 1.4), alpha=False)
    return pixmap.tobytes("jpeg"), "image/jpeg"


def _markdown_for_page(doc: pymupdf.Document, page_index: int) -> str:
    """Run PyMuPDF4LLM layout parsing for one page and return its Markdown."""
    chunks = pymupdf4llm.to_markdown(doc, pages=[page_index], page_chunks=True)
    if isinstance(chunks, list) and chunks:
        first = chunks[0]
        if isinstance(first, dict):
            return str(first.get("text", ""))
        return str(first)
    return str(chunks or "")


def parse_pdf(
    source: bytes | Path,
    *,
    footnote_mode: Literal["skip", "inline"] = "skip",
    fallback_parser: ComplexPDFFallbackParser | None = None,
    min_chars_per_page: int = 35,
    on_progress: ProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
) -> ParsedBook:
    """Parse a PDF file or raw bytes via PyMuPDF4LLM with optional complex/scanned fallback."""
    pdf_bytes = Path(source).read_bytes() if isinstance(source, Path) else source
    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    try:
        raise_if_cancelled(cancel_event)
        pages_total = len(doc)
        emit_progress(
            on_progress,
            {
                "phase": "reading_source",
                "pages_done": 0,
                "pages_total": pages_total,
            },
        )
        low_density, is_empty = _should_use_fallback(doc, min_chars_per_page=min_chars_per_page)
        if low_density:
            if fallback_parser is not None:
                parsed_fallback = fallback_parser.parse(pdf_bytes)
                if not parsed_fallback.cover_bytes:
                    cover_bytes, cover_mime_type = _extract_pdf_cover(doc)
                    parsed_fallback.cover_bytes = cover_bytes
                    parsed_fallback.cover_mime_type = cover_mime_type
                emit_progress(
                    on_progress,
                    {
                        "phase": "splitting_chapters",
                        "pages_done": pages_total,
                        "pages_total": pages_total,
                        "chapters_done": len(parsed_fallback.chapters),
                        "chapters_total": len(parsed_fallback.chapters),
                    },
                )
                return parsed_fallback
            if is_empty:
                raise LowTextPDFError(
                    "PDF contains no extractable text and no Docling/MinerU fallback is configured."
                )

        metadata = doc.metadata or {}
        title = (metadata.get("title") or "").strip() or (
            Path(source).stem if isinstance(source, Path) else "Untitled Book"
        )
        author = (metadata.get("author") or "").strip() or None
        description = (metadata.get("subject") or "").strip() or None
        cover_bytes, cover_mime_type = _extract_pdf_cover(doc)

        repeating_edges = _detect_repeating_headers_footers(doc)
        cleaned_pages: list[list[str]] = []
        for page_index in range(pages_total):
            raise_if_cancelled(cancel_event)
            raw_md = _markdown_for_page(doc, page_index)
            cleaned_pages.append(
                _clean_page_markdown(
                    raw_md,
                    repeating_edges=repeating_edges,
                    footnote_mode=footnote_mode,
                )
            )
            emit_progress(
                on_progress,
                {
                    "phase": "reading_source",
                    "pages_done": page_index + 1,
                    "pages_total": pages_total,
                },
            )

        raise_if_cancelled(cancel_event)
        emit_progress(
            on_progress,
            {
                "phase": "splitting_chapters",
                "pages_done": pages_total,
                "pages_total": pages_total,
            },
        )
        items = _merge_page_paragraphs(cleaned_pages)
        chapters = _build_chapters(items, default_title=title)
        if not chapters and fallback_parser is not None:
            parsed_fallback = fallback_parser.parse(pdf_bytes)
            if not parsed_fallback.cover_bytes:
                parsed_fallback.cover_bytes = cover_bytes
                parsed_fallback.cover_mime_type = cover_mime_type
            if not parsed_fallback.description:
                parsed_fallback.description = description
            return parsed_fallback

        emit_progress(
            on_progress,
            {
                "phase": "splitting_chapters",
                "pages_done": pages_total,
                "pages_total": pages_total,
                "chapters_done": len(chapters),
                "chapters_total": len(chapters),
            },
        )
        return ParsedBook(
            title=title,
            author=author,
            language=None,
            description=description,
            cover_bytes=cover_bytes,
            cover_mime_type=cover_mime_type,
            chapters=chapters,
        )
    except ParseCancelled:
        raise
    finally:
        doc.close()
