"""EPUB document parser using ebooklib, lxml/BeautifulSoup, and chardet (T1.1)."""

from __future__ import annotations

import os
import re
import tempfile
import threading
import warnings
from pathlib import Path
from typing import Any, Literal

import chardet
from bs4 import BeautifulSoup, Tag, XMLParsedAsHTMLWarning
from ebooklib import ITEM_COVER, ITEM_DOCUMENT, ITEM_IMAGE, epub

from app.services.parsers.control import (
    ProgressCallback,
    emit_progress,
    raise_if_cancelled,
)
from app.services.parsers.models import ParsedBook, ParsedChapter

warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)

_META_CHARSET_RE = re.compile(rb'charset=["\']?\s*([A-Za-z0-9._-]+)', re.IGNORECASE)
_XML_ENCODING_RE = re.compile(rb'encoding=["\']\s*([A-Za-z0-9._-]+)["\']', re.IGNORECASE)
_WHITESPACE_RE = re.compile(r"\s+")


def _normalize_charset(encoding: str) -> str:
    lowered = encoding.strip().lower()
    if lowered in {"gb2312", "gbk"}:
        return "gb18030"
    if lowered == "big5":
        return "big5hkscs"
    return lowered


def _decode_html_bytes(raw: bytes) -> str:
    """Safely decode HTML/XHTML bytes with UTF-8, declared charset, and chardet fallback."""
    if not raw:
        return ""
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        pass

    head = raw[:1024]
    for pattern in (_XML_ENCODING_RE, _META_CHARSET_RE):
        match = pattern.search(head)
        if match:
            declared = _normalize_charset(match.group(1).decode("ascii", errors="ignore"))
            try:
                return raw.decode(declared)
            except (LookupError, UnicodeDecodeError):
                pass

    detected = chardet.detect(raw)
    encoding = detected.get("encoding")
    if isinstance(encoding, str) and encoding:
        normalized = _normalize_charset(encoding)
        try:
            return raw.decode(normalized, errors="replace")
        except LookupError:
            pass

    return raw.decode("utf-8", errors="replace")


def _plain_metadata_text(value: str) -> str | None:
    """Strip markup and collapse whitespace from a metadata string."""
    cleaned = BeautifulSoup(value, "lxml").get_text(" ", strip=True)
    cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip()
    return cleaned or None


def _extract_metadata_value(book: epub.EpubBook, field: str) -> str | None:
    values = book.get_metadata("DC", field)
    if not values:
        return None
    first = values[0][0]
    if isinstance(first, str) and first.strip():
        return _plain_metadata_text(first)
    return None


def _extract_cover(book: epub.EpubBook) -> tuple[bytes | None, str | None]:
    # 1. Explicit ITEM_COVER item
    cover_items = list(book.get_items_of_type(ITEM_COVER))
    if cover_items:
        item = cover_items[0]
        content = item.get_content()
        if content:
            return bytes(content), getattr(item, "media_type", None) or "image/jpeg"

    # 2. OPF cover metadata referencing an image item id
    cover_meta = book.get_metadata("OPF", "cover")
    if cover_meta:
        attrs = cover_meta[0][1] if len(cover_meta[0]) > 1 else {}
        cover_id = attrs.get("content") if isinstance(attrs, dict) else None
        if isinstance(cover_id, str):
            cover_item = book.get_item_with_id(cover_id)
            if cover_item is not None and cover_item.get_content():
                return (
                    bytes(cover_item.get_content()),
                    getattr(cover_item, "media_type", None) or "image/jpeg",
                )

    # 3. Heuristic fallback: image item whose id or filename contains "cover"
    for item in book.get_items_of_type(ITEM_IMAGE):
        item_id = (getattr(item, "id", "") or "").lower()
        item_name = (item.get_name() or "").lower()
        if "cover" in item_id or "cover" in item_name:
            content = item.get_content()
            if content:
                return bytes(content), getattr(item, "media_type", None) or "image/jpeg"

    return None, None


def _build_toc_title_map(toc: Any) -> dict[str, str]:
    mapping: dict[str, str] = {}

    def _walk(nodes: Any) -> None:
        if isinstance(nodes, (list, tuple)):
            for node in nodes:
                _walk(node)
        elif hasattr(nodes, "href") and hasattr(nodes, "title"):
            href = str(nodes.href or "").split("#", 1)[0].lstrip("/")
            title = str(nodes.title or "").strip()
            if href and title:
                mapping[href] = title
        elif isinstance(nodes, tuple) and len(nodes) == 2:
            _walk(nodes[0])
            _walk(nodes[1])

    _walk(toc)
    return mapping


def _is_footnote_tag(tag: Tag) -> bool:
    epub_type = tag.get("epub:type") or ""
    if isinstance(epub_type, list):
        epub_type = " ".join(epub_type)
    if any(tok in epub_type.lower() for tok in ("footnote", "endnote", "rearnote", "note")):
        return True

    classes = tag.get("class") or []
    class_str = " ".join(classes).lower() if isinstance(classes, list) else str(classes).lower()
    if any(tok in class_str for tok in ("footnote", "endnote", "foot-note")):
        return True

    role = str(tag.get("role") or "").lower()
    if role in {"doc-footnote", "doc-endnote", "doc-endnotes"}:
        return True

    return False


def _is_noteref_tag(tag: Tag) -> bool:
    epub_type = tag.get("epub:type") or ""
    if isinstance(epub_type, list):
        epub_type = " ".join(epub_type)
    if "noteref" in epub_type.lower():
        return True
    role = str(tag.get("role") or "").lower()
    return role == "doc-noteref"


def _extract_chapter_text(
    html_bytes: bytes,
    *,
    fallback_title: str,
    footnote_mode: Literal["skip", "inline"],
) -> tuple[str, list[str]]:
    html_text = _decode_html_bytes(html_bytes)
    soup = BeautifulSoup(html_text, "lxml")

    for noise in soup.find_all(["script", "style", "nav", "noscript"]):
        noise.decompose()

    if footnote_mode == "skip":
        for tag in list(soup.find_all(["aside", "div", "section", "li", "p", "ol"])):
            if tag.parent is not None and _is_footnote_tag(tag):
                tag.decompose()
        for tag in list(soup.find_all(["a", "sup"])):
            if tag.parent is None:
                continue
            if _is_noteref_tag(tag):
                tag.decompose()
            elif tag.name == "sup":
                inner_link = tag.find("a")
                if inner_link is not None and (
                    _is_noteref_tag(inner_link)
                    or re.fullmatch(r"[\[\(]?\d+[\]\)]?", tag.get_text(strip=True))
                ):
                    tag.decompose()

    root = soup.body or soup
    title = fallback_title
    heading = root.find(["h1", "h2", "h3"])
    if heading is not None:
        heading_text = _WHITESPACE_RE.sub(" ", heading.get_text(" ", strip=True)).strip()
        if heading_text:
            title = heading_text

    paragraphs: list[str] = []
    block_tags = root.find_all(["h1", "h2", "h3", "h4", "p", "li", "blockquote"])
    for block in block_tags:
        if block.find(["p", "li", "blockquote"]) is not None:
            continue
        cleaned = _WHITESPACE_RE.sub(" ", block.get_text(" ", strip=True)).strip()
        if cleaned:
            paragraphs.append(cleaned)

    if not paragraphs:
        raw_text = _WHITESPACE_RE.sub(" ", root.get_text("\n", strip=True)).strip()
        if raw_text:
            paragraphs = [raw_text]

    return title, paragraphs


def parse_epub(
    source: bytes | Path,
    *,
    footnote_mode: Literal["skip", "inline"] = "skip",
    on_progress: ProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
) -> ParsedBook:
    """Parse an EPUB file or raw bytes into structured chapters and metadata."""
    temp_path: str | None = None
    try:
        if isinstance(source, bytes):
            fd, temp_path = tempfile.mkstemp(suffix=".epub")
            with os.fdopen(fd, "wb") as handle:
                handle.write(source)
            read_path = temp_path
        else:
            read_path = str(source)

        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            book = epub.read_epub(read_path)

        title = _extract_metadata_value(book, "title") or "Untitled Book"
        author = _extract_metadata_value(book, "creator")
        language = _extract_metadata_value(book, "language")
        description = _extract_metadata_value(book, "description")
        cover_bytes, cover_mime_type = _extract_cover(book)
        toc_titles = _build_toc_title_map(book.toc)

        ordered_items: list[Any] = []
        seen_ids: set[str] = set()
        for item_id, _linear in book.spine:
            item = book.get_item_with_id(item_id)
            if item is not None and item.get_type() == ITEM_DOCUMENT:
                ordered_items.append(item)
                seen_ids.add(item_id)

        if not ordered_items:
            for item in book.get_items_of_type(ITEM_DOCUMENT):
                item_id = getattr(item, "id", "") or item.get_name()
                if item_id not in seen_ids:
                    ordered_items.append(item)
                    seen_ids.add(item_id)

        chapters: list[ParsedChapter] = []
        items_total = len(ordered_items)
        emit_progress(
            on_progress,
            {
                "phase": "reading_source",
                "items_done": 0,
                "items_total": items_total,
            },
        )
        for idx_hint, item in enumerate(ordered_items):
            raise_if_cancelled(cancel_event)
            item_name = (item.get_name() or "").lstrip("/")
            fallback_title = toc_titles.get(item_name) or f"Chapter {idx_hint + 1}"
            chapter_title, paragraphs = _extract_chapter_text(
                bytes(item.get_content()),
                fallback_title=fallback_title,
                footnote_mode=footnote_mode,
            )
            emit_progress(
                on_progress,
                {
                    "phase": "reading_source",
                    "items_done": idx_hint + 1,
                    "items_total": items_total,
                    "chapters_done": len(chapters),
                },
            )
            # Skip empty nav/cover shell documents with zero prose paragraphs
            if not paragraphs:
                continue
            # Also skip pure navigation TOC pages titled only as nav
            if item_name.lower().endswith("nav.xhtml") and len(paragraphs) <= 1:
                continue

            chapter_index = len(chapters)
            chapters.append(
                ParsedChapter(
                    chapter_index=chapter_index,
                    title=chapter_title,
                    heading_path=chapter_title,
                    paragraphs=paragraphs,
                    text="\n\n".join(paragraphs),
                )
            )
            emit_progress(
                on_progress,
                {
                    "phase": "splitting_chapters",
                    "items_done": idx_hint + 1,
                    "items_total": items_total,
                    "chapters_done": len(chapters),
                    "chapters_total": len(chapters),
                },
            )

        emit_progress(
            on_progress,
            {
                "phase": "splitting_chapters",
                "items_done": items_total,
                "items_total": items_total,
                "chapters_done": len(chapters),
                "chapters_total": len(chapters),
            },
        )
        return ParsedBook(
            title=title,
            author=author,
            language=language,
            description=description,
            cover_bytes=cover_bytes,
            cover_mime_type=cover_mime_type,
            chapters=chapters,
        )
    finally:
        if temp_path is not None and os.path.exists(temp_path):
            os.unlink(temp_path)
