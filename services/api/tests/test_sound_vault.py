"""Tests for curated Sound Vault resolver and generative SFX fallback (T3.2)."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession

from app.db import Base, create_db_engine, seed_sound_vault
from app.services.sound_vault import generate_placeholder_wav, resolve_vault_asset
from app.services.storage import LocalDiskStorageBackend


async def test_vault_cache_first_fallback_and_silence_when_disabled(tmp_path: Path) -> None:
    storage = LocalDiskStorageBackend(tmp_path / "r2")
    engine = create_db_engine("sqlite+aiosqlite:///:memory:")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with AsyncSession(engine, expire_on_commit=False) as session:
            await seed_sound_vault(session)
            await session.commit()

            hit = await resolve_vault_asset(
                session,
                asset_type="bgm",
                query="noir tension",
                storage=storage,
            )
            assert hit is not None
            assert storage.object_exists(hit.r2_wav_key)

            generated_calls: list[str] = []

            async def _gen(query: str) -> bytes:
                generated_calls.append(query)
                return generate_placeholder_wav(duration_ms=800, seed=7)

            created = await resolve_vault_asset(
                session,
                asset_type="sfx",
                query="unique uncatalogued glass smash",
                storage=storage,
                generative_fallback=_gen,
            )
            assert created is not None
            assert created.is_generated is True
            assert generated_calls == ["unique uncatalogued glass smash"]
            assert storage.object_exists(created.r2_wav_key)

            silent = await resolve_vault_asset(
                session,
                asset_type="sfx",
                query="another unknown whoosh that is not catalogued",
                storage=storage,
                generative_fallback=None,
            )
            assert silent is None
    finally:
        await engine.dispose()
