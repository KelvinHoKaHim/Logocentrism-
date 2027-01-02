"""Signed-in users keep uploaded books across later list requests."""

from __future__ import annotations

import asyncio
import os
import tempfile
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from urllib.parse import urlparse

import jwt
from ebooklib import epub
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings, get_settings
from app.db import Base, create_db_engine, seed_starter_voices
from app.db.demo_seed import DEMO_BOOK_ID
from app.db.session import get_db_session
from app.main import create_app
from app.services.storage import LocalDiskStorageBackend
from app.tasks.pipeline import get_storage_dep


def _build_epub_bytes() -> bytes:
    book = epub.EpubBook()
    book.set_identifier("urn:uuid:persist-book")
    book.set_title("Reload Persistence Notes")
    book.set_language("en")
    chapter = epub.EpubHtml(title="Chapter 1", file_name="ch1.xhtml", lang="en")
    chapter.content = (
        "<html><body><h1>Chapter 1</h1>"
        "<p>The catalog clerk filed the signed copy before closing.</p>"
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
        return Path(path).read_bytes()
    finally:
        if os.path.exists(path):
            os.unlink(path)


def test_signed_in_book_survives_reload_and_stays_hidden_from_guests(tmp_path: Path) -> None:
    db_path = tmp_path / "persist.db"
    storage_dir = tmp_path / "storage"
    storage = LocalDiskStorageBackend(storage_dir, public_base_url="http://testserver")
    secret = "prod-test-secret-must-be-32-bytes!"
    user_id = uuid.uuid4()
    settings = Settings(
        app_env="production",
        storage_mode="local",
        local_storage_path=str(storage_dir),
        llm_mode="mock",
        tts_provider="mock",
        auto_seed_demo=True,
        supabase_jwt_secret=secret,
        supabase_url="https://example.supabase.co",
    )
    engine = create_db_engine(f"sqlite+aiosqlite:///{db_path}")
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async def _init() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with factory() as session:
            async with session.begin():
                await seed_starter_voices(session)

    asyncio.run(_init())

    app = create_app()

    async def _override_db() -> AsyncIterator[AsyncSession]:
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_storage_dep] = lambda: storage
    app.dependency_overrides[get_settings] = lambda: settings

    token = jwt.encode({"sub": str(user_id)}, secret, algorithm="HS256")
    auth = {"Authorization": f"Bearer {token}"}

    try:
        with TestClient(app) as client:
            guest_before = client.get("/v1/books")
            assert guest_before.status_code == 200
            guest_ids_before = {book["id"] for book in guest_before.json()}
            assert str(DEMO_BOOK_ID) not in guest_ids_before
            assert all(book["title"] != "Harbor Lights / 維港燈影" for book in guest_before.json())

            unauth = client.post("/v1/books/presign-upload", json={"source_format": "epub"})
            assert unauth.status_code == 401

            presign = client.post(
                "/v1/books/presign-upload",
                json={"source_format": "epub", "content_type": "application/epub+zip"},
                headers=auth,
            )
            assert presign.status_code == 200
            upload_path = urlparse(presign.json()["upload_url"]).path
            put_resp = client.put(
                upload_path,
                content=_build_epub_bytes(),
                headers={"Content-Type": "application/epub+zip"},
            )
            assert put_resp.status_code == 200

            created = client.post(
                "/v1/books",
                json={
                    "id": presign.json()["resource_id"],
                    "title": "Reload Persistence Notes",
                    "source_r2_key": presign.json()["r2_key"],
                    "source_format": "epub",
                    "mode": "nonfiction",
                    "soundscape_mode": "clean",
                    "tts_engine": "voxcpm2",
                    "primary_lang": "en",
                    "cantonese_register": "literary_yue",
                },
                headers=auth,
            )
            assert created.status_code == 201, created.text
            book_id = created.json()["id"]
            assert created.json()["user_id"] == str(user_id)

            # Simulate a page reload: list again with the same signed-in session.
            listed = client.get("/v1/books", headers=auth)
            assert listed.status_code == 200
            listed_ids = {book["id"] for book in listed.json()}
            assert book_id in listed_ids

            guest_after = client.get("/v1/books")
            assert guest_after.status_code == 200
            guest_ids_after = {book["id"] for book in guest_after.json()}
            assert book_id not in guest_ids_after
            assert str(DEMO_BOOK_ID) not in guest_ids_after
            assert all(book["title"] != "Harbor Lights / 維港燈影" for book in guest_after.json())
    finally:
        asyncio.run(engine.dispose())
