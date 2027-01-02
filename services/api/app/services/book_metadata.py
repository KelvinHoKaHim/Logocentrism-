"""Extract or look up book description and cover without inventing copy."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import quote_plus

import httpx
from bs4 import BeautifulSoup

from app.config import Settings
from app.db.models import Book
from app.services.offload import run_blocking
from app.services.parsers.epub_parser import parse_epub
from app.services.parsers.models import ParsedBook
from app.services.parsers.pdf_parser import parse_pdf
from app.services.storage import StorageBackend, upload_cover_key

DescriptionSource = Literal["embedded", "catalog"]

_WHITESPACE_RE = re.compile(r"\s+")
_NON_ALNUM_RE = re.compile(r"[^a-z0-9\u4e00-\u9fff]+")
_MAX_COVER_BYTES = 5_000_000
_OPEN_LIBRARY_SEARCH = "https://openlibrary.org/search.json"
_GOOGLE_BOOKS_SEARCH = "https://www.googleapis.com/books/v1/volumes"
_USER_AGENT = "AudiobookStudio/0.1 (personal library metadata lookup)"


@dataclass(frozen=True)
class CatalogMetadata:
    """Public-catalog description and cover URL matched to a title/author."""

    description: str | None = None
    cover_url: str | None = None
    source_name: str | None = None


def plain_metadata_text(value: str | None) -> str | None:
    """Return collapsed plain text, or None when the value is empty."""
    if not value:
        return None
    cleaned = BeautifulSoup(value, "lxml").get_text(" ", strip=True)
    cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip()
    return cleaned or None


def normalize_match_text(value: str | None) -> str:
    if not value:
        return ""
    return _NON_ALNUM_RE.sub("", value.casefold())


def titles_match(query_title: str, candidate_title: str) -> bool:
    query = normalize_match_text(query_title)
    candidate = normalize_match_text(candidate_title)
    if not query or not candidate:
        return False
    if query == candidate:
        return True
    shorter, longer = (query, candidate) if len(query) <= len(candidate) else (candidate, query)
    return len(shorter) >= 8 and shorter in longer


def authors_match(query_author: str | None, candidate_authors: list[str]) -> bool:
    query = normalize_match_text(query_author)
    if not query:
        return True
    if not candidate_authors:
        return True
    for author in candidate_authors:
        candidate = normalize_match_text(author)
        if candidate and (query in candidate or candidate in query):
            return True
    return False


def parse_source_metadata(source_bytes: bytes, source_format: str) -> ParsedBook | None:
    """Parse embedded title/description/cover from an uploaded source file."""
    try:
        if source_format == "epub":
            return parse_epub(source_bytes)
        return parse_pdf(source_bytes)
    except Exception:
        return None


def _description_from_open_library(payload: Any) -> str | None:
    if isinstance(payload, str):
        return plain_metadata_text(payload)
    if isinstance(payload, dict):
        value = payload.get("value")
        if isinstance(value, str):
            return plain_metadata_text(value)
    return None


async def _get_json(client: httpx.AsyncClient, url: str) -> Any | None:
    try:
        response = await client.get(url)
        if response.status_code != 200:
            return None
        return response.json()
    except (httpx.HTTPError, ValueError):
        return None


async def _lookup_open_library(
    client: httpx.AsyncClient,
    *,
    title: str,
    author: str | None,
) -> CatalogMetadata:
    query = f"{_OPEN_LIBRARY_SEARCH}?title={quote_plus(title)}&limit=5"
    if author:
        query += f"&author={quote_plus(author)}"
    payload = await _get_json(client, query)
    docs = payload.get("docs") if isinstance(payload, dict) else None
    if not isinstance(docs, list):
        return CatalogMetadata()

    for doc in docs:
        if not isinstance(doc, dict):
            continue
        candidate_title = str(doc.get("title") or "")
        raw_authors = doc.get("author_name")
        candidate_authors = (
            [str(item) for item in raw_authors] if isinstance(raw_authors, list) else []
        )
        if not titles_match(title, candidate_title):
            continue
        if not authors_match(author, candidate_authors):
            continue

        description = None
        work_key = doc.get("key")
        if isinstance(work_key, str) and work_key.startswith("/works/"):
            work = await _get_json(client, f"https://openlibrary.org{work_key}.json")
            if isinstance(work, dict):
                description = _description_from_open_library(work.get("description"))

        cover_url = None
        cover_id = doc.get("cover_i")
        if isinstance(cover_id, int):
            cover_url = f"https://covers.openlibrary.org/b/id/{cover_id}-L.jpg"

        if description or cover_url:
            return CatalogMetadata(
                description=description,
                cover_url=cover_url,
                source_name="Open Library",
            )
    return CatalogMetadata()


async def _lookup_google_books(
    client: httpx.AsyncClient,
    *,
    title: str,
    author: str | None,
) -> CatalogMetadata:
    terms = [f"intitle:{title}"]
    if author:
        terms.append(f"inauthor:{author}")
    url = f"{_GOOGLE_BOOKS_SEARCH}?q={quote_plus(' '.join(terms))}&maxResults=5"
    payload = await _get_json(client, url)
    items = payload.get("items") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        return CatalogMetadata()

    for item in items:
        info = item.get("volumeInfo") if isinstance(item, dict) else None
        if not isinstance(info, dict):
            continue
        candidate_title = str(info.get("title") or "")
        raw_authors = info.get("authors")
        candidate_authors = (
            [str(entry) for entry in raw_authors] if isinstance(raw_authors, list) else []
        )
        if not titles_match(title, candidate_title):
            continue
        if not authors_match(author, candidate_authors):
            continue
        description = plain_metadata_text(
            info.get("description") if isinstance(info.get("description"), str) else None
        )
        cover_url = None
        image_links = info.get("imageLinks")
        if isinstance(image_links, dict):
            for key in ("extraLarge", "large", "medium", "thumbnail", "smallThumbnail"):
                value = image_links.get(key)
                if isinstance(value, str) and value.startswith("http"):
                    cover_url = value.replace("http://", "https://")
                    break
        if description or cover_url:
            return CatalogMetadata(
                description=description,
                cover_url=cover_url,
                source_name="Google Books",
            )
    return CatalogMetadata()


async def lookup_catalog_metadata(
    title: str,
    author: str | None,
    *,
    http_client: httpx.AsyncClient | None = None,
) -> CatalogMetadata:
    """Look up a public description and cover by title/author. Never invents text."""
    cleaned_title = title.strip()
    if not cleaned_title or cleaned_title == "Untitled Book":
        return CatalogMetadata()

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(
        timeout=8.0,
        headers={"User-Agent": _USER_AGENT},
        follow_redirects=True,
    )
    try:
        open_library = await _lookup_open_library(client, title=cleaned_title, author=author)
        if open_library.description and open_library.cover_url:
            return open_library
        google = await _lookup_google_books(client, title=cleaned_title, author=author)
        return CatalogMetadata(
            description=open_library.description or google.description,
            cover_url=open_library.cover_url or google.cover_url,
            source_name=open_library.source_name or google.source_name,
        )
    finally:
        if owns_client:
            await client.aclose()


async def download_cover_bytes(
    cover_url: str,
    *,
    http_client: httpx.AsyncClient | None = None,
) -> tuple[bytes, str] | None:
    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(
        timeout=8.0,
        headers={"User-Agent": _USER_AGENT},
        follow_redirects=True,
    )
    try:
        response = await client.get(cover_url)
        if response.status_code != 200:
            return None
        content_type = (response.headers.get("content-type") or "image/jpeg").split(";")[0].strip()
        if not content_type.startswith("image/"):
            return None
        data = response.content
        if not data or len(data) > _MAX_COVER_BYTES:
            return None
        return data, content_type
    except httpx.HTTPError:
        return None
    finally:
        if owns_client:
            await client.aclose()


async def _store_cover(
    book: Book,
    storage: StorageBackend,
    cover_bytes: bytes,
    mime_type: str | None,
) -> None:
    cover_key = upload_cover_key(book.user_id, book.id)
    await run_blocking(
        storage.put_bytes,
        cover_key,
        cover_bytes,
        content_type=mime_type or "image/jpeg",
    )
    book.cover_r2_key = cover_key


def catalog_lookup_allowed(settings: Settings) -> bool:
    if not settings.catalog_lookup_enabled:
        return False
    # Keep unit tests offline unless a test opts in with allow_catalog_lookup=True.
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return False
    return True


async def enrich_book_metadata(
    book: Book,
    *,
    storage: StorageBackend,
    settings: Settings,
    parsed: ParsedBook | None = None,
    http_client: httpx.AsyncClient | None = None,
    allow_catalog_lookup: bool | None = None,
) -> bool:
    """Fill missing description/cover from the source file, then a public catalog.

    Existing covers are never replaced. Catalog text is stored only when a real
    matching record is found. Returns True when the book row changed.
    """
    changed = False
    lookup_enabled = (
        catalog_lookup_allowed(settings) if allow_catalog_lookup is None else allow_catalog_lookup
    )

    if parsed is None and await run_blocking(storage.object_exists, book.source_r2_key):
        source_bytes = await run_blocking(storage.get_bytes, book.source_r2_key)
        parsed = await run_blocking(parse_source_metadata, source_bytes, book.source_format)

    if parsed is not None:
        if parsed.author and not book.author:
            book.author = parsed.author
            changed = True
        embedded_description = plain_metadata_text(parsed.description)
        if embedded_description:
            if book.description != embedded_description or book.description_source != "embedded":
                book.description = embedded_description
                book.description_source = "embedded"
                changed = True
        cover_present = bool(
            book.cover_r2_key and await run_blocking(storage.object_exists, book.cover_r2_key)
        )
        if parsed.cover_bytes and not cover_present:
            await _store_cover(book, storage, parsed.cover_bytes, parsed.cover_mime_type)
            changed = True

    needs_description = not (book.description and book.description.strip())
    needs_cover = not (
        book.cover_r2_key and await run_blocking(storage.object_exists, book.cover_r2_key)
    )
    if lookup_enabled and (needs_description or needs_cover):
        catalog = await lookup_catalog_metadata(
            book.title,
            book.author,
            http_client=http_client,
        )
        if needs_description and catalog.description:
            book.description = catalog.description
            book.description_source = "catalog"
            changed = True
        if needs_cover and catalog.cover_url:
            downloaded = await download_cover_bytes(catalog.cover_url, http_client=http_client)
            if downloaded is not None:
                cover_bytes, mime_type = downloaded
                await _store_cover(book, storage, cover_bytes, mime_type)
                changed = True

    settings_json = dict(book.settings_json or {})
    if not settings_json.get("embedded_metadata_checked"):
        settings_json["embedded_metadata_checked"] = True
        book.settings_json = settings_json
        changed = True
    if lookup_enabled and not settings_json.get("catalog_lookup_done"):
        settings_json["catalog_lookup_done"] = True
        book.settings_json = settings_json
        changed = True
    return changed
