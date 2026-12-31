"""Ensure LoRA dataset clips have transcripts the VoxCPM trainer can consume."""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Awaitable, Callable
from pathlib import PurePosixPath
from typing import Literal

from app.services.storage import StorageBackend
from app.services.voice_tagger import transcribe_reference_clip

_DATASET_WAV = re.compile(r"/dataset/(\d{3})\.wav$")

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
