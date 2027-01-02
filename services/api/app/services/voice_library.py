"""Owner-only edits for custom voices: samples, transcripts, and deletion."""

from __future__ import annotations

import uuid
from typing import Literal

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Character, Job, Voice
from app.services.lora_dataset import (
    ensure_dataset_clip_transcripts,
    load_voice_dataset_clips,
    replace_voice_dataset_clips,
)
from app.services.storage import StorageBackend
from app.services.voice_tagger import (
    extract_clean_reference_clip,
    split_speech_samples,
    wav_duration_seconds,
)

_MAX_DATASET_CLIPS = 50
_VOICE_JOB_TYPES = frozenset({"voice_tag", "voice_lora_train"})


def can_manage_custom_voice(voice: Voice, user_id: uuid.UUID | None) -> bool:
    """Only the signed-in owner may edit or delete a non-starter voice."""
    if user_id is None or voice.is_starter:
        return False
    return voice.user_id == user_id


def delete_voice_storage(voice_id: uuid.UUID | str, storage: StorageBackend) -> None:
    """Remove ref, emotion, dataset, and LoRA files for one custom voice."""
    prefix = f"voices/{voice_id}/"
    for key in storage.list_keys_with_prefix(prefix):
        storage.delete_object(key)


async def delete_owned_voice(
    session: AsyncSession,
    *,
    voice_id: uuid.UUID,
    user_id: uuid.UUID,
    storage: StorageBackend,
) -> Voice | None:
    voice = await session.get(Voice, voice_id)
    if voice is None:
        return None
    if voice.is_starter:
        raise PermissionError("Starter voices cannot be deleted.")
    if voice.user_id != user_id:
        raise PermissionError("Forbidden.")

    characters = list(
        (
            await session.execute(
                select(Character).where(Character.assigned_voice_id == voice_id)
            )
        ).scalars()
    )
    for character in characters:
        character.assigned_voice_id = None

    await session.execute(
        delete(Job).where(
            Job.target_id == voice_id,
            Job.job_type.in_(tuple(_VOICE_JOB_TYPES)),
        )
    )
    delete_voice_storage(voice_id, storage)
    await session.delete(voice)
    await session.flush()
    return voice


def samples_from_upload(audio_bytes: bytes) -> list[bytes]:
    """Keep usable speech from an added sample, splitting long recordings when possible."""
    samples = split_speech_samples(audio_bytes)
    if samples:
        return [wav for wav, _ms in samples]
    wav, _ms = extract_clean_reference_clip(audio_bytes)
    return [wav]


async def append_voice_samples(
    storage: StorageBackend,
    voice_id: uuid.UUID | str,
    audio_bytes: bytes,
    *,
    transcribe,
    lang_hint: Literal["en", "zh", "yue"] = "en",
) -> int:
    existing = load_voice_dataset_clips(storage, voice_id)
    new_wavs = samples_from_upload(audio_bytes)
    if not new_wavs:
        raise ValueError("No usable speech was found in the added sample.")
    if len(existing) + len(new_wavs) > _MAX_DATASET_CLIPS:
        raise ValueError(
            "VoxCPM 2 LoRA training allows at most 50 dataset clips "
            f"(already have {len(existing)})."
        )
    replace_voice_dataset_clips(
        storage,
        voice_id,
        [wav for wav, _txt in existing] + new_wavs,
        [txt for _wav, txt in existing] + [""] * len(new_wavs),
    )
    await ensure_dataset_clip_transcripts(
        storage,
        voice_id,
        transcribe=transcribe,
        lang_hint=lang_hint,
    )
    return len(existing) + len(new_wavs)


async def remove_voice_sample(
    storage: StorageBackend,
    voice_id: uuid.UUID | str,
    clip_idx: int,
) -> int:
    existing = load_voice_dataset_clips(storage, voice_id)
    if clip_idx < 0 or clip_idx >= len(existing):
        raise IndexError("Sample not found.")
    kept = [item for idx, item in enumerate(existing) if idx != clip_idx]
    replace_voice_dataset_clips(
        storage,
        voice_id,
        [wav for wav, _txt in kept],
        [txt for _wav, txt in kept],
    )
    return len(kept)


def describe_voice_samples(
    storage: StorageBackend,
    voice_id: uuid.UUID | str,
) -> list[dict[str, object]]:
    described: list[dict[str, object]] = []
    for idx, (wav_bytes, transcript) in enumerate(load_voice_dataset_clips(storage, voice_id)):
        try:
            duration_ms = max(1, round(wav_duration_seconds(wav_bytes) * 1000.0))
        except Exception:
            duration_ms = 1
        described.append(
            {
                "clip_idx": idx,
                "duration_ms": duration_ms,
                "ref_text": transcript,
                "wav_bytes": wav_bytes,
            }
        )
    return described
