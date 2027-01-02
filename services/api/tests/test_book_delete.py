"""Owner-only book deletion with sample protection."""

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
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings, get_settings
from app.db import Base, create_db_engine, seed_starter_voices
from app.db.demo_seed import DEMO_OWNER_USER_ID
from app.db.models import Book, Chapter, Job
from app.db.session import get_db_session
from app.main import create_app
from app.services.book_delete import can_delete_book, is_protected_sample_book
from app.services.storage import LocalDiskStorageBackend, upload_source_key
from app.tasks.pipeline import get_storage_dep

SAMPLE_ID = uuid.UUID("bcfb0864-f8c3-4c2c-a5fb-a349d8ee83c0")
SAMPLE_TITLE = "夜班電車 · 廣東話"


def _build_epub_bytes(title: str = "Disposable Notes") -> bytes:
    book = epub.EpubBook()
    book.set_identifier(f"urn:uuid:{uuid.uuid4()}")
    book.set_title(title)
    book.set_language("en")
    chapter = epub.EpubHtml(title="Chapter 1", file_name="ch1.xhtml", lang="en")
    chapter.content = (
        "<html><body><h1>Chapter 1</h1>"
        "<p>The clerk boxed the spare copies before locking the shop.</p>"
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


def _auth_header(user_id: uuid.UUID, secret: str) -> dict[str, str]:
    token = jwt.encode({"sub": str(user_id)}, secret, algorithm="HS256")
    return {"Authorization": f"Bearer {token}"}


def _make_app(tmp_path: Path):
    db_path = tmp_path / "delete.db"
    storage_dir = tmp_path / "storage"
    storage = LocalDiskStorageBackend(storage_dir, public_base_url="http://testserver")
    secret = "prod-test-secret-must-be-32-bytes!"
    settings = Settings(
        app_env="production",
        storage_mode="local",
        local_storage_path=str(storage_dir),
        llm_mode="mock",
        tts_provider="mock",
        auto_seed_demo=False,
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
    return app, engine, factory, storage, secret


def _create_owned_book(
    client: TestClient,
    auth: dict[str, str],
    *,
    title: str = "Disposable Notes",
) -> dict[str, object]:
    presign = client.post(
        "/v1/books/presign-upload",
        json={"source_format": "epub", "content_type": "application/epub+zip"},
        headers=auth,
    )
    assert presign.status_code == 200, presign.text
    upload_path = urlparse(presign.json()["upload_url"]).path
    put_resp = client.put(
        upload_path,
        content=_build_epub_bytes(title),
        headers={"Content-Type": "application/epub+zip"},
    )
    assert put_resp.status_code == 200
    created = client.post(
        "/v1/books",
        json={
            "id": presign.json()["resource_id"],
            "title": title,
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
    return created.json()


def test_protected_samples_are_not_deletable() -> None:
    sample = Book(
        id=SAMPLE_ID,
        user_id=DEMO_OWNER_USER_ID,
        title=SAMPLE_TITLE,
        source_r2_key="uploads/demo/source.epub",
        source_format="epub",
        mode="fiction",
        primary_lang="yue",
        status="ready",
    )
    owned = Book(
        id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        title="Owned Notes",
        source_r2_key="uploads/user/source.epub",
        source_format="epub",
        mode="nonfiction",
        primary_lang="en",
        status="ready",
    )
    assert is_protected_sample_book(sample) is True
    assert can_delete_book(sample, DEMO_OWNER_USER_ID) is False
    assert can_delete_book(owned, owned.user_id) is True
    assert can_delete_book(owned, uuid.uuid4()) is False


def test_owner_delete_removes_book_records_and_files(tmp_path: Path) -> None:
    app, engine, factory, storage, secret = _make_app(tmp_path)
    owner_id = uuid.uuid4()
    auth = _auth_header(owner_id, secret)

    try:
        with TestClient(app) as client:
            created = _create_owned_book(client, auth)
            book_id = uuid.UUID(str(created["id"]))
            assert created["can_delete"] is True

            source_key = str(created["source_r2_key"])
            extra_key = f"books/{book_id}/chapters/ch_000.m4a"
            storage.put_bytes(extra_key, b"fake-m4a", content_type="audio/mp4")
            assert storage.object_exists(source_key)
            assert storage.object_exists(extra_key)

            listed = client.get("/v1/books", headers=auth)
            assert any(book["id"] == str(book_id) for book in listed.json())

            deleted = client.delete(f"/v1/books/{book_id}", headers=auth)
            assert deleted.status_code == 200, deleted.text
            assert deleted.json() == {"id": str(book_id), "deleted": True}

            missing = client.get(f"/v1/books/{book_id}", headers=auth)
            assert missing.status_code == 404

            listed_after = client.get("/v1/books", headers=auth)
            assert all(book["id"] != str(book_id) for book in listed_after.json())
            assert storage.object_exists(source_key) is False
            assert storage.object_exists(extra_key) is False

        async def _assert_records_gone() -> None:
            async with factory() as session:
                book = await session.get(Book, book_id)
                chapters = (
                    await session.execute(select(Chapter).where(Chapter.book_id == book_id))
                ).scalars().all()
                jobs = (
                    await session.execute(select(Job).where(Job.target_id == book_id))
                ).scalars().all()
                assert book is None
                assert chapters == []
                assert jobs == []

        asyncio.run(_assert_records_gone())
    finally:
        asyncio.run(engine.dispose())


def test_other_account_and_samples_cannot_be_deleted(tmp_path: Path) -> None:
    app, engine, factory, storage, secret = _make_app(tmp_path)
    owner_id = uuid.uuid4()
    other_id = uuid.uuid4()
    owner_auth = _auth_header(owner_id, secret)
    other_auth = _auth_header(other_id, secret)

    async def _seed_sample() -> None:
        async with factory() as session:
            async with session.begin():
                session.add(
                    Book(
                        id=SAMPLE_ID,
                        user_id=DEMO_OWNER_USER_ID,
                        title=SAMPLE_TITLE,
                        author="原創",
                        source_r2_key=upload_source_key(DEMO_OWNER_USER_ID, SAMPLE_ID, "epub"),
                        source_format="epub",
                        mode="fiction",
                        primary_lang="yue",
                        settings_json={"test_note": "sample"},
                        status="ready",
                    )
                )
                session.add(
                    Chapter(
                        id=uuid.UUID("8309fdd6-ec0b-4fea-aaa4-8e05b2e14f4d"),
                        book_id=SAMPLE_ID,
                        chapter_index=0,
                        title=SAMPLE_TITLE,
                        status="ready",
                    )
                )

    asyncio.run(_seed_sample())
    sample_source = upload_source_key(DEMO_OWNER_USER_ID, SAMPLE_ID, "epub")
    storage.put_bytes(sample_source, b"sample-epub", content_type="application/epub+zip")

    try:
        with TestClient(app) as client:
            created = _create_owned_book(client, owner_auth, title="Keep This Book")
            book_id = created["id"]

            stolen = client.delete(f"/v1/books/{book_id}", headers=other_auth)
            assert stolen.status_code == 403
            still_there = client.get(f"/v1/books/{book_id}", headers=owner_auth)
            assert still_there.status_code == 200
            assert still_there.json()["title"] == "Keep This Book"

            guest = client.delete(f"/v1/books/{book_id}")
            assert guest.status_code == 401

            sample_view = client.get(f"/v1/books/{SAMPLE_ID}", headers=other_auth)
            assert sample_view.status_code == 200
            assert sample_view.json()["can_delete"] is False

            sample_delete = client.delete(f"/v1/books/{SAMPLE_ID}", headers=other_auth)
            assert sample_delete.status_code == 403
            demo_owner_delete = client.delete(
                f"/v1/books/{SAMPLE_ID}",
                headers=_auth_header(DEMO_OWNER_USER_ID, secret),
            )
            assert demo_owner_delete.status_code == 403
            assert storage.object_exists(sample_source) is True
            remaining = client.get(f"/v1/books/{SAMPLE_ID}", headers=other_auth)
            assert remaining.status_code == 200
    finally:
        asyncio.run(engine.dispose())
