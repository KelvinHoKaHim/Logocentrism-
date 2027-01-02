"""Per-user listening position persistence."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from pathlib import Path

import jwt
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings, get_settings
from app.db import Base, create_db_engine
from app.db.models import Book, Chapter
from app.db.session import get_db_session
from app.main import create_app
from app.services.listening_progress import chapter_is_complete
from app.services.storage import LocalDiskStorageBackend
from app.tasks.pipeline import get_storage_dep

OWNER_ID = uuid.UUID("00000000-0000-4000-8000-0000000000aa")
OTHER_ID = uuid.UUID("00000000-0000-4000-8000-0000000000bb")
BOOK_ID = uuid.UUID("00000000-0000-4000-8000-00000000b001")
CHAPTER_ONE_ID = uuid.UUID("00000000-0000-4000-8000-00000000c001")
CHAPTER_TWO_ID = uuid.UUID("00000000-0000-4000-8000-00000000c002")


def _auth_header(user_id: uuid.UUID, secret: str) -> dict[str, str]:
    token = jwt.encode({"sub": str(user_id)}, secret, algorithm="HS256")
    return {"Authorization": f"Bearer {token}"}


def _make_app(tmp_path: Path):
    db_path = tmp_path / "listening.db"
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
                session.add(
                    Book(
                        id=BOOK_ID,
                        user_id=OWNER_ID,
                        title="Night Train Notes",
                        source_r2_key="uploads/owner/book/source.epub",
                        source_format="epub",
                        mode="fiction",
                        soundscape_mode="clean",
                        tts_engine="voxcpm2",
                        primary_lang="en",
                        status="ready",
                    )
                )
                session.add_all(
                    [
                        Chapter(
                            id=CHAPTER_ONE_ID,
                            book_id=BOOK_ID,
                            chapter_index=0,
                            title="Chapter 1",
                            status="ready",
                            duration_ms=100_000,
                        ),
                        Chapter(
                            id=CHAPTER_TWO_ID,
                            book_id=BOOK_ID,
                            chapter_index=1,
                            title="Chapter 2",
                            status="ready",
                            duration_ms=80_000,
                        ),
                    ]
                )

    asyncio.run(_init())
    app = create_app()

    async def _override_db() -> AsyncIterator[AsyncSession]:
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_storage_dep] = lambda: storage
    app.dependency_overrides[get_settings] = lambda: settings
    return app, secret


def test_chapter_complete_near_end() -> None:
    assert chapter_is_complete(98_600, 100_000, False) is True
    assert chapter_is_complete(40_000, 100_000, False) is False
    assert chapter_is_complete(0, 100_000, True) is True


def test_listening_progress_round_trip_and_resume_pointer(tmp_path: Path) -> None:
    app, secret = _make_app(tmp_path)
    owner = _auth_header(OWNER_ID, secret)
    other = _auth_header(OTHER_ID, secret)

    with TestClient(app) as client:
        empty = client.get("/v1/listening/progress", headers=owner)
        assert empty.status_code == 200, empty.text
        assert empty.json()["last"] is None
        assert empty.json()["chapters"] == []

        saved = client.put(
            "/v1/listening/progress",
            headers=owner,
            json={
                "book_id": str(BOOK_ID),
                "chapter_id": str(CHAPTER_ONE_ID),
                "chapter_index": 0,
                "position_ms": 42_000,
                "duration_ms": 100_000,
            },
        )
        assert saved.status_code == 200, saved.text
        body = saved.json()
        assert body["last"]["chapter_id"] == str(CHAPTER_ONE_ID)
        assert body["last"]["position_ms"] == 42_000
        assert body["last"]["furthest_ms"] == 42_000
        assert body["last"]["completed"] is False

        later = client.put(
            "/v1/listening/progress",
            headers=owner,
            json={
                "book_id": str(BOOK_ID),
                "chapter_id": str(CHAPTER_TWO_ID),
                "chapter_index": 1,
                "position_ms": 12_500,
                "duration_ms": 80_000,
            },
        )
        assert later.status_code == 200, later.text
        assert later.json()["last"]["chapter_id"] == str(CHAPTER_TWO_ID)
        assert later.json()["last"]["position_ms"] == 12_500

        rewind = client.put(
            "/v1/listening/progress",
            headers=owner,
            json={
                "book_id": str(BOOK_ID),
                "chapter_id": str(CHAPTER_ONE_ID),
                "chapter_index": 0,
                "position_ms": 10_000,
                "duration_ms": 100_000,
            },
        )
        assert rewind.status_code == 200, rewind.text
        chapter_one = next(
            item
            for item in rewind.json()["chapters"]
            if item["chapter_id"] == str(CHAPTER_ONE_ID)
        )
        assert chapter_one["position_ms"] == 10_000
        assert chapter_one["furthest_ms"] == 42_000

        finished = client.put(
            "/v1/listening/progress",
            headers=owner,
            json={
                "book_id": str(BOOK_ID),
                "chapter_id": str(CHAPTER_TWO_ID),
                "chapter_index": 1,
                "position_ms": 80_000,
                "duration_ms": 80_000,
                "completed": True,
            },
        )
        assert finished.status_code == 200, finished.text
        chapter_two = next(
            item
            for item in finished.json()["chapters"]
            if item["chapter_id"] == str(CHAPTER_TWO_ID)
        )
        assert chapter_two["completed"] is True

        book_progress = client.get(f"/v1/books/{BOOK_ID}/listening", headers=owner)
        assert book_progress.status_code == 200, book_progress.text
        assert book_progress.json()["last"]["chapter_id"] == str(CHAPTER_TWO_ID)

        stranger = client.get("/v1/listening/progress", headers=other)
        assert stranger.status_code == 200
        assert stranger.json()["chapters"] == []

        forbidden = client.put(
            "/v1/listening/progress",
            headers=other,
            json={
                "book_id": str(BOOK_ID),
                "chapter_id": str(CHAPTER_ONE_ID),
                "chapter_index": 0,
                "position_ms": 1_000,
                "duration_ms": 100_000,
            },
        )
        assert forbidden.status_code == 403
