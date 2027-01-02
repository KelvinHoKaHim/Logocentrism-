"""Tests for embedded description/cover extraction and catalog fallback."""

from __future__ import annotations

import asyncio
import os
import tempfile
import uuid
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pymupdf
from ebooklib import epub
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings, get_settings
from app.db import Base, create_db_engine
from app.db.models import Book
from app.db.session import get_db_session
from app.main import create_app
from app.services.book_metadata import (
    enrich_book_metadata,
    lookup_catalog_metadata,
    titles_match,
)
from app.services.parsers.epub_parser import parse_epub
from app.services.parsers.pdf_parser import parse_pdf
from app.services.storage import LocalDiskStorageBackend, upload_cover_key, upload_source_key
from app.tasks.pipeline import get_storage_dep

_TINY_JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"
_OTHER_JPEG = (
    b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd8\xff\xd9"
)


def _build_epub_bytes(*, description: str | None, with_cover: bool) -> bytes:
    book = epub.EpubBook()
    book.set_identifier("urn:uuid:metadata-test-book")
    book.set_title("The Left Hand of Darkness")
    book.set_language("en")
    book.add_author("Ursula K. Le Guin")
    if description:
        book.add_metadata("DC", "description", description)
    if with_cover:
        book.set_cover("cover.jpg", _TINY_JPEG)

    chapter = epub.EpubHtml(title="Chapter 1", file_name="ch1.xhtml", lang="en")
    chapter.content = (
        "<html><body><h1>Chapter 1</h1>"
        "<p>The king was pregnant, and the winter lasted a long time.</p>"
        "</body></html>"
    )
    book.add_item(chapter)
    book.toc = (chapter,)
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = ["nav", chapter]

    fd, path = tempfile.mkstemp(suffix=".epub")
    os.close(fd)
    try:
        epub.write_epub(path, book)
        with open(path, "rb") as handle:
            return handle.read()
    finally:
        if os.path.exists(path):
            os.unlink(path)


def _build_pdf_bytes(*, subject: str | None) -> bytes:
    doc = pymupdf.open()
    metadata = {"title": "Notes on Attention", "author": "A. Researcher"}
    if subject:
        metadata["subject"] = subject
    doc.set_metadata(metadata)
    page = doc.new_page()
    page.insert_text((72, 72), "Attention is the scarce resource of modern work.", fontsize=14)
    pdf_bytes = doc.tobytes()
    doc.close()
    return pdf_bytes


def test_epub_parser_extracts_embedded_description_and_cover() -> None:
    parsed = parse_epub(
        _build_epub_bytes(
            description="<p>A winter planet and a stranded envoy.</p>",
            with_cover=True,
        )
    )
    assert parsed.description == "A winter planet and a stranded envoy."
    assert parsed.cover_bytes == _TINY_JPEG


def test_epub_parser_leaves_description_empty_when_missing() -> None:
    parsed = parse_epub(_build_epub_bytes(description=None, with_cover=False))
    assert parsed.description is None
    assert parsed.cover_bytes is None


def test_pdf_parser_extracts_subject_and_first_page_cover() -> None:
    parsed = parse_pdf(_build_pdf_bytes(subject="A short essay on attention."))
    assert parsed.description == "A short essay on attention."
    assert parsed.cover_bytes is not None
    assert parsed.cover_bytes[:2] == b"\xff\xd8" or parsed.cover_bytes[:8] == b"\x89PNG\r\n\x1a\n"


def test_titles_match_requires_close_title() -> None:
    assert titles_match("The Left Hand of Darkness", "The Left Hand of Darkness")
    assert not titles_match("The Left Hand of Darkness", "A Wizard of Earthsea")


def _catalog_handler(request: httpx.Request) -> httpx.Response:
    url = str(request.url)
    if "openlibrary.org/search.json" in url:
        return httpx.Response(
            200,
            json={
                "docs": [
                    {
                        "title": "The Left Hand of Darkness",
                        "author_name": ["Ursula K. Le Guin"],
                        "key": "/works/OL123W",
                        "cover_i": 42,
                    }
                ]
            },
        )
    if url.endswith("/works/OL123W.json"):
        return httpx.Response(
            200,
            json={"description": {"value": "Genly Ai travels to the planet Gethen."}},
        )
    if "covers.openlibrary.org" in url:
        return httpx.Response(200, content=_OTHER_JPEG, headers={"content-type": "image/jpeg"})
    if "googleapis.com/books" in url:
        return httpx.Response(200, json={"items": []})
    return httpx.Response(404, json={"error": "unexpected url"})


async def test_catalog_lookup_returns_matched_description_and_cover() -> None:
    transport = httpx.MockTransport(_catalog_handler)
    async with httpx.AsyncClient(transport=transport) as client:
        result = await lookup_catalog_metadata(
            "The Left Hand of Darkness",
            "Ursula K. Le Guin",
            http_client=client,
        )
    assert result.description == "Genly Ai travels to the planet Gethen."
    assert result.cover_url == "https://covers.openlibrary.org/b/id/42-L.jpg"
    assert result.source_name == "Open Library"


async def test_enrich_prefers_embedded_metadata_over_catalog(tmp_path: Path) -> None:
    storage = LocalDiskStorageBackend(tmp_path / "storage")
    user_id = uuid.uuid4()
    book_id = uuid.uuid4()
    source_key = upload_source_key(user_id, book_id, "epub")
    storage.put_bytes(
        source_key,
        _build_epub_bytes(description="Embedded blurb from the EPUB.", with_cover=True),
        content_type="application/epub+zip",
    )
    book = Book(
        id=book_id,
        user_id=user_id,
        title="The Left Hand of Darkness",
        author="Ursula K. Le Guin",
        source_r2_key=source_key,
        source_format="epub",
        mode="fiction",
        primary_lang="en",
        status="ready",
    )
    settings = Settings(app_env="test", catalog_lookup_enabled=True)
    transport = httpx.MockTransport(_catalog_handler)
    async with httpx.AsyncClient(transport=transport) as client:
        await enrich_book_metadata(
            book,
            storage=storage,
            settings=settings,
            http_client=client,
            allow_catalog_lookup=True,
        )

    assert book.description == "Embedded blurb from the EPUB."
    assert book.description_source == "embedded"
    assert book.cover_r2_key == upload_cover_key(user_id, book_id)
    assert storage.get_bytes(book.cover_r2_key) == _TINY_JPEG


async def test_enrich_uses_catalog_when_source_has_no_description_or_cover(
    tmp_path: Path,
) -> None:
    storage = LocalDiskStorageBackend(tmp_path / "storage")
    user_id = uuid.uuid4()
    book_id = uuid.uuid4()
    source_key = upload_source_key(user_id, book_id, "epub")
    storage.put_bytes(
        source_key,
        _build_epub_bytes(description=None, with_cover=False),
        content_type="application/epub+zip",
    )
    book = Book(
        id=book_id,
        user_id=user_id,
        title="The Left Hand of Darkness",
        author="Ursula K. Le Guin",
        source_r2_key=source_key,
        source_format="epub",
        mode="fiction",
        primary_lang="en",
        status="ready",
    )
    settings = Settings(app_env="production", catalog_lookup_enabled=True)
    transport = httpx.MockTransport(_catalog_handler)
    async with httpx.AsyncClient(transport=transport) as client:
        await enrich_book_metadata(
            book,
            storage=storage,
            settings=settings,
            http_client=client,
            allow_catalog_lookup=True,
        )

    assert book.description == "Genly Ai travels to the planet Gethen."
    assert book.description_source == "catalog"
    assert book.cover_r2_key is not None
    assert storage.get_bytes(book.cover_r2_key) == _OTHER_JPEG


async def test_enrich_does_not_replace_existing_cover(tmp_path: Path) -> None:
    storage = LocalDiskStorageBackend(tmp_path / "storage")
    user_id = uuid.uuid4()
    book_id = uuid.uuid4()
    source_key = upload_source_key(user_id, book_id, "epub")
    cover_key = upload_cover_key(user_id, book_id)
    storage.put_bytes(
        source_key,
        _build_epub_bytes(description=None, with_cover=True),
        content_type="application/epub+zip",
    )
    storage.put_bytes(cover_key, _OTHER_JPEG, content_type="image/jpeg")
    book = Book(
        id=book_id,
        user_id=user_id,
        title="The Left Hand of Darkness",
        author="Ursula K. Le Guin",
        cover_r2_key=cover_key,
        source_r2_key=source_key,
        source_format="epub",
        mode="fiction",
        primary_lang="en",
        status="ready",
        description="Already stored.",
        description_source="embedded",
    )
    settings = Settings(app_env="production", catalog_lookup_enabled=True)
    transport = httpx.MockTransport(_catalog_handler)
    async with httpx.AsyncClient(transport=transport) as client:
        await enrich_book_metadata(
            book,
            storage=storage,
            settings=settings,
            http_client=client,
            allow_catalog_lookup=True,
        )

    assert storage.get_bytes(cover_key) == _OTHER_JPEG
    assert book.cover_r2_key == cover_key


async def test_enrich_leaves_description_empty_when_catalog_misses(tmp_path: Path) -> None:
    storage = LocalDiskStorageBackend(tmp_path / "storage")
    user_id = uuid.uuid4()
    book_id = uuid.uuid4()
    source_key = upload_source_key(user_id, book_id, "epub")
    storage.put_bytes(
        source_key,
        _build_epub_bytes(description=None, with_cover=False),
        content_type="application/epub+zip",
    )
    book = Book(
        id=book_id,
        user_id=user_id,
        title="Original Night Tram Story",
        author="Original",
        source_r2_key=source_key,
        source_format="epub",
        mode="fiction",
        primary_lang="en",
        status="ready",
    )

    def _miss_handler(request: httpx.Request) -> httpx.Response:
        if "search.json" in str(request.url) or "googleapis.com" in str(request.url):
            return httpx.Response(200, json={"docs": [], "items": []})
        return httpx.Response(404)

    settings = Settings(app_env="production", catalog_lookup_enabled=True)
    transport = httpx.MockTransport(_miss_handler)
    async with httpx.AsyncClient(transport=transport) as client:
        await enrich_book_metadata(
            book,
            storage=storage,
            settings=settings,
            http_client=client,
            allow_catalog_lookup=True,
        )

    assert book.description is None
    assert book.description_source is None
    assert book.cover_r2_key is None


def test_get_book_returns_embedded_description_and_cover() -> None:
    db_fd, db_path = tempfile.mkstemp(suffix=".db")
    os.close(db_fd)
    storage_dir = tempfile.mkdtemp()
    storage = LocalDiskStorageBackend(Path(storage_dir))
    db_url = f"sqlite+aiosqlite:///{db_path}"
    user_id = uuid.UUID("00000000-0000-4000-8000-000000000099")
    book_id = uuid.uuid4()
    source_key = upload_source_key(user_id, book_id, "epub")
    storage.put_bytes(
        source_key,
        _build_epub_bytes(description="Embedded library description.", with_cover=True),
        content_type="application/epub+zip",
    )

    test_settings = Settings(
        app_env="test",
        storage_mode="local",
        local_storage_path=storage_dir,
        catalog_lookup_enabled=False,
        auto_seed_demo=False,
        database_url=db_url,
    )
    engine = create_db_engine(db_url)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    async def _init_db() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with session_factory() as session:
            session.add(
                Book(
                    id=book_id,
                    user_id=user_id,
                    title="The Left Hand of Darkness",
                    author="Ursula K. Le Guin",
                    source_r2_key=source_key,
                    source_format="epub",
                    mode="fiction",
                    primary_lang="en",
                    status="ready",
                )
            )
            await session.commit()

    asyncio.run(_init_db())
    app = create_app()

    async def _override_db() -> AsyncIterator[AsyncSession]:
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_storage_dep] = lambda: storage
    app.dependency_overrides[get_settings] = lambda: test_settings

    try:
        with TestClient(app) as client:
            response = client.get(
                f"/v1/books/{book_id}",
                headers={"X-User-Id": str(user_id)},
            )
            assert response.status_code == 200
            payload = response.json()
            assert payload["description"] == "Embedded library description."
            assert payload["description_source"] == "embedded"
            assert payload["cover_url"]
    finally:
        app.dependency_overrides.clear()
        asyncio.run(engine.dispose())
        os.unlink(db_path)
