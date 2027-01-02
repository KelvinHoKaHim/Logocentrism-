"""Audio mastering, zero-drift sync manifest, line re-stitching, and M4B export (T3.2)."""

from __future__ import annotations

import hashlib
import io
import math
import subprocess
import tempfile
import uuid
from collections.abc import Sequence
from pathlib import Path
from typing import NamedTuple

import numpy as np
import pyloudnorm as pyln
import soundfile as sf
from mutagen.mp4 import MP4, MP4Cover
from pydantic import BaseModel, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db.models import Book, Chapter, Character, ScriptLine, SoundVaultAsset
from app.services.offload import run_blocking
from app.services.storage import (
    StorageBackend,
    book_m4b_key,
    chapter_audio_key,
    chapter_bgm_key,
    chapter_sync_key,
)

MASTER_SAMPLE_RATE = 32_000
TARGET_LUFS = -19.0
CEILING_DBTP = -1.5
ROOM_TONE_DBFS = -65.0
AAC_BITRATE = "96k"
SFX_UNDER_DB = -14.0
# Target BGM+ambience RMS relative to voice RMS while speech is present (spec: -22 to -26 dB).
# Use the louder end of that range so the underscore stays audible on small speakers.
BGM_DUCK_DB = -22.0
# Pause swell on the already-matched bed (spec: +4 to +6 dB).
BGM_PAUSE_SWELL_DB = 5.0
# Keep ambience a touch quieter than music, matching the old 0.12/0.18 mix ratio.
AMBIENCE_REL_TO_BGM = 0.12 / 0.18
SCENE_XFADE_SECONDS = 4.0
CHAPTER_EDGE_FADE_SECONDS = 0.5
BED_ENVELOPE_SECONDS = 0.08


class SyncManifestLine(BaseModel):
    """Single line entry in ch_{n:03d}_sync.json (docs/APP_SPEC.md Section 7.3)."""

    line_id: uuid.UUID
    line_index: int
    character_id: uuid.UUID | None
    speaker_name: str
    is_narrator: bool
    accent_color_idx: int
    # Older stored manifests (pre-VoxCPM / pre-style_prompt) omit this field.
    # Default to empty so playback can read them without regenerating audio.
    # Newly rendered chapters still write the real style_prompt.
    style_prompt: str = ""
    display_text: str
    start_ms: int
    end_ms: int
    sfx_cue: dict[str, object] | None = None

    @field_validator("style_prompt", mode="before")
    @classmethod
    def _coerce_missing_style_prompt(cls, value: object) -> str:
        if value is None:
            return ""
        return str(value)


class ChapterSyncManifest(BaseModel):
    """Chapter-level zero-drift sync manifest (docs/APP_SPEC.md Section 7.3)."""

    chapter_id: uuid.UUID
    chapter_index: int
    duration_ms: int
    soundscape_mode: str = "clean"
    lines: list[SyncManifestLine]


def parse_chapter_sync_manifest(raw: bytes | str) -> ChapterSyncManifest:
    """Parse a stored chapter sync manifest, including legacy files without style_prompt."""
    payload = raw.decode("utf-8") if isinstance(raw, bytes) else raw
    return ChapterSyncManifest.model_validate_json(payload)


class StitchLineInput(BaseModel):
    """In-memory line input for master_chapter_audio."""

    line_id: uuid.UUID
    line_index: int
    character_id: uuid.UUID | None = None
    speaker_name: str = "Narrator"
    is_narrator: bool = True
    accent_color_idx: int = 0
    style_prompt: str = "(calm, measured, natural)"
    display_text: str
    pause_after_ms: int = 400
    wav_bytes: bytes
    scene_bgm_mood: str | None = None
    scene_ambience: str | None = None
    sfx_cue: dict[str, object] | None = None
    sfx_wav_bytes: bytes | None = None
    bgm_wav_bytes: bytes | None = None
    ambience_wav_bytes: bytes | None = None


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

    # Gentle broadcast EQ: 80 Hz high-pass + 1.5 dB warmth around 150 Hz
    if normalized.size > 16:
        hp_kernel = min(64, max(8, sample_rate // 80))
        trend = np.convolve(normalized, np.ones(hp_kernel) / hp_kernel, mode="same")
        hp = normalized - trend
        warmth_kernel = min(128, max(16, sample_rate // 150))
        warmth_lp = np.convolve(hp, np.ones(warmth_kernel) / warmth_kernel, mode="same")
        warmth = 10.0 ** (1.5 / 20.0)
        normalized = hp + (warmth - 1.0) * warmth_lp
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


def _decode_wav_to_sr(wav_bytes: bytes, sample_rate: int) -> np.ndarray:
    raw, src_sr = sf.read(io.BytesIO(wav_bytes), dtype="float32", always_2d=True)
    mono = raw.mean(axis=1).astype(np.float32)
    return _resample_linear(mono, int(src_sr), sample_rate)


def _loop_from_offset(src: np.ndarray, length: int, offset: int) -> np.ndarray:
    """Tile `src` to `length` samples starting at `offset` (no region fade-in/out)."""
    if src.size == 0 or length <= 0:
        return np.zeros(max(0, length), dtype=np.float32)
    start = int(offset) % int(src.size)
    idx = np.arange(start, start + length, dtype=np.int64) % src.size
    return np.asarray(src[idx], dtype=np.float32)


def _rms(pcm: np.ndarray) -> float:
    if pcm.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(np.square(pcm, dtype=np.float64))))


def _smooth_gain_envelope(envelope: np.ndarray, sample_rate: int) -> np.ndarray:
    kernel = max(3, int(BED_ENVELOPE_SECONDS * sample_rate))
    if kernel % 2 == 0:
        kernel += 1
    pad = kernel // 2
    padded = np.pad(envelope.astype(np.float64), (pad, pad), mode="edge")
    window = np.ones(kernel, dtype=np.float64) / kernel
    return np.convolve(padded, window, mode="valid")[: envelope.size].astype(np.float32)


class _BedRegion(NamedTuple):
    start: int
    end: int
    bgm: np.ndarray | None
    amb: np.ndarray | None
    bgm_key: bytes | None
    amb_key: bytes | None


def _decode_wav_cached(
    cache: dict[bytes, np.ndarray],
    wav_bytes: bytes | None,
    sample_rate: int,
) -> tuple[np.ndarray | None, bytes | None]:
    if not wav_bytes:
        return None, None
    key = hashlib.sha256(wav_bytes).digest()
    cached = cache.get(key)
    if cached is None:
        cached = _decode_wav_to_sr(wav_bytes, sample_rate)
        cache[key] = cached
    return cached, key


def _merge_bed_scenes(regions: Sequence[_BedRegion]) -> list[_BedRegion]:
    scenes: list[_BedRegion] = []
    for region in regions:
        scene_key = (region.bgm_key, region.amb_key)
        if scenes and (scenes[-1].bgm_key, scenes[-1].amb_key) == scene_key:
            prev = scenes[-1]
            scenes[-1] = prev._replace(end=region.end)
        else:
            scenes.append(region)
    return scenes


def _build_continuous_bed(
    regions: Sequence[_BedRegion],
    total_samples: int,
    sample_rate: int,
) -> np.ndarray:
    """Loop BGM/ambience across a chapter, crossfading only at scene boundaries."""
    stem = np.zeros(total_samples, dtype=np.float32)
    scenes = _merge_bed_scenes(regions)
    if not scenes:
        return stem

    xfade = max(1, int(SCENE_XFADE_SECONDS * sample_rate))
    edge_fade = max(1, int(CHAPTER_EDGE_FADE_SECONDS * sample_rate))
    playheads: dict[bytes, int] = {}

    def _take_playhead(key: bytes | None, src: np.ndarray | None) -> int:
        if key is None or src is None or src.size == 0:
            return 0
        return playheads.get(key, 0)

    def _advance_playhead(key: bytes | None, src: np.ndarray | None, consumed: int) -> None:
        if key is None or src is None or src.size == 0 or consumed <= 0:
            return
        playheads[key] = (playheads.get(key, 0) + consumed) % src.size

    for i, scene in enumerate(scenes):
        length = max(0, scene.end - scene.start)
        if length <= 0:
            continue
        overlap = 0 if i == 0 else min(xfade, length, scene.start)
        gen_len = length + overlap
        # New/continued scene audio starts at the beginning of the crossfade window.
        bgm_off = _take_playhead(scene.bgm_key, scene.bgm)
        amb_off = _take_playhead(scene.amb_key, scene.amb)
        layer = np.zeros(gen_len, dtype=np.float32)
        if scene.bgm is not None and scene.bgm.size > 0:
            layer += _loop_from_offset(scene.bgm, gen_len, bgm_off)
            _advance_playhead(scene.bgm_key, scene.bgm, gen_len)
        if scene.amb is not None and scene.amb.size > 0:
            layer += _loop_from_offset(scene.amb, gen_len, amb_off) * np.float32(
                AMBIENCE_REL_TO_BGM
            )
            _advance_playhead(scene.amb_key, scene.amb, gen_len)

        place = scene.start - overlap
        if i == 0:
            fade_in = min(edge_fade, max(0, length // 2))
            if fade_in > 1:
                layer[:fade_in] *= np.sqrt(np.linspace(0.0, 1.0, fade_in, dtype=np.float32))
            stem[scene.start : scene.end] += layer
        else:
            if overlap > 1:
                fade_out = np.sqrt(np.linspace(1.0, 0.0, overlap, dtype=np.float32))
                fade_in = np.sqrt(np.linspace(0.0, 1.0, overlap, dtype=np.float32))
                stem[place:scene.start] *= fade_out
                layer[:overlap] *= fade_in
            stem[place : place + gen_len] += layer

    last = scenes[-1]
    fade_out_n = min(edge_fade, max(0, (last.end - last.start) // 2))
    if fade_out_n > 1 and last.end <= stem.size:
        stem[last.end - fade_out_n : last.end] *= np.sqrt(
            np.linspace(1.0, 0.0, fade_out_n, dtype=np.float32)
        )
    return stem


def _underscore_presence(bed: np.ndarray, sample_rate: int) -> np.ndarray:
    """Lift muffled low drones into a midrange band that small speakers can reproduce."""
    if bed.size < 16:
        return bed
    kernel = min(128, max(16, sample_rate // 400))
    low = np.convolve(bed.astype(np.float64), np.ones(kernel) / kernel, mode="same")
    present = bed.astype(np.float64) + 0.55 * (bed.astype(np.float64) - low)
    return present.astype(np.float32)


def _match_bed_under_voice(
    bed: np.ndarray,
    voice: np.ndarray,
    speaking: np.ndarray,
    *,
    under_voice_db: float = BGM_DUCK_DB,
) -> np.ndarray:
    """Scale the bed so speaking-region RMS is `under_voice_db` below voice RMS."""
    mask = speaking > 0.5
    if not np.any(mask):
        return bed
    voice_rms = _rms(voice[mask])
    bed_rms = _rms(bed[mask])
    if voice_rms <= 1e-12 or bed_rms <= 1e-12:
        return bed
    target = voice_rms * (10.0 ** (under_voice_db / 20.0))
    return (bed * np.float32(target / bed_rms)).astype(np.float32)


def mix_chapter_pcm(
    *,
    chapter_id: uuid.UUID,
    chapter_index: int,
    lines: Sequence[StitchLineInput],
    sample_rate: int = MASTER_SAMPLE_RATE,
    soundscape_mode: str = "clean",
) -> tuple[np.ndarray, ChapterSyncManifest, np.ndarray | None]:
    """Concatenate normalized PCM lines + room tone; mix drama stems when enabled.

    Returns mixed PCM, the zero-drift sync manifest, and the BGM/ambience stem (or None).
    """
    voice_segments: list[np.ndarray] = []
    sfx_timeline: list[tuple[int, np.ndarray, float]] = []
    bgm_regions: list[_BedRegion] = []
    manifest_lines: list[SyncManifestLine] = []
    cursor_samples = 0
    voice_mask: list[np.ndarray] = []
    wav_cache: dict[bytes, np.ndarray] = {}

    for line in sorted(lines, key=lambda ln: ln.line_index):
        normalized = normalize_wav_ebu_r128(line.wav_bytes, sample_rate=sample_rate)
        pause_ms = line.pause_after_ms
        sfx_pcm: np.ndarray | None = None
        sfx_timing = "after"
        if soundscape_mode == "audio_drama" and line.sfx_wav_bytes:
            sfx_pcm = _decode_wav_to_sr(line.sfx_wav_bytes, sample_rate)
            cue = line.sfx_cue or {}
            sfx_timing = str(cue.get("timing") or "after")
            if sfx_timing in {"before", "after"}:
                sfx_ms = round(sfx_pcm.size * 1000 / sample_rate)
                pause_ms = max(pause_ms, sfx_ms)

        start_ms = round(cursor_samples * 1000 / sample_rate)
        clip_samples = int(normalized.size)
        end_ms = round((cursor_samples + clip_samples) * 1000 / sample_rate)

        voice_segments.append(normalized)
        voice_mask.append(np.ones(clip_samples, dtype=np.float32))
        cursor_samples += clip_samples
        voice_start = cursor_samples - clip_samples

        if pause_ms > 0:
            room_tone = generate_room_tone_samples(
                pause_ms,
                sample_rate=sample_rate,
                seed=line.line_index,
            )
            voice_segments.append(room_tone)
            voice_mask.append(np.zeros(int(room_tone.size), dtype=np.float32))
            cursor_samples += int(room_tone.size)

        if sfx_pcm is not None:
            gain = 10.0 ** (SFX_UNDER_DB / 20.0) if sfx_timing == "under" else 0.35
            if sfx_timing == "before":
                sfx_at = voice_start - int(sfx_pcm.size)
            elif sfx_timing == "under":
                sfx_at = voice_start
            else:
                sfx_at = voice_start + clip_samples
            sfx_timeline.append((max(0, sfx_at), sfx_pcm, gain))

        bgm_src: np.ndarray | None = None
        amb_src: np.ndarray | None = None
        bgm_key: bytes | None = None
        amb_key: bytes | None = None
        if soundscape_mode == "audio_drama":
            bgm_src, bgm_key = _decode_wav_cached(wav_cache, line.bgm_wav_bytes, sample_rate)
            amb_src, amb_key = _decode_wav_cached(wav_cache, line.ambience_wav_bytes, sample_rate)
        bgm_regions.append(
            _BedRegion(
                start=voice_start,
                end=cursor_samples,
                bgm=bgm_src,
                amb=amb_src,
                bgm_key=bgm_key,
                amb_key=amb_key,
            )
        )

        manifest_lines.append(
            SyncManifestLine(
                line_id=line.line_id,
                line_index=line.line_index,
                character_id=line.character_id,
                speaker_name=line.speaker_name,
                is_narrator=line.is_narrator,
                accent_color_idx=line.accent_color_idx,
                style_prompt=line.style_prompt,
                display_text=line.display_text,
                start_ms=start_ms,
                end_ms=end_ms,
                sfx_cue=line.sfx_cue,
            )
        )

    if voice_segments:
        voice_pcm = np.concatenate(voice_segments)
        speaking = np.concatenate(voice_mask)
    else:
        voice_pcm = generate_room_tone_samples(250, sample_rate=sample_rate, seed=0)
        speaking = np.zeros(int(voice_pcm.size), dtype=np.float32)
        cursor_samples = int(voice_pcm.size)
    voice_segments.clear()
    voice_mask.clear()

    mixed = voice_pcm
    bgm_stem: np.ndarray | None = None
    if soundscape_mode == "audio_drama":
        bgm_stem = _build_continuous_bed(bgm_regions, mixed.size, sample_rate)
        bgm_stem = _underscore_presence(bgm_stem, sample_rate)
        bgm_stem = _match_bed_under_voice(bgm_stem, voice_pcm, speaking)
        swell = 10.0 ** (BGM_PAUSE_SWELL_DB / 20.0)
        envelope = np.where(speaking > 0.5, 1.0, swell).astype(np.float32)
        bgm_stem *= _smooth_gain_envelope(envelope, sample_rate)
        mixed += bgm_stem
        for at, sfx_pcm, gain in sfx_timeline:
            end = min(mixed.size, at + sfx_pcm.size)
            sl = sfx_pcm[: end - at] * gain
            mixed[at:end] += sl

        peak = float(np.max(np.abs(mixed))) if mixed.size else 0.0
        ceiling = 10.0 ** (CEILING_DBTP / 20.0)
        if peak > ceiling:
            mixed *= ceiling / peak
            bgm_stem *= ceiling / peak

    duration_ms = round(cursor_samples * 1000 / sample_rate)
    manifest = ChapterSyncManifest(
        chapter_id=chapter_id,
        chapter_index=chapter_index,
        duration_ms=duration_ms,
        soundscape_mode=soundscape_mode,
        lines=manifest_lines,
    )
    return mixed, manifest, bgm_stem


def master_chapter_audio(
    *,
    chapter_id: uuid.UUID,
    chapter_index: int,
    lines: Sequence[StitchLineInput],
    sample_rate: int = MASTER_SAMPLE_RATE,
    soundscape_mode: str = "clean",
) -> tuple[bytes, ChapterSyncManifest, bytes | None]:
    """Concatenate normalized PCM lines + room tone; mix drama stems when enabled."""
    mixed, manifest, bgm_stem = mix_chapter_pcm(
        chapter_id=chapter_id,
        chapter_index=chapter_index,
        lines=lines,
        sample_rate=sample_rate,
        soundscape_mode=soundscape_mode,
    )
    m4a_bytes = _encode_pcm_to_m4a(mixed, sample_rate=sample_rate)
    bgm_m4a: bytes | None = None
    if bgm_stem is not None:
        bgm_m4a = _encode_pcm_to_m4a(bgm_stem, sample_rate=sample_rate)
    return m4a_bytes, manifest, bgm_m4a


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

        wav_bytes = await run_blocking(storage.get_bytes, sl.clip_r2_key)
        stitch_inputs.append(
            StitchLineInput(
                line_id=sl.id,
                line_index=sl.line_index,
                character_id=sl.character_id,
                speaker_name=speaker_name,
                is_narrator=is_narrator,
                accent_color_idx=color_idx,
                style_prompt=sl.style_prompt,
                display_text=sl.display_text,
                pause_after_ms=sl.pause_after_ms,
                wav_bytes=wav_bytes,
                scene_bgm_mood=sl.scene_bgm_mood,
                scene_ambience=sl.scene_ambience,
                sfx_cue=sl.sfx_cue_json,
            )
        )

    book = await session.get(Book, chapter.book_id)
    soundscape_mode = book.soundscape_mode if book is not None else "clean"
    if soundscape_mode == "audio_drama":
        from app.db.seed import refresh_underscore_bgm_wavs
        from app.services.sound_vault import resolve_vault_asset

        await run_blocking(refresh_underscore_bgm_wavs, storage)

        wav_by_key: dict[str, bytes] = {}
        asset_by_query: dict[tuple[str, str | None], SoundVaultAsset | None] = {}

        async def _cached_asset(asset_type: str, query: str | None) -> SoundVaultAsset | None:
            cache_key = (asset_type, query)
            if cache_key not in asset_by_query:
                asset_by_query[cache_key] = await resolve_vault_asset(
                    session, asset_type=asset_type, query=query, storage=storage
                )
            return asset_by_query[cache_key]

        async def _cached_wav(r2_key: str) -> bytes:
            cached = wav_by_key.get(r2_key)
            if cached is None:
                cached = await run_blocking(storage.get_bytes, r2_key)
                wav_by_key[r2_key] = cached
            return cached

        for item in stitch_inputs:
            bgm_asset = await _cached_asset("bgm", item.scene_bgm_mood)
            amb_asset = await _cached_asset("ambience", item.scene_ambience)
            sfx_query = None
            if item.sfx_cue and item.sfx_cue.get("sound"):
                sfx_query = str(item.sfx_cue.get("sound"))
            sfx_asset = await _cached_asset("sfx", sfx_query)
            if bgm_asset is not None:
                item.bgm_wav_bytes = await _cached_wav(bgm_asset.r2_wav_key)
            if amb_asset is not None:
                item.ambience_wav_bytes = await _cached_wav(amb_asset.r2_wav_key)
            if sfx_asset is not None:
                item.sfx_wav_bytes = await _cached_wav(sfx_asset.r2_wav_key)

    m4a_bytes, manifest, bgm_m4a = await run_blocking(
        master_chapter_audio,
        chapter_id=chapter.id,
        chapter_index=chapter.chapter_index,
        lines=stitch_inputs,
        soundscape_mode=soundscape_mode,
    )

    audio_key = chapter_audio_key(chapter.book_id, chapter.chapter_index)
    sync_key = chapter_sync_key(chapter.book_id, chapter.chapter_index)
    await run_blocking(storage.put_bytes, audio_key, m4a_bytes, content_type="audio/mp4")
    await run_blocking(
        storage.put_bytes,
        sync_key,
        manifest.model_dump_json(indent=2).encode("utf-8"),
        content_type="application/json",
    )
    if bgm_m4a is not None:
        bgm_key = chapter_bgm_key(chapter.book_id, chapter.chapter_index)
        await run_blocking(storage.put_bytes, bgm_key, bgm_m4a, content_type="audio/mp4")
        chapter.bgm_stem_r2_key = bgm_key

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
