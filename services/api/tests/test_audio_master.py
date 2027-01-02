"""Tests for EBU R128 normalization, zero-drift re-stitching, and M4B export (T3.2)."""

from __future__ import annotations

import io
import json
import subprocess
import uuid
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
from mutagen.mp4 import MP4
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.db import Base, Book, Chapter, Character, ScriptLine, create_db_engine
from app.db.seed import seed_starter_voices
from app.services.audio_master import (
    BGM_DUCK_DB,
    MASTER_SAMPLE_RATE,
    StitchLineInput,
    export_m4b,
    generate_room_tone_samples,
    master_chapter_audio,
    mix_chapter_pcm,
    normalize_wav_ebu_r128,
    re_stitch_chapter,
)
from app.services.chapter_mix import MIX_BATCH_LINE_COUNT
from app.services.sound_vault import generate_placeholder_wav
from app.services.storage import LocalDiskStorageBackend, chapter_mix_batch_prefix
from app.services.tts import MockTTSProvider, VoiceConfig
from app.tasks.pipeline import run_chapter_render_job

# Valid 1x1 JPEG bytes for cover art embedding check
_TINY_JPEG = (
    b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    b"\xff\xdb\x00C\x00\x03\x02\x02\x03\x02\x02\x03\x03\x03\x03\x04\x03\x03\x04"
    b"\x05\x08\x05\x05\x04\x04\x05\n\x07\x07\x06\x08\x0c\n\x0c\x0c\x0b\n\x0b"
    b"\x0b\r\x0e\x12\x10\r\x0e\x11\x0e\x0b\x0b\x10\x16\x10\x11\x13\x14\x15\x15"
    b"\x15\x0c\x0f\x17\x18\x16\x14\x18\x12\x14\x15\x14\xff\xc0\x00\x0b\x08\x00"
    b"\x01\x00\x01\x01\x01\x11\x00\xff\xc4\x00\x14\x00\x01\x00\x00\x00\x00\x00"
    b"\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x09\xff\xc4\x00\x14\x10\x01\x00"
    b"\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\xff\xda\x00"
    b"\x08\x01\x01\x00\x00?\x00\xd2\xcf \xff\xd9"
)


def test_room_tone_is_subtle_nonzero_noise() -> None:
    tone = generate_room_tone_samples(500, sample_rate=32_000, level_dbfs=-65.0, seed=1)
    assert tone.size == 16_000
    assert float((tone**2).mean()) > 0.0
    assert float(abs(tone).max()) < 0.01


def _pcm_to_wav(pcm: np.ndarray, sample_rate: int = MASTER_SAMPLE_RATE) -> bytes:
    buf = io.BytesIO()
    sf.write(buf, np.asarray(pcm, dtype=np.float32), sample_rate, format="WAV")
    return buf.getvalue()


def _rms(pcm: np.ndarray) -> float:
    return float(np.sqrt(np.mean(np.square(pcm, dtype=np.float64))))


def _corr(left: np.ndarray, right: np.ndarray) -> float:
    a = left.astype(np.float64) - float(left.mean())
    b = right.astype(np.float64) - float(right.mean())
    denom = float(np.linalg.norm(a) * np.linalg.norm(b))
    if denom <= 1e-12:
        return 0.0
    return float(np.dot(a, b) / denom)


def _tone_wav(*, seconds: float, hz: float, amp: float = 0.35) -> bytes:
    n = int(seconds * MASTER_SAMPLE_RATE)
    t = np.arange(n, dtype=np.float64) / MASTER_SAMPLE_RATE
    return _pcm_to_wav((amp * np.sin(2.0 * np.pi * hz * t)).astype(np.float32))


def _unique_bed_wav(*, seconds: float = 12.0, seed: int = 7) -> tuple[bytes, np.ndarray]:
    rng = np.random.default_rng(seed)
    pcm = rng.standard_normal(int(seconds * MASTER_SAMPLE_RATE)).astype(np.float32) * 0.4
    return _pcm_to_wav(pcm), pcm


def test_audio_drama_bed_is_continuous_and_audible_under_speech() -> None:
    bgm_bytes, bgm_src = _unique_bed_wav()
    voice_a = _tone_wav(seconds=1.2, hz=220.0, amp=0.4)
    voice_b = _tone_wav(seconds=1.1, hz=330.0, amp=0.4)
    lines = [
        StitchLineInput(
            line_id=uuid.uuid4(),
            line_index=0,
            display_text="First spoken line.",
            pause_after_ms=400,
            wav_bytes=voice_a,
            scene_bgm_mood="noir_tension",
            bgm_wav_bytes=bgm_bytes,
        ),
        StitchLineInput(
            line_id=uuid.uuid4(),
            line_index=1,
            display_text="Second spoken line continues.",
            pause_after_ms=400,
            wav_bytes=voice_b,
            scene_bgm_mood="noir_tension",
            bgm_wav_bytes=bgm_bytes,
        ),
    ]
    mixed, manifest, bgm_stem = mix_chapter_pcm(
        chapter_id=uuid.uuid4(),
        chapter_index=0,
        lines=lines,
        soundscape_mode="audio_drama",
    )
    assert bgm_stem is not None
    assert mixed.size == bgm_stem.size
    assert len(manifest.lines) == 2

    sr = MASTER_SAMPLE_RATE
    line1_start = round(manifest.lines[1].start_ms * sr / 1000)
    window = 2048
    interior = line1_start + int(0.2 * sr)
    bed_win = bgm_stem[interior : interior + window]
    continued = bgm_src[interior : interior + window]
    restarted = bgm_src[:window]
    assert _corr(bed_win, continued) > 0.95
    assert _corr(bed_win, restarted) < 0.35

    speaking = np.zeros(mixed.size, dtype=bool)
    for line in manifest.lines:
        start = round(line.start_ms * sr / 1000)
        end = round(line.end_ms * sr / 1000)
        # Skip envelope edges so pause swell / 80ms smoothing do not bias RMS.
        pad = int(0.12 * sr)
        speaking[start + pad : max(start + pad, end - pad)] = True
    voice = mixed - bgm_stem
    rel_db = 20.0 * np.log10(_rms(bgm_stem[speaking]) / (_rms(voice[speaking]) + 1e-12))
    assert -28.0 <= rel_db <= -20.0, f"bed vs voice during speech was {rel_db:.1f} dB"
    assert abs(rel_db - BGM_DUCK_DB) <= 3.0

    # Compare a mid-pause window after line 0 with a mid-speech window.
    pause_start = round(manifest.lines[0].end_ms * sr / 1000) + int(0.08 * sr)
    pause_end = line1_start - int(0.08 * sr)
    assert pause_end > pause_start + 64
    pause_rms = _rms(bgm_stem[pause_start:pause_end])
    speech_rms = _rms(bgm_stem[speaking])
    assert pause_rms > speech_rms * 1.2


async def test_re_stitch_shifts_downstream_timestamps_by_exact_delta_and_exports_m4b(
    tmp_path: Path,
) -> None:
    storage = LocalDiskStorageBackend(tmp_path / "r2")
    tts = MockTTSProvider()
    voice = VoiceConfig(voice_id=uuid.uuid4(), name="Test Narrator")

    engine = create_db_engine("sqlite+aiosqlite:///:memory:")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        async with AsyncSession(engine, expire_on_commit=False) as session:
            user_id = uuid.uuid4()
            cover_key = f"uploads/{user_id}/book/cover.jpg"
            storage.put_bytes(cover_key, _TINY_JPEG, content_type="image/jpeg")

            book = Book(
                user_id=user_id,
                title="Mastering Verification",
                author="QA Author",
                cover_r2_key=cover_key,
                source_r2_key=f"uploads/{user_id}/book/source.epub",
                source_format="epub",
                mode="fiction",
                primary_lang="en",
            )
            session.add(book)
            await session.flush()

            narrator = Character(
                book_id=book.id,
                canonical_name="Narrator",
                is_narrator=True,
                line_count=3,
            )
            lead = Character(
                book_id=book.id,
                canonical_name="Julian Vance",
                is_narrator=False,
                line_count=1,
            )
            ch0 = Chapter(book_id=book.id, chapter_index=0, title="Chapter 1")
            session.add_all([narrator, lead, ch0])
            await session.flush()

            texts = [
                ("Line zero opening.", narrator),
                ("Line one short.", lead),
                ("Line two continues smoothly.", narrator),
                ("Line three closes the scene.", narrator),
            ]
            script_lines: list[ScriptLine] = []
            for idx, (text, char) in enumerate(texts):
                clip = await tts.synthesize_cached(
                    text, "en", voice, "(calm, measured, natural)", storage
                )
                sl = ScriptLine(
                    chapter_id=ch0.id,
                    line_index=idx,
                    display_text=text,
                    spoken_text=text,
                    lang_hint="en",
                    character_id=char.id,
                    style_prompt="(calm, measured, natural)",
                    pause_after_ms=300,
                    clip_hash=clip.clip_hash,
                    clip_r2_key=clip.r2_key,
                )
                session.add(sl)
                script_lines.append(sl)
            await session.commit()

            # Initial stitch
            manifest_before = await re_stitch_chapter(session, ch0.id, storage)
            await session.commit()
            assert len(manifest_before.lines) == 4
            assert manifest_before.lines[0].accent_color_idx == 0
            assert manifest_before.lines[1].accent_color_idx == 1

            # Verify .m4a uses AAC codec via ffprobe
            m4a_path = tmp_path / "ch0.m4a"
            m4a_path.write_bytes(storage.get_bytes(ch0.audio_r2_key or ""))
            probe = subprocess.run(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-select_streams",
                    "a:0",
                    "-show_entries",
                    "stream=codec_name",
                    "-of",
                    "default=nw=1:nk=1",
                    str(m4a_path),
                ],
                capture_output=True,
                text=True,
                check=True,
            )
            assert probe.stdout.strip() == "aac"

            # Verify sync manifest JSON written to storage
            sync_json = json.loads(storage.get_bytes(ch0.sync_json_r2_key or "").decode("utf-8"))
            assert sync_json["duration_ms"] == manifest_before.duration_ms

            # Replace line #2 (line_index=1) with a longer synthesized WAV
            old_line1_ms = manifest_before.lines[1].end_ms - manifest_before.lines[1].start_ms
            longer_text = (
                "Line one is now substantially longer so every downstream timestamp shifts cleanly."
            )
            longer_clip = await tts.synthesize_cached(
                longer_text, "en", voice, "(calm, measured, natural)", storage
            )
            new_norm = normalize_wav_ebu_r128(longer_clip.wav_bytes)
            new_line1_ms = round(new_norm.size * 1000 / 32_000)
            expected_delta_ms = new_line1_ms - old_line1_ms
            assert expected_delta_ms > 1000

            script_lines[1].display_text = longer_text
            script_lines[1].spoken_text = longer_text
            script_lines[1].clip_hash = longer_clip.clip_hash
            script_lines[1].clip_r2_key = longer_clip.r2_key
            await session.commit()

            manifest_after = await re_stitch_chapter(session, ch0.id, storage)
            await session.commit()

            # Line 0 untouched; lines 2 and 3 shifted by EXACT millisecond delta
            assert manifest_after.lines[0].start_ms == manifest_before.lines[0].start_ms
            assert manifest_after.lines[0].end_ms == manifest_before.lines[0].end_ms
            for idx in (2, 3):
                assert (
                    manifest_after.lines[idx].start_ms - manifest_before.lines[idx].start_ms
                    == expected_delta_ms
                )
                assert (
                    manifest_after.lines[idx].end_ms - manifest_before.lines[idx].end_ms
                    == expected_delta_ms
                )
            assert manifest_after.duration_ms - manifest_before.duration_ms == expected_delta_ms

            # Export chapterized M4B with cover art
            m4b_key = await export_m4b(session, book.id, storage)
            await session.commit()
            assert m4b_key == f"books/{book.id}/export/book.m4b"
            m4b_path = tmp_path / "exported.m4b"
            m4b_path.write_bytes(storage.get_bytes(m4b_key))

            tags = MP4(str(m4b_path))
            assert tags["\xa9nam"] == ["Mastering Verification"]
            assert tags["\xa9ART"] == ["QA Author"]
            assert "covr" in tags and len(tags["covr"]) == 1

            # Verify chapter marker exists in M4B via ffprobe
            ch_probe = subprocess.run(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-show_chapters",
                    "-of",
                    "json",
                    str(m4b_path),
                ],
                capture_output=True,
                text=True,
                check=True,
            )
            ch_data = json.loads(ch_probe.stdout)
            assert len(ch_data["chapters"]) == 1
            assert ch_data["chapters"][0]["tags"]["title"] == "Chapter 1"
    finally:
        await engine.dispose()


def _pcm_wav_bytes(duration_s: float = 0.4, sample_rate: int = 32_000) -> bytes:
    n = max(1, round(duration_s * sample_rate))
    t = np.linspace(0.0, duration_s, n, endpoint=False)
    pcm = (0.2 * np.sin(2.0 * np.pi * 180.0 * t)).astype(np.float32)
    buf = io.BytesIO()
    sf.write(buf, pcm, sample_rate, format="WAV", subtype="PCM_16")
    return buf.getvalue()


class _CountingStorage(LocalDiskStorageBackend):
    def __init__(self, base_dir: Path) -> None:
        super().__init__(base_dir)
        self.get_keys: list[str] = []

    def get_bytes(self, key: str) -> bytes:
        self.get_keys.append(key)
        return super().get_bytes(key)


async def test_re_stitch_loads_repeated_scene_assets_once(tmp_path: Path) -> None:
    storage = _CountingStorage(tmp_path / "r2")
    tts = MockTTSProvider()
    voice = VoiceConfig(voice_id=uuid.uuid4(), name="Test Narrator")
    engine = create_db_engine("sqlite+aiosqlite:///:memory:")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        async with AsyncSession(engine, expire_on_commit=False) as session:
            book = Book(
                user_id=uuid.uuid4(),
                title="Shared Beds",
                source_r2_key="uploads/u/b/source.epub",
                source_format="epub",
                mode="fiction",
                soundscape_mode="audio_drama",
                primary_lang="en",
            )
            session.add(book)
            await session.flush()
            narrator = Character(
                book_id=book.id,
                canonical_name="Narrator",
                is_narrator=True,
                line_count=8,
            )
            chapter = Chapter(book_id=book.id, chapter_index=0, title="Chapter 1")
            session.add_all([narrator, chapter])
            await session.flush()

            for idx in range(8):
                text = f"Shared scene line {idx}."
                clip = await tts.synthesize_cached(
                    text, "en", voice, "(calm, measured, natural)", storage
                )
                session.add(
                    ScriptLine(
                        chapter_id=chapter.id,
                        line_index=idx,
                        display_text=text,
                        spoken_text=text,
                        lang_hint="en",
                        character_id=narrator.id,
                        style_prompt="(calm, measured, natural)",
                        pause_after_ms=200,
                        scene_bgm_mood="noir_tension",
                        scene_ambience="rain_on_window",
                        clip_hash=clip.clip_hash,
                        clip_r2_key=clip.r2_key,
                    )
                )
            await session.commit()

            storage.put_bytes(
                "sound_vault/bgm/noir_tension.wav",
                generate_placeholder_wav(duration_ms=32000, seed=1, asset_type="bgm"),
                content_type="audio/wav",
            )
            storage.put_bytes(
                "sound_vault/ambience/rain_on_window.wav",
                generate_placeholder_wav(duration_ms=30000, seed=2, asset_type="ambience"),
                content_type="audio/wav",
            )
            storage.get_keys.clear()
            manifest = await re_stitch_chapter(session, chapter.id, storage)
            await session.commit()
            assert len(manifest.lines) == 8
            assert storage.get_keys.count("sound_vault/bgm/noir_tension.wav") == 1
            assert storage.get_keys.count("sound_vault/ambience/rain_on_window.wav") == 1
    finally:
        await engine.dispose()


def test_master_chapter_audio_decodes_repeated_beds_once(monkeypatch: pytest.MonkeyPatch) -> None:
    decode_calls: list[int] = []
    original = __import__(
        "app.services.audio_master", fromlist=["_decode_wav_to_sr"]
    )._decode_wav_to_sr

    def _counting_decode(wav_bytes: bytes, sample_rate: int) -> np.ndarray:
        decode_calls.append(len(wav_bytes))
        return original(wav_bytes, sample_rate)

    monkeypatch.setattr("app.services.audio_master._decode_wav_to_sr", _counting_decode)

    voice = _pcm_wav_bytes()
    bgm = generate_placeholder_wav(duration_ms=32000, seed=1)
    amb = generate_placeholder_wav(duration_ms=30000, seed=2)
    lines = [
        StitchLineInput(
            line_id=uuid.uuid4(),
            line_index=idx,
            display_text=f"Line {idx}",
            wav_bytes=voice,
            pause_after_ms=120,
            scene_bgm_mood="noir_tension",
            scene_ambience="rain_on_window",
            bgm_wav_bytes=bytes(bytearray(bgm)),
            ambience_wav_bytes=bytes(bytearray(amb)),
        )
        for idx in range(12)
    ]
    _m4a, manifest, bgm_m4a = master_chapter_audio(
        chapter_id=uuid.uuid4(),
        chapter_index=0,
        lines=lines,
        soundscape_mode="audio_drama",
    )
    assert len(manifest.lines) == 12
    assert bgm_m4a is not None
    # Unique per-line copies of the same beds must still decode once each.
    assert decode_calls.count(len(bgm)) == 1
    assert decode_calls.count(len(amb)) == 1


def test_audio_drama_129_line_chapter_mixes_with_shared_beds() -> None:
    voice = _pcm_wav_bytes(0.35)
    bgm = generate_placeholder_wav(duration_ms=32000, seed=1)
    amb = generate_placeholder_wav(duration_ms=30000, seed=2)
    lines = [
        StitchLineInput(
            line_id=uuid.uuid4(),
            line_index=idx,
            display_text=f"Chapter line {idx}",
            wav_bytes=voice,
            pause_after_ms=80,
            scene_bgm_mood="noir_tension",
            scene_ambience="rain_on_window",
            bgm_wav_bytes=bytes(bytearray(bgm)),
            ambience_wav_bytes=bytes(bytearray(amb)),
        )
        for idx in range(129)
    ]
    m4a, manifest, bgm_m4a = master_chapter_audio(
        chapter_id=uuid.uuid4(),
        chapter_index=0,
        lines=lines,
        soundscape_mode="audio_drama",
    )
    assert len(manifest.lines) == 129
    assert manifest.duration_ms > 0
    assert len(m4a) > 500
    assert bgm_m4a is not None and len(bgm_m4a) > 500


async def test_chapter_render_commits_clips_before_restitch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "render.db"
    engine = create_db_engine(f"sqlite+aiosqlite:///{db_path}")
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    storage = LocalDiskStorageBackend(tmp_path / "r2")
    settings = Settings(tts_provider="mock", storage_mode="local", llm_mode="mock")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with session_factory() as session:
            await seed_starter_voices(session)
            book = Book(
                user_id=uuid.uuid4(),
                title="Clip Progress",
                source_r2_key="uploads/u/b/source.epub",
                source_format="epub",
                mode="fiction",
                soundscape_mode="audio_drama",
                primary_lang="en",
            )
            session.add(book)
            await session.flush()
            narrator = Character(
                book_id=book.id,
                canonical_name="Narrator",
                is_narrator=True,
                line_count=3,
            )
            chapter = Chapter(book_id=book.id, chapter_index=0, title="Chapter 1")
            session.add_all([narrator, chapter])
            await session.flush()
            for idx in range(3):
                text = f"Progress line {idx}."
                session.add(
                    ScriptLine(
                        chapter_id=chapter.id,
                        line_index=idx,
                        display_text=text,
                        spoken_text=text,
                        lang_hint="en",
                        character_id=narrator.id,
                        style_prompt="(calm, measured, natural)",
                        pause_after_ms=200,
                    )
                )
            await session.commit()
            chapter_id = chapter.id

        async def _boom(*_args: object, **_kwargs: object) -> None:
            raise RuntimeError("simulated mixer OOM")

        monkeypatch.setattr("app.tasks.pipeline.re_stitch_chapter", _boom)

        async with session_factory() as session:
            try:
                await run_chapter_render_job(
                    session,
                    chapter_id=chapter_id,
                    storage=storage,
                    tts_provider=MockTTSProvider(),
                    settings=settings,
                )
            except RuntimeError as exc:
                assert "simulated mixer OOM" in str(exc)
            else:
                raise AssertionError("expected re_stitch_chapter to fail")

        async with session_factory() as session:
            rows = list(
                (
                    await session.execute(
                        select(ScriptLine)
                        .where(ScriptLine.chapter_id == chapter_id)
                        .order_by(ScriptLine.line_index.asc())
                    )
                ).scalars()
            )
            assert len(rows) == 3
            assert all(row.clip_r2_key for row in rows)
            assert all(storage.object_exists(row.clip_r2_key or "") for row in rows)
    finally:
        await engine.dispose()


def test_batched_mix_keeps_bgm_and_timestamps_continuous_across_batches() -> None:
    bgm_bytes, bgm_src = _unique_bed_wav(seconds=10.0, seed=11)
    lines = [
        StitchLineInput(
            line_id=uuid.uuid4(),
            line_index=idx,
            display_text=f"Batch line {idx}",
            pause_after_ms=220,
            wav_bytes=_tone_wav(seconds=0.55, hz=200.0 + idx * 12.0, amp=0.4),
            scene_bgm_mood="noir_tension",
            bgm_wav_bytes=bgm_bytes,
        )
        for idx in range(8)
    ]
    mixed_small, manifest_small, bgm_small = mix_chapter_pcm(
        chapter_id=uuid.uuid4(),
        chapter_index=0,
        lines=lines,
        soundscape_mode="audio_drama",
        batch_line_count=2,
    )
    mixed_large, manifest_large, bgm_large = mix_chapter_pcm(
        chapter_id=manifest_small.chapter_id,
        chapter_index=0,
        lines=lines,
        soundscape_mode="audio_drama",
        batch_line_count=MIX_BATCH_LINE_COUNT,
    )
    assert bgm_small is not None and bgm_large is not None
    assert mixed_small.size == mixed_large.size
    assert [line.start_ms for line in manifest_small.lines] == [
        line.start_ms for line in manifest_large.lines
    ]
    assert [line.end_ms for line in manifest_small.lines] == [
        line.end_ms for line in manifest_large.lines
    ]
    assert float(np.max(np.abs(mixed_small - mixed_large))) < 1e-5
    assert float(np.max(np.abs(bgm_small - bgm_large))) < 1e-5

    sr = MASTER_SAMPLE_RATE
    # Line 2 starts the second 2-line batch; music must continue rather than restart.
    boundary = round(manifest_small.lines[2].start_ms * sr / 1000)
    window = 2048
    interior = boundary + int(0.15 * sr)
    bed_win = bgm_small[interior : interior + window]
    continued = bgm_src[interior : interior + window]
    restarted = bgm_src[:window]
    assert _corr(bed_win, continued) > 0.95
    assert _corr(bed_win, restarted) < 0.35


def test_master_chapter_audio_saves_each_batch_before_the_next() -> None:
    saved: list[tuple[int, int]] = []
    persisted: list[tuple[int, str]] = []

    def _on_saved(batch_index: int, batch_total: int) -> None:
        saved.append((batch_index, batch_total))
        assert persisted[-1][0] == batch_index

    def _persist(batch_index: int, stem: str, data: bytes) -> None:
        assert data[:4] == b"RIFF"
        if batch_index > 0:
            assert (batch_index - 1, "mix") in persisted
        persisted.append((batch_index, stem))

    voice = _pcm_wav_bytes(0.3)
    bgm = generate_placeholder_wav(duration_ms=8000, seed=4)
    lines = [
        StitchLineInput(
            line_id=uuid.uuid4(),
            line_index=idx,
            display_text=f"Save line {idx}",
            wav_bytes=voice,
            pause_after_ms=80,
            scene_bgm_mood="noir_tension",
            bgm_wav_bytes=bgm,
        )
        for idx in range(7)
    ]
    m4a, manifest, bgm_m4a = master_chapter_audio(
        chapter_id=uuid.uuid4(),
        chapter_index=0,
        lines=lines,
        soundscape_mode="audio_drama",
        batch_line_count=3,
        on_batch_saved=_on_saved,
        persist_batch=_persist,
    )
    assert saved == [(0, 3), (1, 3), (2, 3)]
    assert persisted[:2] == [(0, "mix"), (0, "bgm")]
    assert (2, "mix") in persisted
    assert len(manifest.lines) == 7
    assert manifest.lines[3].start_ms > manifest.lines[2].end_ms
    assert len(m4a) > 500
    assert bgm_m4a is not None and len(bgm_m4a) > 500


async def test_re_stitch_releases_line_wavs_and_clears_mix_batches(tmp_path: Path) -> None:
    storage = LocalDiskStorageBackend(tmp_path / "r2")
    tts = MockTTSProvider()
    voice = VoiceConfig(voice_id=uuid.uuid4(), name="Test Narrator")
    engine = create_db_engine("sqlite+aiosqlite:///:memory:")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        async with AsyncSession(engine, expire_on_commit=False) as session:
            book = Book(
                user_id=uuid.uuid4(),
                title="Batched Mix",
                source_r2_key="uploads/u/b/source.epub",
                source_format="epub",
                mode="fiction",
                soundscape_mode="audio_drama",
                primary_lang="en",
            )
            session.add(book)
            await session.flush()
            narrator = Character(
                book_id=book.id,
                canonical_name="Narrator",
                is_narrator=True,
                line_count=6,
            )
            chapter = Chapter(book_id=book.id, chapter_index=0, title="Chapter 1")
            session.add_all([narrator, chapter])
            await session.flush()
            for idx in range(6):
                text = f"Release line {idx}."
                clip = await tts.synthesize_cached(
                    text, "en", voice, "(calm, measured, natural)", storage
                )
                session.add(
                    ScriptLine(
                        chapter_id=chapter.id,
                        line_index=idx,
                        display_text=text,
                        spoken_text=text,
                        lang_hint="en",
                        character_id=narrator.id,
                        style_prompt="(calm, measured, natural)",
                        pause_after_ms=160,
                        scene_bgm_mood="noir_tension",
                        clip_hash=clip.clip_hash,
                        clip_r2_key=clip.r2_key,
                    )
                )
            await session.commit()
            storage.put_bytes(
                "sound_vault/bgm/noir_tension.wav",
                generate_placeholder_wav(duration_ms=8000, seed=1, asset_type="bgm"),
                content_type="audio/wav",
            )
            manifest = await re_stitch_chapter(session, chapter.id, storage)
            await session.commit()
            assert len(manifest.lines) == 6
            leftover = storage.list_keys_with_prefix(
                chapter_mix_batch_prefix(book.id, chapter.chapter_index)
            )
            assert leftover == []
            assert chapter.audio_r2_key
            assert storage.object_exists(chapter.audio_r2_key)
    finally:
        await engine.dispose()
