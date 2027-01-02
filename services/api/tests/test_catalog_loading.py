"""Catalog list endpoints must not re-seed storage or stall /health."""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.db import Base, create_db_engine, seed_starter_voices
from app.db.demo_seed import reset_demo_catalog_seed_cache
from app.db.session import get_db_session
from app.main import create_app
from app.services.storage import LocalDiskStorageBackend
from app.tasks.pipeline import get_storage_dep


class SlowExistsStorage(LocalDiskStorageBackend):
    """Local storage whose existence checks take long enough to expose event-loop stalls."""

    def object_exists(self, key: str) -> bool:
        time.sleep(0.05)
        return super().object_exists(key)

    def list_keys_with_prefix(self, prefix: str) -> list[str]:
        time.sleep(0.05)
        return super().list_keys_with_prefix(prefix)


async def _make_app(tmp_path: Path, storage: LocalDiskStorageBackend) -> tuple[object, object]:
    reset_demo_catalog_seed_cache()
    db_path = tmp_path / "catalog-loading.db"
    settings = Settings(
        app_env="test",
        storage_mode="local",
        local_storage_path=str(tmp_path / "storage"),
        llm_mode="mock",
        tts_provider="mock",
        auto_seed_demo=True,
        job_execution_mode="inline",
        catalog_lookup_enabled=False,
    )
    engine = create_db_engine(f"sqlite+aiosqlite:///{db_path}")
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with factory() as session:
        async with session.begin():
            await seed_starter_voices(session)

    app = create_app()

    async def _override_db() -> AsyncIterator[AsyncSession]:
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_storage_dep] = lambda: storage
    from app.config import get_settings

    app.dependency_overrides[get_settings] = lambda: settings
    return app, engine


@pytest.mark.asyncio
async def test_repeat_catalog_lists_skip_storage_reseed(tmp_path: Path) -> None:
    storage_dir = tmp_path / "storage"
    storage = LocalDiskStorageBackend(storage_dir, public_base_url="http://testserver")
    app, engine = await _make_app(tmp_path, storage)
    calls = {"exists": 0}
    original_exists = storage.object_exists

    def _count_exists(key: str) -> bool:
        calls["exists"] += 1
        return original_exists(key)

    storage.object_exists = _count_exists  # type: ignore[method-assign]

    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            first = await client.get("/v1/voices", headers={"X-User-Id": str(uuid.uuid4())})
            assert first.status_code == 200
            assert len(first.json()) == 6
            after_first = calls["exists"]
            second = await client.get("/v1/books")
            third = await client.get("/v1/voices", headers={"X-User-Id": str(uuid.uuid4())})
            assert second.status_code == 200
            assert third.status_code == 200
            # Later catalog reads may still check sample/cover keys, but they must not
            # repeat the Sound Vault seed sweep from the first request.
            assert calls["exists"] < after_first * 2
    finally:
        await engine.dispose()
        reset_demo_catalog_seed_cache()


@pytest.mark.asyncio
async def test_health_responds_while_catalog_storage_is_slow(tmp_path: Path) -> None:
    storage_dir = tmp_path / "storage"
    storage = SlowExistsStorage(storage_dir, public_base_url="http://testserver")
    app, engine = await _make_app(tmp_path, storage)
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            catalog_task = asyncio.create_task(client.get("/v1/voices"))
            await asyncio.sleep(0.02)
            started = time.perf_counter()
            health = await client.get("/health")
            elapsed = time.perf_counter() - started
            voices = await catalog_task
            assert health.status_code == 200
            assert voices.status_code == 200
            assert elapsed < 0.4
    finally:
        await engine.dispose()
        reset_demo_catalog_seed_cache()


def test_hashed_web_assets_are_cached_and_html_is_not(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dist = tmp_path / "dist"
    static_dir = dist / "_expo" / "static" / "js" / "web"
    static_dir.mkdir(parents=True)
    (dist / "index.html").write_text(
        "<html><head></head><body>"
        '<script src="/_expo/static/js/web/entry-abc.js" defer></script>'
        "</body></html>",
        encoding="utf-8",
    )
    (static_dir / "entry-abc.js").write_text("console.log('studio')", encoding="utf-8")
    monkeypatch.setenv("WEB_DIST_PATH", str(dist))
    from fastapi.testclient import TestClient

    from app.config import get_settings

    get_settings.cache_clear()
    try:
        client = TestClient(create_app())
        html = client.get("/")
        assert html.status_code == 200
        assert html.headers["cache-control"] == "no-cache"
        assert 'rel="preload"' in html.text
        asset = client.get("/_expo/static/js/web/entry-abc.js")
        assert asset.status_code == 200
        assert "immutable" in asset.headers["cache-control"]
    finally:
        get_settings.cache_clear()
