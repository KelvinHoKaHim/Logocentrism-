"""Ensure LoRA dataset clips have transcripts the VoxCPM trainer can consume."""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Awaitable, Callable
from pathlib import PurePosixPath
from typing import Literal

from app.services.storage import (
    StorageBackend,
    voice_dataset_clip_key,
    voice_dataset_transcript_key,
)
from app.services.voice_tagger import (
    split_speech_samples,
    transcribe_reference_clip,
    wav_duration_seconds,
)

_DATASET_WAV = re.compile(r"/dataset/(\d{3})\.wav$")
_DATASET_TXT = re.compile(r"/dataset/(\d{3})\.txt$")
_LONG_CLIP_SECONDS = 8.5
_MAX_DATASET_CLIPS = 50

TranscribeFn = Callable[[bytes], Awaitable[tuple[str, Literal["en", "zh", "yue"]]]]


async def _default_transcribe(
    wav_bytes: bytes,
    *,
    lang_hint: Literal["en", "zh", "yue"] = "en",
) -> tuple[str, Literal["en", "zh", "yue"]]:
    return await transcribe_reference_clip(wav_bytes, lang_hint=lang_hint, llm_mode="mock")


async def ensure_dataset_clip_transcripts(
    storage: StorageBackend,
    voice_id: uuid.UUID | str,
    *,
    transcribe: TranscribeFn | None = None,
    lang_hint: Literal["en", "zh", "yue"] = "en",
) -> dict[str, str]:
    """Write `dataset/{idx}.txt` (+ transcripts.json) for every numbered WAV clip.

    Product uploads are WAV-only. Training requires a transcript per clip, so this
    fills missing sidecars from an ASR/LLM transcriber (mock text in LLM_MODE=mock).
    """
    prefix = f"voices/{voice_id}/dataset/"
    wav_keys = sorted(
        key for key in storage.list_keys_with_prefix(prefix) if _DATASET_WAV.search(key)
    )
    if not wav_keys:
        return {}

    async def _transcribe(wav_bytes: bytes) -> tuple[str, Literal["en", "zh", "yue"]]:
        if transcribe is not None:
            return await transcribe(wav_bytes)
        return await _default_transcribe(wav_bytes, lang_hint=lang_hint)

    mapping: dict[str, str] = {}
    for wav_key in wav_keys:
        txt_key = wav_key[:-4] + ".txt"
        if storage.object_exists(txt_key):
            mapping[PurePosixPath(wav_key).name] = (
                storage.get_bytes(txt_key).decode("utf-8").strip()
            )
            continue
        text, _lang = await _transcribe(storage.get_bytes(wav_key))
        text = text.strip()
        if not text:
            raise RuntimeError(f"Could not transcribe LoRA dataset clip {wav_key}.")
        storage.put_bytes(txt_key, text.encode("utf-8"), content_type="text/plain")
        mapping[PurePosixPath(wav_key).name] = text

    storage.put_bytes(
        f"{prefix}transcripts.json",
        json.dumps(mapping, ensure_ascii=False).encode("utf-8"),
        content_type="application/json",
    )
    return mapping


def replace_voice_dataset_clips(
    storage: StorageBackend,
    voice_id: uuid.UUID | str,
    clips: list[bytes],
    transcripts: list[str] | None = None,
) -> int:
    """Rewrite numbered dataset WAVs (and optional transcripts) for one voice."""
    prefix = f"voices/{voice_id}/dataset/"
    for key in storage.list_keys_with_prefix(prefix):
        if _DATASET_WAV.search(key) or _DATASET_TXT.search(key) or key.endswith("transcripts.json"):
            storage.delete_object(key)

    kept = clips[:_MAX_DATASET_CLIPS]
    for idx, wav_bytes in enumerate(kept):
        storage.put_bytes(
            voice_dataset_clip_key(voice_id, idx),
            wav_bytes,
            content_type="audio/wav",
        )
        if transcripts is not None and idx < len(transcripts) and transcripts[idx].strip():
            storage.put_bytes(
                voice_dataset_transcript_key(voice_id, idx),
                transcripts[idx].strip().encode("utf-8"),
                content_type="text/plain",
            )
    return len(kept)


def list_numbered_dataset_wav_keys(
    storage: StorageBackend,
    voice_id: uuid.UUID | str,
) -> list[str]:
    prefix = f"voices/{voice_id}/dataset/"
    return sorted(
        key for key in storage.list_keys_with_prefix(prefix) if _DATASET_WAV.search(key)
    )


def load_voice_dataset_clips(
    storage: StorageBackend,
    voice_id: uuid.UUID | str,
) -> list[tuple[bytes, str]]:
    clips: list[tuple[bytes, str]] = []
    for wav_key in list_numbered_dataset_wav_keys(storage, voice_id):
        txt_key = wav_key[:-4] + ".txt"
        transcript = (
            storage.get_bytes(txt_key).decode("utf-8").strip()
            if storage.object_exists(txt_key)
            else ""
        )
        clips.append((storage.get_bytes(wav_key), transcript))
    return clips


def expand_long_dataset_clips(
    storage: StorageBackend,
    voice_id: uuid.UUID | str,
) -> int:
    """Split any dataset WAV longer than the short training window into several samples."""
    prefix = f"voices/{voice_id}/dataset/"
    wav_keys = sorted(
        key for key in storage.list_keys_with_prefix(prefix) if _DATASET_WAV.search(key)
    )
    if not wav_keys:
        return 0

    rebuilt: list[tuple[bytes, str | None]] = []
    changed = False
    for wav_key in wav_keys:
        wav_bytes = storage.get_bytes(wav_key)
        txt_key = wav_key[:-4] + ".txt"
        existing_txt = (
            storage.get_bytes(txt_key).decode("utf-8").strip()
            if storage.object_exists(txt_key)
            else None
        )
        try:
            duration_s = wav_duration_seconds(wav_bytes)
        except Exception:
            rebuilt.append((wav_bytes, existing_txt or None))
            continue
        if duration_s > _LONG_CLIP_SECONDS:
            samples = split_speech_samples(wav_bytes)
            if len(samples) > 1:
                changed = True
                rebuilt.extend((sample_wav, None) for sample_wav, _ms in samples)
                continue
        rebuilt.append((wav_bytes, existing_txt or None))

    if not changed:
        return len(wav_keys)

    rebuilt = rebuilt[:_MAX_DATASET_CLIPS]
    replace_voice_dataset_clips(
        storage,
        voice_id,
        [wav for wav, _txt in rebuilt],
        [txt or "" for _wav, txt in rebuilt],
    )
    return len(rebuilt)
