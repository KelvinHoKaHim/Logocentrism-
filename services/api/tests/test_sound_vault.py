"""Tests for curated Sound Vault resolver and generative SFX fallback (T3.2)."""

from __future__ import annotations

import io
from pathlib import Path

import numpy as np
import soundfile as sf
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import Base, create_db_engine, seed_sound_vault
from app.db.seed import placeholder_sound_vault_wav, refresh_underscore_bgm_wavs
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
                query="xylophone glissando unused cue",
                storage=storage,
                generative_fallback=_gen,
            )
            assert created is not None
            assert created.is_generated is True
            assert generated_calls == ["xylophone glissando unused cue"]
            assert storage.object_exists(created.r2_wav_key)

            silent = await resolve_vault_asset(
                session,
                asset_type="sfx",
                query="another unknown whoosh that is not catalogued",
                storage=storage,
                generative_fallback=None,
            )
            assert silent is None

            missing_ambience = await resolve_vault_asset(
                session,
                asset_type="ambience",
                query="street_traffic",
                storage=storage,
            )
            assert missing_ambience is None
            assert storage.object_exists("sound_vault/ambience/street_traffic.wav") is False
    finally:
        await engine.dispose()


def _onset_rate(pcm: np.ndarray, sample_rate: int) -> float:
    hop = max(1, sample_rate // 50)
    env = np.array(
        [float(np.sqrt(np.mean(np.square(pcm[i : i + hop])))) for i in range(0, pcm.size, hop)]
    )
    if env.size < 3:
        return 0.0
    delta = np.diff(env)
    thresh = float(np.median(delta) + 2.5 * np.std(delta))
    onsets = int(np.sum(delta > max(thresh, 1e-4)))
    duration = pcm.size / sample_rate
    return onsets / max(duration, 1e-6)


def test_catalog_bgm_is_ambient_underscore_without_a_beat() -> None:
    wav = placeholder_sound_vault_wav("bgm", 4000, seed=1000)
    pcm, sr = sf.read(io.BytesIO(wav), dtype="float32")
    assert pcm.size > sr
    # RPG/game cues pulse; audio-drama underscore should not.
    assert _onset_rate(np.asarray(pcm), int(sr)) < 3.0
    spectrum = np.abs(np.fft.rfft(pcm.astype(np.float64)))
    freqs = np.fft.rfftfreq(pcm.size, d=1.0 / sr)
    # Energy should not collapse into a single low sine like the old placeholder.
    band = spectrum[(freqs >= 80.0) & (freqs <= 1200.0)]
    peakiness = float(band.max()) / (float(np.median(band)) + 1e-9)
    assert peakiness < 400.0
    mid = spectrum[(freqs >= 300.0) & (freqs <= 2500.0)]
    assert float(np.mean(mid)) > 0.15 * float(np.mean(band))


def test_refresh_underscore_replaces_catalog_bgm_once(tmp_path) -> None:  # type: ignore[no-untyped-def]
    storage = LocalDiskStorageBackend(tmp_path / "r2")
    storage.put_bytes("sound_vault/bgm/noir_tension.wav", b"RPG-LOOP", content_type="audio/wav")
    first = refresh_underscore_bgm_wavs(storage)
    assert first >= 1
    replaced = storage.get_bytes("sound_vault/bgm/noir_tension.wav")
    assert replaced != b"RPG-LOOP"
    second = refresh_underscore_bgm_wavs(storage)
    assert second == 0
    assert storage.get_bytes("sound_vault/bgm/noir_tension.wav") == replaced
