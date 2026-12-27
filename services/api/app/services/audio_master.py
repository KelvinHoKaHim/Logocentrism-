"""Audio mastering, zero-drift sync manifest, line re-stitching, and M4B export (T3.2)."""

from __future__ import annotations

import io
import math
import subprocess
import tempfile
import uuid
from collections.abc import Sequence
from pathlib import Path

import numpy as np
import pyloudnorm as pyln
import soundfile as sf
from mutagen.mp4 import MP4, MP4Cover
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db.models import Book, Chapter, Character, ScriptLine
from app.services.storage import (
    StorageBackend,
    book_m4b_key,
    chapter_audio_key,
    chapter_sync_key,
)

MASTER_SAMPLE_RATE = 32_000
TARGET_LUFS = -19.0
CEILING_DBTP = -1.5
ROOM_TONE_DBFS = -65.0
AAC_BITRATE = "80k"


class SyncManifestLine(BaseModel):
    """Single line entry in ch_{n:03d}_sync.json (docs/APP_SPEC.md Section 7.3)."""

    line_id: uuid.UUID
    line_index: int
    character_id: uuid.UUID | None
    speaker_name: str
    is_narrator: bool
    accent_color_idx: int
    emotion_slot: str
    display_text: str
    start_ms: int
    end_ms: int


class ChapterSyncManifest(BaseModel):
    """Chapter-level zero-drift sync manifest (docs/APP_SPEC.md Section 7.3)."""

    chapter_id: uuid.UUID
    chapter_index: int
    duration_ms: int
    lines: list[SyncManifestLine]


class StitchLineInput(BaseModel):
    """In-memory line input for master_chapter_audio."""

    line_id: uuid.UUID
    line_index: int
    character_id: uuid.UUID | None = None
    speaker_name: str = "Narrator"
    is_narrator: bool = True
    accent_color_idx: int = 0
    emotion_slot: str = "neutral"
    display_text: str
    pause_after_ms: int = 400
    wav_bytes: bytes


def _resample_linear(mono: np.ndarray, src_sr: int, dst_sr: int) -> np.ndarray:
    if src_sr == dst_sr or mono.size == 0:
        return mono
    new_len = max(1, round(mono.size * dst_sr / src_sr))
    x_old = np.linspace(0.0, 1.0, num=mono.size, endpoint=False)
    x_new = np.linspace(0.0, 1.0, num=new_len, endpoint=False)
    return np.interp(x_new, x_old, mono).astype(np.float32)


def normalize_wav_ebu_r128(
    wav_bytes: bytes,
    *,
    target_lufs: float = TARGET_LUFS,
    ceiling_dbtp: float = CEILING_DBTP,
    sample_rate: int = MASTER_SAMPLE_RATE,
) -> np.ndarray:
    """Decode WAV, resample to target SR, normalize to -19 LUFS, and enforce -1.5 dBTP ceiling."""
    raw, src_sr = sf.read(io.BytesIO(wav_bytes), dtype="float32", always_2d=True)
    mono = raw.mean(axis=1).astype(np.float32)
    mono = _resample_linear(mono, int(src_sr), sample_rate)
    if mono.size == 0:
        return mono

    duration_s = mono.size / sample_rate
    block_size = min(0.400, max(0.050, duration_s * 0.75))
    meter = pyln.Meter(sample_rate, block_size=block_size)
    loudness = float(meter.integrated_loudness(mono.astype(np.float64)))

    normalized = mono.astype(np.float64)
    if math.isfinite(loudness) and loudness > -70.0:
        normalized = pyln.normalize.loudness(normalized, loudness, target_lufs)

    ceiling_linear = 10.0 ** (ceiling_dbtp / 20.0)
    peak = float(np.max(np.abs(normalized))) if normalized.size > 0 else 0.0
    if peak > ceiling_linear and peak > 0.0:
        normalized = normalized * (ceiling_linear / peak)

    return normalized.astype(np.float32)


def generate_room_tone_samples(
    pause_after_ms: int,
    *,
    sample_rate: int = MASTER_SAMPLE_RATE,
    level_dbfs: float = ROOM_TONE_DBFS,
    seed: int = 0,
) -> np.ndarray:
    """Generate low-level room tone (around -65 dBFS, never digital zero) for pauses."""
    num_samples = max(0, round(pause_after_ms * sample_rate / 1000.0))
    if num_samples == 0:
        return np.zeros(0, dtype=np.float32)
    rng = np.random.default_rng(seed)
    noise = rng.standard_normal(num_samples).astype(np.float64)
    # Mild low-pass smoothing so noise sounds like warm room floor rather than hiss
    if num_samples >= 3:
        noise = np.convolve(noise, np.array([0.25, 0.5, 0.25]), mode="same")
    rms = float(np.sqrt(np.mean(np.square(noise)))) or 1.0
    target_rms = 10.0 ** (level_dbfs / 20.0)
    return (noise * (target_rms / rms)).astype(np.float32)


def _encode_pcm_to_m4a(
    pcm: np.ndarray,
    *,
    sample_rate: int = MASTER_SAMPLE_RATE,
    bitrate: str = AAC_BITRATE,
) -> bytes:
    """Write normalized mono PCM to temp WAV and encode once to AAC .m4a via ffmpeg."""
    with tempfile.TemporaryDirectory() as tmpdir:
        wav_path = Path(tmpdir) / "master.wav"
        m4a_path = Path(tmpdir) / "master.m4a"
        sf.write(wav_path, pcm, sample_rate, format="WAV", subtype="PCM_16")
        proc = subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(wav_path),
                "-c:a",
                "aac",
                "-b:a",
                bitrate,
                "-ac",
                "1",
                "-ar",
                str(sample_rate),
                "-movflags",
                "+faststart",
                str(m4a_path),
            ],
            capture_output=True,
            check=False,
        )
        if proc.returncode != 0 or not m4a_path.is_file():
            stderr = proc.stderr.decode("utf-8", errors="replace")
            raise RuntimeError(f"ffmpeg AAC encoding failed: {stderr}")
        return m4a_path.read_bytes()


def master_chapter_audio(
    *,
    chapter_id: uuid.UUID,
    chapter_index: int,
    lines: Sequence[StitchLineInput],
    sample_rate: int = MASTER_SAMPLE_RATE,
) -> tuple[bytes, ChapterSyncManifest]:
    """Concatenate normalized PCM lines + room tone before single AAC encode."""
    segments: list[np.ndarray] = []
    manifest_lines: list[SyncManifestLine] = []
    cursor_samples = 0

    for line in sorted(lines, key=lambda ln: ln.line_index):
        normalized = normalize_wav_ebu_r128(line.wav_bytes, sample_rate=sample_rate)
        start_ms = round(cursor_samples * 1000 / sample_rate)
        clip_samples = int(normalized.size)
        end_ms = round((cursor_samples + clip_samples) * 1000 / sample_rate)

        segments.append(normalized)
        cursor_samples += clip_samples

        if line.pause_after_ms > 0:
            room_tone = generate_room_tone_samples(
                line.pause_after_ms,
                sample_rate=sample_rate,
                seed=line.line_index,
            )
            segments.append(room_tone)
            cursor_samples += int(room_tone.size)

        manifest_lines.append(
            SyncManifestLine(
                line_id=line.line_id,
                line_index=line.line_index,
                character_id=line.character_id,
                speaker_name=line.speaker_name,
                is_narrator=line.is_narrator,
                accent_color_idx=line.accent_color_idx,
                emotion_slot=line.emotion_slot,
                display_text=line.display_text,
                start_ms=start_ms,
                end_ms=end_ms,
            )
        )

    if segments:
        full_pcm = np.concatenate(segments)
    else:
        full_pcm = generate_room_tone_samples(250, sample_rate=sample_rate, seed=0)
        cursor_samples = int(full_pcm.size)

    duration_ms = round(cursor_samples * 1000 / sample_rate)
    m4a_bytes = _encode_pcm_to_m4a(full_pcm, sample_rate=sample_rate)
    manifest = ChapterSyncManifest(
        chapter_id=chapter_id,
        chapter_index=chapter_index,
        duration_ms=duration_ms,
        lines=manifest_lines,
    )
    return m4a_bytes, manifest


async def re_stitch_chapter(
    session: AsyncSession,
    chapter_id: uuid.UUID,
    storage: StorageBackend,
) -> ChapterSyncManifest:
    """Re-stitch a chapter from cached line WAVs and recompute all downstream timestamps."""
    chapter = await session.get(Chapter, chapter_id)
    if chapter is None:
        raise ValueError(f"Chapter not found: {chapter_id}")

    stmt = (
        select(ScriptLine)
        .where(ScriptLine.chapter_id == chapter_id)
        .options(selectinload(ScriptLine.character))
        .order_by(ScriptLine.line_index.asc())
    )
    script_lines = list((await session.execute(stmt)).scalars())
    if not script_lines:
        raise ValueError(f"Chapter {chapter_id} has no script lines to stitch.")

    # Assign deterministic accent color indices: Narrator = 0, others = 1..5
    accent_map: dict[uuid.UUID, int] = {}
    next_idx = 1
    stitch_inputs: list[StitchLineInput] = []

    for sl in script_lines:
        if not sl.clip_r2_key:
            raise ValueError(f"Line {sl.line_index} in chapter {chapter_id} has no clip_r2_key.")
        char: Character | None = sl.character
        is_narrator = char is None or char.is_narrator
        speaker_name = char.canonical_name if char is not None else "Narrator"
        if is_narrator or char is None:
            color_idx = 0
        else:
            if char.id not in accent_map:
                accent_map[char.id] = ((next_idx - 1) % 5) + 1
                next_idx += 1
            color_idx = accent_map[char.id]

        wav_bytes = storage.get_bytes(sl.clip_r2_key)
        stitch_inputs.append(
            StitchLineInput(
                line_id=sl.id,
                line_index=sl.line_index,
                character_id=sl.character_id,
                speaker_name=speaker_name,
                is_narrator=is_narrator,
                accent_color_idx=color_idx,
                emotion_slot=sl.emotion_slot,
                display_text=sl.display_text,
                pause_after_ms=sl.pause_after_ms,
                wav_bytes=wav_bytes,
            )
        )

    m4a_bytes, manifest = master_chapter_audio(
        chapter_id=chapter.id,
        chapter_index=chapter.chapter_index,
        lines=stitch_inputs,
    )

    audio_key = chapter_audio_key(chapter.book_id, chapter.chapter_index)
    sync_key = chapter_sync_key(chapter.book_id, chapter.chapter_index)
    storage.put_bytes(audio_key, m4a_bytes, content_type="audio/mp4")
    storage.put_bytes(
        sync_key,
        manifest.model_dump_json(indent=2).encode("utf-8"),
        content_type="application/json",
    )

    by_line_id = {m.line_id: m for m in manifest.lines}
    for sl in script_lines:
        item = by_line_id[sl.id]
        sl.start_ms = item.start_ms
        sl.end_ms = item.end_ms

    chapter.audio_r2_key = audio_key
    chapter.sync_json_r2_key = sync_key
    chapter.duration_ms = manifest.duration_ms
    chapter.status = "ready"
    await session.flush()
    return manifest


def _escape_ffmetadata(value: str) -> str:
    return (
        value.replace("\\", "\\\\")
        .replace("=", "\\=")
        .replace(";", "\\;")
        .replace("#", "\\#")
        .replace("\n", " ")
    )


async def export_m4b(
    session: AsyncSession,
    book_id: uuid.UUID,
    storage: StorageBackend,
) -> str:
    """Package ready chapters into a chapterized .m4b with embedded cover art via ffmpeg/mutagen."""
    book = await session.get(Book, book_id)
    if book is None:
        raise ValueError(f"Book not found: {book_id}")

    stmt = (
        select(Chapter)
        .where(Chapter.book_id == book_id, Chapter.audio_r2_key.is_not(None))
        .order_by(Chapter.chapter_index.asc())
    )
    chapters = list((await session.execute(stmt)).scalars())
    if not chapters:
        raise ValueError(f"Book {book_id} has no rendered chapters to export.")

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        concat_lines: list[str] = []
        metadata_lines = [
            ";FFMETADATA1",
            f"title={_escape_ffmetadata(book.title)}",
        ]
        if book.author:
            metadata_lines.append(f"artist={_escape_ffmetadata(book.author)}")

        cursor_ms = 0
        for ch in chapters:
            assert ch.audio_r2_key is not None
            ch_path = tmp / f"ch_{ch.chapter_index:03d}.m4a"
            ch_path.write_bytes(storage.get_bytes(ch.audio_r2_key))
            concat_lines.append(f"file '{ch_path.as_posix()}'")

            ch_dur = max(1, int(ch.duration_ms or 1000))
            metadata_lines.extend(
                [
                    "[CHAPTER]",
                    "TIMEBASE=1/1000",
                    f"START={cursor_ms}",
                    f"END={cursor_ms + ch_dur}",
                    f"title={_escape_ffmetadata(ch.title)}",
                ]
            )
            cursor_ms += ch_dur

        concat_file = tmp / "concat.txt"
        concat_file.write_text("\n".join(concat_lines) + "\n", encoding="utf-8")
        meta_file = tmp / "ffmetadata.txt"
        meta_file.write_text("\n".join(metadata_lines) + "\n", encoding="utf-8")
        out_m4b = tmp / "book.m4b"

        proc = subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(concat_file),
                "-i",
                str(meta_file),
                "-map_metadata",
                "1",
                "-c:a",
                "aac",
                "-b:a",
                AAC_BITRATE,
                "-movflags",
                "+faststart",
                str(out_m4b),
            ],
            capture_output=True,
            check=False,
        )
        if proc.returncode != 0 or not out_m4b.is_file():
            stderr = proc.stderr.decode("utf-8", errors="replace")
            raise RuntimeError(f"ffmpeg M4B export failed: {stderr}")

        mp4 = MP4(str(out_m4b))
        mp4["\xa9nam"] = [book.title]
        if book.author:
            mp4["\xa9ART"] = [book.author]
        if book.cover_r2_key and storage.object_exists(book.cover_r2_key):
            cover_bytes = storage.get_bytes(book.cover_r2_key)
            img_fmt = (
                MP4Cover.FORMAT_PNG
                if cover_bytes.startswith(b"\x89PNG")
                else MP4Cover.FORMAT_JPEG
            )
            mp4["covr"] = [MP4Cover(cover_bytes, imageformat=img_fmt)]
        mp4.save()

        m4b_bytes = out_m4b.read_bytes()

    # Keep export artifact cleanly scoped
    key = book_m4b_key(book.id)
    storage.put_bytes(key, m4b_bytes, content_type="audio/mp4")
    book.m4b_r2_key = key
    await session.flush()
    return key
