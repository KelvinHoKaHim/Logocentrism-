"""Offline unit tests for starter_pack export, human import, and neural bootstrapper."""

from __future__ import annotations

import io
import json
import math
from pathlib import Path

import numpy as np
import soundfile as sf
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db import Base, Voice, create_db_engine
from app.db.demo_seed import DEMO_CHAPTER_ID
from app.db.models import Chapter
from app.services.starter_pack import (
    STARTER_EDGE_VOICE_MAP,
    bootstrap_neural_starter_voices_and_demo,
    export_starter_recording_script,
    import_starter_voices_from_dir,
)
from app.services.storage import LocalDiskStorageBackend


def _make_sine_wav(duration_s: float = 1.2, freq_hz: float = 260.0, sr: int = 24000) -> bytes:
    t = np.linspace(0.0, duration_s, int(sr * duration_s), endpoint=False, dtype=np.float32)
    samples = 0.25 * np.sin(2.0 * math.pi * freq_hz * t).astype(np.float32)
    buf = io.BytesIO()
    sf.write(buf, samples, sr, format="WAV", subtype="PCM_16")
    return buf.getvalue()


def test_export_starter_recording_script(tmp_path: Path) -> None:
    out_md = tmp_path / "STARTER_VOICES.md"
    result = export_starter_recording_script(out_md)
    assert result["voice_count"] == 6
    assert result["clip_count"] == 23
    assert out_md.is_file()
    json_path = Path(result["json_path"])
    assert json_path.is_file()
    manifest = json.loads(json_path.read_text(encoding="utf-8"))
    assert manifest["clip_count"] == 23
    assert len(manifest["clips"]) == 23


async def test_import_starter_voices_from_dir(tmp_path: Path) -> None:
    storage = LocalDiskStorageBackend(tmp_path / "storage")
    source_dir = tmp_path / "recorded"
    arthur_id = "00000000-0000-4000-8000-000000000101"
    (source_dir / arthur_id / "weights").mkdir(parents=True, exist_ok=True)
    (source_dir / arthur_id / "neutral.wav").write_bytes(_make_sine_wav(1.5, 220.0))
    (source_dir / arthur_id / "neutral.txt").write_text(
        "Updated neutral reference.",
        encoding="utf-8",
    )
    (source_dir / arthur_id / "weights" / "gpt.ckpt").write_bytes(b"real-gpt-ckpt")
    (source_dir / arthur_id / "weights" / "sovits.pth").write_bytes(b"real-sovits-pth")

    engine = create_db_engine("sqlite+aiosqlite:///:memory:")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with AsyncSession(engine, expire_on_commit=False) as session:
            async with session.begin():
                summary = await import_starter_voices_from_dir(
                    session,
                    source_dir=source_dir,
                    storage=storage,
                )
            assert summary["imported_clips"] == 1
            assert summary["imported_weights"] == 2
            assert storage.object_exists(f"voices/{arthur_id}/emotions/neutral.wav")
            assert storage.get_bytes(f"voices/{arthur_id}/weights/gpt.ckpt") == b"real-gpt-ckpt"
            voices = list((await session.execute(select(Voice))).scalars())
            assert len(voices) == 6
    finally:
        await engine.dispose()


async def test_bootstrap_neural_starter_voices_and_demo(tmp_path: Path) -> None:
    storage = LocalDiskStorageBackend(tmp_path / "storage")
    settings = Settings(
        storage_mode="local",
        local_storage_path=str(tmp_path / "storage"),
        tts_provider="mock",
    )
    calls: list[tuple[str, str, float]] = []

    async def _fake_synth(text: str, voice_name: str, speed_factor: float) -> bytes:
        calls.append((text, voice_name, speed_factor))
        return _make_sine_wav(0.9, 310.0)

    engine = create_db_engine("sqlite+aiosqlite:///:memory:")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with AsyncSession(engine, expire_on_commit=False) as session:
            async with session.begin():
                summary = await bootstrap_neural_starter_voices_and_demo(
                    session,
                    storage=storage,
                    settings=settings,
                    rerender_demo=True,
                    synthesizer=_fake_synth,
                )
            assert summary["voice_count"] == 6
            assert summary["clips_synthesized"] == 23
            assert summary["demo_lines_rendered"] == 10
            assert summary["demo_duration_ms"] is not None
            # Exactly 23 reference clips + 10 demo chapter lines (no double-synthesis).
            assert len(calls) == 33
            used_voices = {v for _, v, _ in calls}
            assert used_voices.issubset(set(STARTER_EDGE_VOICE_MAP.values()))

            chapter = await session.get(Chapter, DEMO_CHAPTER_ID)
            assert chapter is not None
            assert chapter.audio_r2_key is not None
            assert storage.object_exists(chapter.audio_r2_key)
    finally:
        await engine.dispose()
