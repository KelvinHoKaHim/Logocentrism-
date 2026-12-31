"""WAV-only LoRA datasets get transcripts before the training pod runs."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Literal

import pytest

from app.services.lora_dataset import ensure_dataset_clip_transcripts
from app.services.storage import LocalDiskStorageBackend, voice_dataset_clip_key


@pytest.mark.asyncio
async def test_ensure_dataset_clip_transcripts_writes_sidecars(tmp_path: Path) -> None:
    storage = LocalDiskStorageBackend(tmp_path / "store", public_base_url="http://testserver")
    voice_id = uuid.uuid4()
    for idx in range(5):
        storage.put_bytes(
            voice_dataset_clip_key(voice_id, idx),
            b"RIFFWAV",
            content_type="audio/wav",
        )

    seen = {"n": 0}

    async def _transcribe(wav_bytes: bytes) -> tuple[str, Literal["en", "zh", "yue"]]:
        del wav_bytes
        seen["n"] += 1
        return f"clip-{seen['n']}", "en"

    mapping = await ensure_dataset_clip_transcripts(
        storage, voice_id, transcribe=_transcribe
    )
    assert len(mapping) == 5
    assert storage.get_bytes(f"voices/{voice_id}/dataset/000.txt").decode() == "clip-1"
    catalog = json.loads(storage.get_bytes(f"voices/{voice_id}/dataset/transcripts.json"))
    assert catalog["000.wav"] == "clip-1"

    again = await ensure_dataset_clip_transcripts(
        storage, voice_id, transcribe=_transcribe
    )
    assert again["000.wav"] == "clip-1"
    assert seen["n"] == 5
