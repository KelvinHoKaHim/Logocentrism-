"""Batch chapter mixing that writes each finished line block before the next."""

from __future__ import annotations

import gc
import uuid
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import NamedTuple

import numpy as np
import soundfile as sf

from app.services.audio_master import (
    AMBIENCE_REL_TO_BGM,
    BED_ENVELOPE_SECONDS,
    BGM_DUCK_DB,
    BGM_PAUSE_SWELL_DB,
    CEILING_DBTP,
    CHAPTER_EDGE_FADE_SECONDS,
    MASTER_SAMPLE_RATE,
    SCENE_XFADE_SECONDS,
    SFX_UNDER_DB,
    ChapterSyncManifest,
    StitchLineInput,
    SyncManifestLine,
    _BedRegion,
    _decode_wav_cached,
    _decode_wav_to_sr,
    _loop_from_offset,
    _merge_bed_scenes,
    generate_room_tone_samples,
    normalize_wav_ebu_r128,
)

MIX_BATCH_LINE_COUNT = 16
BatchSavedHook = Callable[[int, int], None]
LineWavLoader = Callable[[StitchLineInput], bytes]


class _LineLayout(NamedTuple):
    line: StitchLineInput
    voice_start: int
    voice_end: int
    region_end: int
    pause_ms: int
    sfx_timing: str
    start_ms: int
    end_ms: int


class _SfxEvent(NamedTuple):
    at: int
    pcm: np.ndarray
    gain: float


class ChapterMixPlan(NamedTuple):
    layouts: list[_LineLayout]
    regions: list[_BedRegion]
    scenes: list[_BedRegion]
    manifest: ChapterSyncManifest
    total_samples: int
    sample_rate: int
    soundscape_mode: str
    voice_sumsq: float
    voice_count: int


def write_pcm_wav(path: Path, pcm: np.ndarray, sample_rate: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(path, np.asarray(pcm, dtype=np.float32), sample_rate, format="WAV", subtype="FLOAT")


def read_pcm_wav(path: Path) -> np.ndarray:
    pcm, _sr = sf.read(path, dtype="float32", always_2d=False)
    return np.asarray(pcm, dtype=np.float32)


def _sorted_lines(lines: Sequence[StitchLineInput]) -> list[StitchLineInput]:
    return sorted(lines, key=lambda ln: ln.line_index)


def _ensure_line_wav(line: StitchLineInput, loader: LineWavLoader | None) -> bytes:
    if line.wav_bytes:
        return line.wav_bytes
    if loader is None:
        raise ValueError(f"Line {line.line_index} is missing wav_bytes.")
    wav_bytes = loader(line)
    line.wav_bytes = wav_bytes
    return wav_bytes


def _release_line_wav(line: StitchLineInput, *, keep_loaded: bool) -> None:
    if not keep_loaded:
        line.wav_bytes = b""


def _scene_start_playheads(
    scenes: Sequence[_BedRegion],
    sample_rate: int,
) -> list[dict[bytes, int]]:
    playheads: dict[bytes, int] = {}
    starts: list[dict[bytes, int]] = []
    xfade = max(1, int(SCENE_XFADE_SECONDS * sample_rate))
    for i, scene in enumerate(scenes):
        starts.append(dict(playheads))
        length = max(0, scene.end - scene.start)
        if length <= 0:
            continue
        overlap = 0 if i == 0 else min(xfade, length, scene.start)
        gen_len = length + overlap
        for key, src in ((scene.bgm_key, scene.bgm), (scene.amb_key, scene.amb)):
            if key is None or src is None or src.size == 0:
                continue
            playheads[key] = (playheads.get(key, 0) + gen_len) % int(src.size)
    return starts


def render_bed_range(
    scenes: Sequence[_BedRegion],
    start: int,
    end: int,
    sample_rate: int,
    *,
    playheads_at_scene_start: Sequence[dict[bytes, int]] | None = None,
) -> np.ndarray:
    """Render continuous BGM/ambience for samples [start, end) without a full-chapter stem."""
    start = max(0, int(start))
    end = max(start, int(end))
    stem = np.zeros(end - start, dtype=np.float32)
    if not scenes or end <= start:
        return stem

    starts = (
        list(playheads_at_scene_start)
        if playheads_at_scene_start is not None
        else _scene_start_playheads(scenes, sample_rate)
    )
    xfade = max(1, int(SCENE_XFADE_SECONDS * sample_rate))
    edge_fade = max(1, int(CHAPTER_EDGE_FADE_SECONDS * sample_rate))

    for i, scene in enumerate(scenes):
        length = max(0, scene.end - scene.start)
        if length <= 0:
            continue
        overlap = 0 if i == 0 else min(xfade, length, scene.start)
        gen_len = length + overlap
        place = scene.start - overlap
        layer_end = place + gen_len
        if layer_end <= start or place >= end:
            continue
        inter_s = max(place, start)
        inter_e = min(layer_end, end)
        if inter_e <= inter_s:
            continue
        n = inter_e - inter_s
        off = inter_s - place
        layer = np.zeros(n, dtype=np.float32)
        ph = starts[i]
        if scene.bgm is not None and scene.bgm.size > 0 and scene.bgm_key is not None:
            bgm_off = (ph.get(scene.bgm_key, 0) + off) % int(scene.bgm.size)
            layer += _loop_from_offset(scene.bgm, n, bgm_off)
        if scene.amb is not None and scene.amb.size > 0 and scene.amb_key is not None:
            amb_off = (ph.get(scene.amb_key, 0) + off) % int(scene.amb.size)
            layer += _loop_from_offset(scene.amb, n, amb_off) * np.float32(AMBIENCE_REL_TO_BGM)

        idx = np.arange(off, off + n)
        dest = inter_s - start
        if i == 0:
            fade_in = min(edge_fade, max(0, length // 2))
            if fade_in > 1:
                fade = np.ones(n, dtype=np.float32)
                mask = idx < fade_in
                fade[mask] = np.sqrt(np.linspace(0.0, 1.0, fade_in, dtype=np.float32))[idx[mask]]
                layer *= fade
            stem[dest : dest + n] += layer
        else:
            if overlap > 1:
                fade_out = np.sqrt(np.linspace(1.0, 0.0, overlap, dtype=np.float32))
                fade_in = np.sqrt(np.linspace(0.0, 1.0, overlap, dtype=np.float32))
                ov_s = max(place, start)
                ov_e = min(place + overlap, end, scene.start)
                if ov_e > ov_s:
                    stem[ov_s - start : ov_e - start] *= fade_out[ov_s - place : ov_e - place]
                fade = np.ones(n, dtype=np.float32)
                mask = idx < overlap
                fade[mask] = fade_in[idx[mask]]
                layer *= fade
            stem[dest : dest + n] += layer

    last = scenes[-1]
    fade_out_n = min(edge_fade, max(0, (last.end - last.start) // 2))
    if fade_out_n > 1:
        fo_s = last.end - fade_out_n
        inter_s = max(fo_s, start)
        inter_e = min(last.end, end)
        if inter_e > inter_s:
            fade = np.sqrt(np.linspace(1.0, 0.0, fade_out_n, dtype=np.float32))
            stem[inter_s - start : inter_e - start] *= fade[inter_s - fo_s : inter_e - fo_s]
    return stem


def underscore_presence_range(
    bed_window: np.ndarray,
    *,
    pad: int,
    out_len: int,
    sample_rate: int,
) -> np.ndarray:
    """Apply `_underscore_presence` to a padded window and return the interior slice."""
    kernel = min(128, max(16, sample_rate // 400))
    window = bed_window.astype(np.float64)
    low = np.convolve(window, np.ones(kernel) / kernel, mode="same")
    present = window + 0.55 * (window - low)
    return present[pad : pad + out_len].astype(np.float32)


def smooth_gain_envelope_range(
    envelope_window: np.ndarray,
    *,
    out_len: int,
    sample_rate: int,
) -> np.ndarray:
    kernel = max(3, int(BED_ENVELOPE_SECONDS * sample_rate))
    if kernel % 2 == 0:
        kernel += 1
    window = np.ones(kernel, dtype=np.float64) / kernel
    smoothed = np.convolve(envelope_window.astype(np.float64), window, mode="valid")
    return smoothed[:out_len].astype(np.float32)


def _underscore_pad(sample_rate: int) -> int:
    kernel = min(128, max(16, sample_rate // 400))
    return kernel // 2


def _envelope_pad(sample_rate: int) -> int:
    kernel = max(3, int(BED_ENVELOPE_SECONDS * sample_rate))
    if kernel % 2 == 0:
        kernel += 1
    return kernel // 2


def _neighbor_window(
    total: int,
    start: int,
    end: int,
    pad: int,
    fill_edge: bool,
    loader: Callable[[int, int], np.ndarray],
    fill_value: float = 0.0,
) -> tuple[np.ndarray, int]:
    lo = start - pad
    hi = end + pad
    window = np.full(hi - lo, fill_value, dtype=np.float32)
    src_lo = max(0, lo)
    src_hi = min(total, hi)
    if src_hi > src_lo:
        window[src_lo - lo : src_hi - lo] = loader(src_lo, src_hi)
    if fill_edge:
        if lo < 0 and total > 0:
            window[: src_lo - lo] = window[src_lo - lo]
        if hi > total and total > 0:
            window[src_hi - lo :] = window[src_hi - lo - 1]
    return window, pad


def build_chapter_mix_plan(
    *,
    chapter_id: uuid.UUID,
    chapter_index: int,
    lines: Sequence[StitchLineInput],
    sample_rate: int = MASTER_SAMPLE_RATE,
    soundscape_mode: str = "clean",
    bed_cache: dict[bytes, np.ndarray] | None = None,
    line_wav_loader: LineWavLoader | None = None,
    keep_line_wavs: bool = True,
) -> ChapterMixPlan:
    """Decode line timing, pauses, beds, and voice RMS without keeping chapter PCM."""
    wav_cache = bed_cache if bed_cache is not None else {}
    layouts: list[_LineLayout] = []
    regions: list[_BedRegion] = []
    manifest_lines: list[SyncManifestLine] = []
    cursor = 0
    voice_sumsq = 0.0
    voice_count = 0

    ordered = _sorted_lines(lines)
    if not ordered:
        voice_pcm = generate_room_tone_samples(250, sample_rate=sample_rate, seed=0)
        cursor = int(voice_pcm.size)
        manifest = ChapterSyncManifest(
            chapter_id=chapter_id,
            chapter_index=chapter_index,
            duration_ms=round(cursor * 1000 / sample_rate),
            soundscape_mode=soundscape_mode,
            lines=[],
        )
        return ChapterMixPlan([], [], [], manifest, cursor, sample_rate, soundscape_mode, 0.0, 0)

    for line in ordered:
        wav_bytes = _ensure_line_wav(line, line_wav_loader)
        normalized = normalize_wav_ebu_r128(wav_bytes, sample_rate=sample_rate)
        pause_ms = line.pause_after_ms
        sfx_timing = "after"
        if soundscape_mode == "audio_drama" and line.sfx_wav_bytes:
            sfx_pcm = _decode_wav_to_sr(line.sfx_wav_bytes, sample_rate)
            cue = line.sfx_cue or {}
            sfx_timing = str(cue.get("timing") or "after")
            if sfx_timing in {"before", "after"}:
                sfx_ms = round(sfx_pcm.size * 1000 / sample_rate)
                pause_ms = max(pause_ms, sfx_ms)
            del sfx_pcm

        start_ms = round(cursor * 1000 / sample_rate)
        clip_samples = int(normalized.size)
        end_ms = round((cursor + clip_samples) * 1000 / sample_rate)
        voice_sumsq += float(np.sum(np.square(normalized, dtype=np.float64)))
        voice_count += clip_samples
        voice_start = cursor
        cursor += clip_samples
        voice_end = cursor
        if pause_ms > 0:
            room_tone = generate_room_tone_samples(
                pause_ms,
                sample_rate=sample_rate,
                seed=line.line_index,
            )
            cursor += int(room_tone.size)
            del room_tone
        del normalized

        bgm_src: np.ndarray | None = None
        amb_src: np.ndarray | None = None
        bgm_key: bytes | None = None
        amb_key: bytes | None = None
        if soundscape_mode == "audio_drama":
            bgm_src, bgm_key = _decode_wav_cached(wav_cache, line.bgm_wav_bytes, sample_rate)
            amb_src, amb_key = _decode_wav_cached(wav_cache, line.ambience_wav_bytes, sample_rate)
        regions.append(
            _BedRegion(
                start=voice_start,
                end=cursor,
                bgm=bgm_src,
                amb=amb_src,
                bgm_key=bgm_key,
                amb_key=amb_key,
            )
        )
        layouts.append(
            _LineLayout(
                line=line,
                voice_start=voice_start,
                voice_end=voice_end,
                region_end=cursor,
                pause_ms=pause_ms,
                sfx_timing=sfx_timing,
                start_ms=start_ms,
                end_ms=end_ms,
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
        _release_line_wav(line, keep_loaded=keep_line_wavs)

    scenes = _merge_bed_scenes(regions) if soundscape_mode == "audio_drama" else []
    manifest = ChapterSyncManifest(
        chapter_id=chapter_id,
        chapter_index=chapter_index,
        duration_ms=round(cursor * 1000 / sample_rate),
        soundscape_mode=soundscape_mode,
        lines=manifest_lines,
    )
    return ChapterMixPlan(
        layouts,
        regions,
        scenes,
        manifest,
        cursor,
        sample_rate,
        soundscape_mode,
        voice_sumsq,
        voice_count,
    )


def render_voice_range(
    plan: ChapterMixPlan,
    start: int,
    end: int,
    *,
    line_wav_loader: LineWavLoader | None = None,
    keep_line_wavs: bool = True,
) -> tuple[np.ndarray, np.ndarray]:
    """Rebuild voice PCM and speaking mask for [start, end) from line clips."""
    voice = np.zeros(max(0, end - start), dtype=np.float32)
    speaking = np.zeros(max(0, end - start), dtype=np.float32)
    if not plan.layouts:
        tone = generate_room_tone_samples(250, sample_rate=plan.sample_rate, seed=0)
        sl = tone[start:end]
        voice[: sl.size] = sl
        return voice, speaking

    for layout in plan.layouts:
        if layout.region_end <= start or layout.voice_start >= end:
            continue
        line = layout.line
        loaded_here = False
        if layout.voice_end > start and layout.voice_start < end:
            if not line.wav_bytes:
                loaded_here = True
            wav_bytes = _ensure_line_wav(line, line_wav_loader)
            normalized = normalize_wav_ebu_r128(wav_bytes, sample_rate=plan.sample_rate)
            src_lo = max(layout.voice_start, start)
            src_hi = min(layout.voice_end, end)
            voice[src_lo - start : src_hi - start] = normalized[
                src_lo - layout.voice_start : src_hi - layout.voice_start
            ]
            speaking[src_lo - start : src_hi - start] = 1.0
            del normalized
        if layout.pause_ms > 0 and layout.region_end > start and layout.voice_end < end:
            room = generate_room_tone_samples(
                layout.pause_ms,
                sample_rate=plan.sample_rate,
                seed=line.line_index,
            )
            src_lo = max(layout.voice_end, start)
            src_hi = min(layout.region_end, end)
            if src_hi > src_lo:
                voice[src_lo - start : src_hi - start] = room[
                    src_lo - layout.voice_end : src_hi - layout.voice_end
                ]
            del room
        if loaded_here:
            _release_line_wav(line, keep_loaded=keep_line_wavs)
    return voice, speaking


def speaking_mask_range(plan: ChapterMixPlan, start: int, end: int) -> np.ndarray:
    speaking = np.zeros(max(0, end - start), dtype=np.float32)
    for layout in plan.layouts:
        src_lo = max(layout.voice_start, start)
        src_hi = min(layout.voice_end, end)
        if src_hi > src_lo:
            speaking[src_lo - start : src_hi - start] = 1.0
    return speaking


def _load_line_wavs_for_range(
    plan: ChapterMixPlan,
    start: int,
    end: int,
    pad: int,
    loader: LineWavLoader | None,
) -> list[StitchLineInput]:
    lo = max(0, start - pad)
    hi = min(plan.total_samples, end + pad)
    loaded: list[StitchLineInput] = []
    for layout in plan.layouts:
        if layout.region_end <= lo or layout.voice_start >= hi:
            continue
        line = layout.line
        if line.wav_bytes:
            continue
        line.wav_bytes = _ensure_line_wav(line, loader)
        loaded.append(line)
    return loaded


def _release_loaded_line_wavs(lines: Sequence[StitchLineInput]) -> None:
    for line in lines:
        line.wav_bytes = b""


def _sfx_events_for_range(
    plan: ChapterMixPlan,
    start: int,
    end: int,
) -> list[_SfxEvent]:
    events: list[_SfxEvent] = []
    if plan.soundscape_mode != "audio_drama":
        return events
    for layout in plan.layouts:
        line = layout.line
        if not line.sfx_wav_bytes:
            continue
        sfx_pcm = _decode_wav_to_sr(line.sfx_wav_bytes, plan.sample_rate)
        gain = 10.0 ** (SFX_UNDER_DB / 20.0) if layout.sfx_timing == "under" else 0.35
        if layout.sfx_timing == "before":
            sfx_at = layout.voice_start - int(sfx_pcm.size)
        elif layout.sfx_timing == "under":
            sfx_at = layout.voice_start
        else:
            sfx_at = layout.voice_end
        sfx_at = max(0, sfx_at)
        sfx_end = sfx_at + int(sfx_pcm.size)
        if sfx_end <= start or sfx_at >= end:
            del sfx_pcm
            continue
        events.append(_SfxEvent(at=sfx_at, pcm=sfx_pcm, gain=gain))
    return events


def _bed_rms_and_gain(
    plan: ChapterMixPlan,
    batch_line_count: int = MIX_BATCH_LINE_COUNT,
) -> float:
    if plan.soundscape_mode != "audio_drama" or plan.voice_count <= 0:
        return 1.0
    voice_rms = math_sqrt(plan.voice_sumsq / plan.voice_count)
    bed_sumsq = 0.0
    bed_count = 0
    playheads = _scene_start_playheads(plan.scenes, plan.sample_rate)
    pad = _underscore_pad(plan.sample_rate)
    batch_samples = _batch_sample_windows(plan, batch_line_count)
    for start, end in batch_samples:
        window, used_pad = _neighbor_window(
            plan.total_samples,
            start,
            end,
            pad,
            fill_edge=False,
            loader=lambda lo, hi: render_bed_range(
                plan.scenes,
                lo,
                hi,
                plan.sample_rate,
                playheads_at_scene_start=playheads,
            ),
        )
        bed = underscore_presence_range(
            window,
            pad=used_pad,
            out_len=end - start,
            sample_rate=plan.sample_rate,
        )
        speaking = speaking_mask_range(plan, start, end)
        mask = speaking > 0.5
        if np.any(mask):
            bed_sumsq += float(np.sum(np.square(bed[mask], dtype=np.float64)))
            bed_count += int(np.count_nonzero(mask))
        del window, bed, speaking
    if bed_count <= 0 or voice_rms <= 1e-12:
        return 1.0
    bed_rms = math_sqrt(bed_sumsq / bed_count)
    if bed_rms <= 1e-12:
        return 1.0
    target = voice_rms * (10.0 ** (BGM_DUCK_DB / 20.0))
    return float(target / bed_rms)


def math_sqrt(value: float) -> float:
    return float(np.sqrt(value))


def _batch_sample_windows(
    plan: ChapterMixPlan,
    batch_line_count: int = MIX_BATCH_LINE_COUNT,
) -> list[tuple[int, int]]:
    if not plan.layouts:
        return [(0, plan.total_samples)]
    windows: list[tuple[int, int]] = []
    layouts = plan.layouts
    size = max(1, int(batch_line_count))
    for i in range(0, len(layouts), size):
        group = layouts[i : i + size]
        windows.append((group[0].voice_start, group[-1].region_end))
    return windows


def mix_range(
    plan: ChapterMixPlan,
    start: int,
    end: int,
    *,
    bed_gain: float,
    playheads_at_scene_start: Sequence[dict[bytes, int]] | None = None,
    line_wav_loader: LineWavLoader | None = None,
    keep_line_wavs: bool = True,
) -> tuple[np.ndarray, np.ndarray | None]:
    loaded = _load_line_wavs_for_range(
        plan,
        start,
        end,
        _envelope_pad(plan.sample_rate),
        line_wav_loader,
    )
    voice, speaking = render_voice_range(
        plan,
        start,
        end,
        line_wav_loader=line_wav_loader,
        keep_line_wavs=keep_line_wavs,
    )
    if plan.soundscape_mode != "audio_drama":
        if not keep_line_wavs:
            _release_loaded_line_wavs(loaded)
        return voice, None

    playheads = (
        list(playheads_at_scene_start)
        if playheads_at_scene_start is not None
        else _scene_start_playheads(plan.scenes, plan.sample_rate)
    )
    u_pad = _underscore_pad(plan.sample_rate)
    e_pad = _envelope_pad(plan.sample_rate)
    bed_window, used_pad = _neighbor_window(
        plan.total_samples,
        start,
        end,
        u_pad,
        fill_edge=False,
        loader=lambda lo, hi: render_bed_range(
            plan.scenes,
            lo,
            hi,
            plan.sample_rate,
            playheads_at_scene_start=playheads,
        ),
    )
    bed = underscore_presence_range(
        bed_window,
        pad=used_pad,
        out_len=end - start,
        sample_rate=plan.sample_rate,
    )
    bed *= np.float32(bed_gain)

    swell = 10.0 ** (BGM_PAUSE_SWELL_DB / 20.0)

    def _envelope_loader(lo: int, hi: int) -> np.ndarray:
        mask = speaking_mask_range(plan, lo, hi)
        return np.where(mask > 0.5, 1.0, swell).astype(np.float32)

    env_window, _ = _neighbor_window(
        plan.total_samples,
        start,
        end,
        e_pad,
        fill_edge=True,
        loader=_envelope_loader,
        fill_value=1.0,
    )
    bed *= smooth_gain_envelope_range(
        env_window,
        out_len=end - start,
        sample_rate=plan.sample_rate,
    )
    mixed = voice + bed
    for event in _sfx_events_for_range(plan, start, end):
        src_lo = max(event.at, start)
        src_hi = min(event.at + int(event.pcm.size), end)
        if src_hi <= src_lo:
            continue
        mixed[src_lo - start : src_hi - start] += (
            event.pcm[src_lo - event.at : src_hi - event.at] * event.gain
        )
    del voice, speaking, bed_window, env_window
    if not keep_line_wavs:
        _release_loaded_line_wavs(loaded)
        pad = _envelope_pad(plan.sample_rate)
        for layout in plan.layouts:
            overlaps = layout.region_end > start - pad and layout.voice_start < end + pad
            if overlaps:
                layout.line.wav_bytes = b""
    return mixed, bed


def mix_chapter_pcm_batched(
    *,
    chapter_id: uuid.UUID,
    chapter_index: int,
    lines: Sequence[StitchLineInput],
    sample_rate: int = MASTER_SAMPLE_RATE,
    soundscape_mode: str = "clean",
    batch_line_count: int = MIX_BATCH_LINE_COUNT,
    line_wav_loader: LineWavLoader | None = None,
    keep_line_wavs: bool = True,
) -> tuple[np.ndarray, ChapterSyncManifest, np.ndarray | None]:
    """Mix a chapter in line batches and concatenate for callers that need full PCM."""
    bed_cache: dict[bytes, np.ndarray] = {}
    plan = build_chapter_mix_plan(
        chapter_id=chapter_id,
        chapter_index=chapter_index,
        lines=lines,
        sample_rate=sample_rate,
        soundscape_mode=soundscape_mode,
        bed_cache=bed_cache,
        line_wav_loader=line_wav_loader,
        keep_line_wavs=keep_line_wavs,
    )
    bed_gain = _bed_rms_and_gain(plan, batch_line_count)
    playheads = _scene_start_playheads(plan.scenes, plan.sample_rate)
    mixed_parts: list[np.ndarray] = []
    bgm_parts: list[np.ndarray] = []
    peak = 0.0
    for start, end in _batch_sample_windows(plan, batch_line_count):
        mixed, bed = mix_range(
            plan,
            start,
            end,
            bed_gain=bed_gain,
            playheads_at_scene_start=playheads,
            line_wav_loader=line_wav_loader,
            keep_line_wavs=keep_line_wavs,
        )
        if mixed.size:
            peak = max(peak, float(np.max(np.abs(mixed))))
        mixed_parts.append(mixed)
        if bed is not None:
            bgm_parts.append(bed)
        gc.collect()

    mixed_pcm = (
        np.concatenate(mixed_parts) if mixed_parts else np.zeros(0, dtype=np.float32)
    )
    bgm_stem = np.concatenate(bgm_parts) if bgm_parts else None
    ceiling = 10.0 ** (CEILING_DBTP / 20.0)
    if plan.soundscape_mode == "audio_drama" and peak > ceiling and peak > 0.0:
        scale = ceiling / peak
        mixed_pcm *= scale
        if bgm_stem is not None:
            bgm_stem *= scale
    return mixed_pcm, plan.manifest, bgm_stem


def mix_chapter_to_batch_wavs(
    *,
    chapter_id: uuid.UUID,
    chapter_index: int,
    lines: Sequence[StitchLineInput],
    output_dir: Path,
    sample_rate: int = MASTER_SAMPLE_RATE,
    soundscape_mode: str = "clean",
    batch_line_count: int = MIX_BATCH_LINE_COUNT,
    on_batch_saved: BatchSavedHook | None = None,
    persist_batch: Callable[[int, str, bytes], None] | None = None,
    line_wav_loader: LineWavLoader | None = None,
    keep_line_wavs: bool = True,
) -> tuple[list[Path], list[Path], ChapterSyncManifest]:
    """Mix each line batch, write it to disk immediately, and drop the PCM."""
    bed_cache: dict[bytes, np.ndarray] = {}
    plan = build_chapter_mix_plan(
        chapter_id=chapter_id,
        chapter_index=chapter_index,
        lines=lines,
        sample_rate=sample_rate,
        soundscape_mode=soundscape_mode,
        bed_cache=bed_cache,
        line_wav_loader=line_wav_loader,
        keep_line_wavs=keep_line_wavs,
    )
    bed_gain = _bed_rms_and_gain(plan, batch_line_count)
    playheads = _scene_start_playheads(plan.scenes, plan.sample_rate)
    windows = _batch_sample_windows(plan, batch_line_count)
    mixed_paths: list[Path] = []
    bgm_paths: list[Path] = []
    peak = 0.0

    # Mix and persist each batch immediately so later batches never share RAM
    # with finished chapter audio. Peak ceiling is applied later, one batch at a time.
    for batch_index, (start, end) in enumerate(windows):
        mixed, bed = mix_range(
            plan,
            start,
            end,
            bed_gain=bed_gain,
            playheads_at_scene_start=playheads,
            line_wav_loader=line_wav_loader,
            keep_line_wavs=keep_line_wavs,
        )
        if mixed.size:
            peak = max(peak, float(np.max(np.abs(mixed))))
        mix_path = output_dir / f"mix_{batch_index:03d}.wav"
        write_pcm_wav(mix_path, mixed, sample_rate)
        mixed_paths.append(mix_path)
        if persist_batch is not None:
            persist_batch(batch_index, "mix", mix_path.read_bytes())
        if bed is not None:
            bgm_path = output_dir / f"bgm_{batch_index:03d}.wav"
            write_pcm_wav(bgm_path, bed, sample_rate)
            bgm_paths.append(bgm_path)
            if persist_batch is not None:
                persist_batch(batch_index, "bgm", bgm_path.read_bytes())
        if on_batch_saved is not None:
            on_batch_saved(batch_index, len(windows))
        del mixed, bed
        gc.collect()

    ceiling = 10.0 ** (CEILING_DBTP / 20.0)
    scale = 1.0
    if plan.soundscape_mode == "audio_drama" and peak > ceiling and peak > 0.0:
        scale = ceiling / peak
        for path in [*mixed_paths, *bgm_paths]:
            pcm = read_pcm_wav(path)
            pcm *= np.float32(scale)
            write_pcm_wav(path, pcm, sample_rate)
            del pcm
            gc.collect()
        if persist_batch is not None:
            for batch_index, path in enumerate(mixed_paths):
                persist_batch(batch_index, "mix", path.read_bytes())
            for batch_index, path in enumerate(bgm_paths):
                persist_batch(batch_index, "bgm", path.read_bytes())

    return mixed_paths, bgm_paths, plan.manifest
