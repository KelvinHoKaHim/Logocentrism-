"""Tests for EBU R128 normalization, zero-drift re-stitching, and M4B export (T3.2)."""

from __future__ import annotations

import io
import json
import subprocess
import uuid
from pathlib import Path

import numpy as np
import soundfile as sf
from mutagen.mp4 import MP4
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import Base, Book, Chapter, Character, ScriptLine, create_db_engine
from app.services.audio_master import (
    BGM_DUCK_DB,
    MASTER_SAMPLE_RATE,
    StitchLineInput,
    export_m4b,
    generate_room_tone_samples,
    mix_chapter_pcm,
    normalize_wav_ebu_r128,
    re_stitch_chapter,
)
from app.services.storage import LocalDiskStorageBackend
from app.services.tts import MockTTSProvider, VoiceConfig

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
