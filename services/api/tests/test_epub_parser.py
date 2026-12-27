"""Tests for EPUB parser covering bilingual EN/ZH/YUE content, cover, and footnotes (T1.1)."""

from __future__ import annotations

import os
import tempfile

from ebooklib import epub

from app.services.parsers.epub_parser import parse_epub

_TINY_JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"


def _build_bilingual_epub_bytes() -> bytes:
    book = epub.EpubBook()
    book.set_identifier("urn:uuid:12345678-1234-5678-1234-567812345678")
    book.set_title("Harbor Lights / 維港燈影")
    book.set_language("yue")
    book.add_author("Mei-Ling Ho")
    book.set_cover("cover.jpg", _TINY_JPEG)

    ch1 = epub.EpubHtml(title="Chapter 1: Ferry", file_name="ch1.xhtml", lang="en")
    ch1.content = (
        "<html><body>"
        "<h1>Chapter 1: Ferry Pier</h1>"
        '<p>Rain drummed against the terminal glass.<sup id="r1">'
        '<a epub:type="noteref" href="#fn1">1</a></sup></p>'
        "<p>他低聲說：「今晚過海之前，記得帶齊所有 file。」</p>"
        '<aside epub:type="footnote" id="fn1">'
        "<p>Footnote text explaining Star Ferry history.</p>"
        "</aside>"
        "</body></html>"
    )

    ch2 = epub.EpubHtml(title="第二章：渡輪", file_name="ch2.xhtml", lang="zh")
    ch2.content = (
        "<html><body>"
        "<h1>第二章：中環碼頭</h1>"
        "<p>清晨的微风穿过广场，人们匆匆赶往地铁站。</p>"
        "<p>\"We will meet after the briefing,\" Julian said calmly.</p>"
        "</body></html>"
    )

    book.add_item(ch1)
    book.add_item(ch2)
    book.toc = (ch1, ch2)
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = ["nav", ch1, ch2]

    fd, path = tempfile.mkstemp(suffix=".epub")
    os.close(fd)
    try:
        epub.write_epub(path, book)
        with open(path, "rb") as handle:
            return handle.read()
    finally:
        if os.path.exists(path):
            os.unlink(path)


def test_parse_bilingual_epub_skips_footnotes_and_extracts_cover() -> None:
    epub_bytes = _build_bilingual_epub_bytes()
    parsed = parse_epub(epub_bytes, footnote_mode="skip")

    assert parsed.title == "Harbor Lights / 維港燈影"
    assert parsed.author == "Mei-Ling Ho"
    assert parsed.language == "yue"
    assert parsed.cover_bytes == _TINY_JPEG
    assert len(parsed.chapters) == 2

    ch0, ch1 = parsed.chapters
    assert ch0.chapter_index == 0
    assert ch0.title == "Chapter 1: Ferry Pier"
    assert "Rain drummed against the terminal glass." in ch0.text
    assert "他低聲說：「今晚過海之前，記得帶齊所有 file。」" in ch0.text
    assert "Footnote text explaining Star Ferry history." not in ch0.text

    assert ch1.chapter_index == 1
    assert ch1.title == "第二章：中環碼頭"
    assert "清晨的微风穿过广场" in ch1.text
    assert "Julian said calmly." in ch1.text


def test_parse_bilingual_epub_inline_footnotes() -> None:
    epub_bytes = _build_bilingual_epub_bytes()
    parsed = parse_epub(epub_bytes, footnote_mode="inline")

    assert len(parsed.chapters) == 2
    assert "Footnote text explaining Star Ferry history." in parsed.chapters[0].text
