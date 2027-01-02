"""Shared listening samples stay visible without recreating Harbor Lights."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from pathlib import Path

import jwt
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings, get_settings
from app.db import Base, create_db_engine, seed_starter_voices
from app.db.demo_seed import DEMO_BOOK_ID, DEMO_CHAPTER_ID, DEMO_OWNER_USER_ID
from app.db.models import Book, Chapter
from app.db.session import get_db_session
from app.main import create_app
from app.services.storage import LocalDiskStorageBackend
from app.tasks.pipeline import get_storage_dep

SAMPLE_BOOKS = (
    {
        "id": uuid.UUID("bcfb0864-f8c3-4c2c-a5fb-a349d8ee83c0"),
        "chapter_id": uuid.UUID("8309fdd6-ec0b-4fea-aaa4-8e05b2e14f4d"),
        "title": "夜班電車 · 廣東話",
        "author": "原創",
        "primary_lang": "yue",
        "mode": "fiction",
        "settings_json": {"test_note": "original short story cantonese sample"},
    },
    {
        "id": uuid.UUID("4ee79392-52d0-4013-862c-73d868a84f5e"),
        "chapter_id": uuid.UUID("2f10bd98-82e5-48bc-a1ab-a8be4b1a60b6"),
        "title": "夜班電車 · 普通話",
        "author": "原創",
        "primary_lang": "zh",
        "mode": "fiction",
        "settings_json": {"test_note": "original short story mandarin sample"},
    },
    {
        "id": uuid.UUID("de9805b6-c435-4acd-a1bb-cc5dbe6476ef"),
        "chapter_id": uuid.UUID("3db0acaf-079a-489d-b1c5-e090b4b8cb71"),
        "title": "A Short Essay on Kant",
        "author": "Original",
        "primary_lang": "en",
        "mode": "nonfiction",
        "settings_json": {"test_note": "original kant essay english sample"},
    },
)
SAMPLE_IDS = {str(item["id"]) for item in SAMPLE_BOOKS}
SAMPLE_TITLES = {item["title"] for item in SAMPLE_BOOKS}
HARBOR_LIGHTS_TITLE = "Harbor Lights / 維港燈影"


def _sync_manifest(chapter_id: uuid.UUID) -> dict[str, object]:
    line_id = uuid.uuid4()
    return {
        "chapter_id": str(chapter_id),
        "chapter_index": 0,
        "duration_ms": 1200,
        "soundscape_mode": "clean",
        "lines": [
            {
                "line_id": str(line_id),
                "line_index": 0,
                "character_id": None,
                "speaker_name": "Narrator",
                "is_narrator": True,
                "accent_color_idx": 0,
                "style_prompt": "(calm, measured, natural)",
                "display_text": "Sample line.",
                "start_ms": 0,
                "end_ms": 1200,
            }
        ],
    }


async def _seed_samples(session: AsyncSession, storage: LocalDiskStorageBackend) -> None:
    for spec in SAMPLE_BOOKS:
        book_id = spec["id"]
        chapter_id = spec["chapter_id"]
        audio_key = f"books/{book_id}/chapters/ch_000.m4a"
        sync_key = f"books/{book_id}/chapters/ch_000_sync.json"
        storage.put_bytes(audio_key, b"fake-m4a-bytes", content_type="audio/mp4")
        storage.put_bytes(
            sync_key,
            json.dumps(_sync_manifest(chapter_id)).encode("utf-8"),
            content_type="application/json",
        )
        session.add(
            Book(
                id=book_id,
                user_id=DEMO_OWNER_USER_ID,
                title=spec["title"],
                author=spec["author"],
                source_r2_key=f"uploads/{DEMO_OWNER_USER_ID}/{book_id}/source.epub",
                source_format="epub",
                mode=spec["mode"],
                primary_lang=spec["primary_lang"],
                settings_json=spec["settings_json"],
                status="ready",
            )
        )
        session.add(
            Chapter(
                id=chapter_id,
                book_id=book_id,
                chapter_index=0,
                title=spec["title"],
                status="ready",
                audio_r2_key=audio_key,
                sync_json_r2_key=sync_key,
                duration_ms=1200,
            )
        )


async def _seed_harbor_lights(session: AsyncSession) -> None:
    session.add(
        Book(
            id=DEMO_BOOK_ID,
            user_id=DEMO_OWNER_USER_ID,
            title=HARBOR_LIGHTS_TITLE,
            author="Mei-Ling Ho",
            source_r2_key=f"uploads/{DEMO_OWNER_USER_ID}/{DEMO_BOOK_ID}/source.epub",
            source_format="epub",
            mode="fiction",
            primary_lang="yue",
            settings_json={"is_demo": True, "footnote_mode": "skip"},
            status="ready",
        )
    )
    session.add(
        Chapter(
            id=DEMO_CHAPTER_ID,
            book_id=DEMO_BOOK_ID,
            chapter_index=0,
            title="Chapter 1: Kowloon Pier (Demo)",
            status="ready",
        )
    )


def _make_app(
    tmp_path: Path,
    *,
    auto_seed_demo: bool,
    include_harbor_lights: bool = False,
):
    db_path = tmp_path / "samples.db"
    storage_dir = tmp_path / "storage"
    storage = LocalDiskStorageBackend(storage_dir, public_base_url="http://testserver")
    secret = "prod-test-secret-must-be-32-bytes!"
    settings = Settings(
        app_env="production",
        storage_mode="local",
        local_storage_path=str(storage_dir),
        llm_mode="mock",
        tts_provider="mock",
        auto_seed_demo=auto_seed_demo,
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
                await _seed_samples(session, storage)
                if include_harbor_lights:
                    await _seed_harbor_lights(session)

    asyncio.run(_init())
    app = create_app()

    async def _override_db() -> AsyncIterator[AsyncSession]:
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_storage_dep] = lambda: storage
    app.dependency_overrides[get_settings] = lambda: settings
    return app, engine, secret, storage


def _assert_sample_shelf(books: list[dict[str, object]]) -> None:
    ids = {str(book["id"]) for book in books}
    titles = {str(book["title"]) for book in books}
    assert SAMPLE_IDS.issubset(ids)
    assert SAMPLE_TITLES.issubset(titles)
    assert str(DEMO_BOOK_ID) not in ids
    assert HARBOR_LIGHTS_TITLE not in titles


def test_signed_out_and_signed_in_users_see_shared_samples(tmp_path: Path) -> None:
    app, engine, secret, _storage = _make_app(tmp_path, auto_seed_demo=False)
    user_id = uuid.uuid4()
    token = jwt.encode({"sub": str(user_id)}, secret, algorithm="HS256")
    auth = {"Authorization": f"Bearer {token}"}

    try:
        with TestClient(app) as client:
            guest_books = client.get("/v1/books")
            assert guest_books.status_code == 200
            _assert_sample_shelf(guest_books.json())

            signed_in_books = client.get("/v1/books", headers=auth)
            assert signed_in_books.status_code == 200
            _assert_sample_shelf(signed_in_books.json())

            for spec in SAMPLE_BOOKS:
                book_id = spec["id"]
                chapter_id = spec["chapter_id"]
                guest_book = client.get(f"/v1/books/{book_id}")
                assert guest_book.status_code == 200, guest_book.text
                assert guest_book.json()["title"] == spec["title"]
                signed_book = client.get(f"/v1/books/{book_id}", headers=auth)
                assert signed_book.status_code == 200, signed_book.text

                guest_pb = client.get(f"/v1/books/{book_id}/chapters/{chapter_id}/playback")
                assert guest_pb.status_code == 200, guest_pb.text
                signed_pb = client.get(
                    f"/v1/books/{book_id}/chapters/{chapter_id}/playback",
                    headers=auth,
                )
                assert signed_pb.status_code == 200, signed_pb.text
    finally:
        asyncio.run(engine.dispose())


def test_harbor_lights_is_not_listed_or_recreated_when_auto_seed_is_off(tmp_path: Path) -> None:
    app, engine, _secret, _storage = _make_app(
        tmp_path,
        auto_seed_demo=False,
        include_harbor_lights=True,
    )
    try:
        with TestClient(app) as client:
            books = client.get("/v1/books")
            assert books.status_code == 200
            _assert_sample_shelf(books.json())
            assert client.get(f"/v1/books/{DEMO_BOOK_ID}").status_code == 404
            playback = client.get(f"/v1/books/{DEMO_BOOK_ID}/chapters/{DEMO_CHAPTER_ID}/playback")
            assert playback.status_code == 404
    finally:
        asyncio.run(engine.dispose())


def test_auto_seed_demo_does_not_recreate_harbor_lights(tmp_path: Path) -> None:
    db_path = tmp_path / "no_harbor.db"
    storage_dir = tmp_path / "storage"
    storage = LocalDiskStorageBackend(storage_dir, public_base_url="http://testserver")
    settings = Settings(
        app_env="test",
        storage_mode="local",
        local_storage_path=str(storage_dir),
        llm_mode="mock",
        tts_provider="mock",
        auto_seed_demo=True,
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

    try:
        with TestClient(app) as client:
            books = client.get("/v1/books")
            assert books.status_code == 200
            titles = {book["title"] for book in books.json()}
            ids = {book["id"] for book in books.json()}
            assert HARBOR_LIGHTS_TITLE not in titles
            assert str(DEMO_BOOK_ID) not in ids
            assert client.get(f"/v1/books/{DEMO_BOOK_ID}").status_code == 404
    finally:
        asyncio.run(engine.dispose())
