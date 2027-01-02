"""Shared document parser models."""

from __future__ import annotations

from pydantic import BaseModel, Field


class ParsedChapter(BaseModel):
    """Single extracted chapter with clean ordered paragraphs."""

    chapter_index: int = Field(ge=0)
    title: str
    heading_path: str | None = None
    paragraphs: list[str] = Field(default_factory=list)
    text: str = ""


class ParsedBook(BaseModel):
    """Structured output shared by EPUB, PDF, and fallback parsers."""

    title: str
    author: str | None = None
    language: str | None = None
    description: str | None = None
    cover_bytes: bytes | None = None
    cover_mime_type: str | None = None
    chapters: list[ParsedChapter] = Field(default_factory=list)
