"""Idempotent starter voice and Sound Vault seed data (EN / ZH / YUE)."""

import asyncio
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import SoundVaultAsset, Voice
from app.db.session import create_db_engine

STARTER_VOICES: list[dict[str, Any]] = [
    {
        "id": uuid.UUID("00000000-0000-4000-8000-000000000101"),
        "name": "Arthur Pendelton",
        "is_starter": True,
        "model_type": "lora_voxcpm2",
        "training_status": "ready",
        "ref_wav_r2_key": "voices/00000000-0000-4000-8000-000000000101/emotions/neutral.wav",
        "lora_r2_key": "voices/00000000-0000-4000-8000-000000000101/lora/v1/adapter.safetensors",
        "lora_version": 1,
        "voice_design_prompt": None,
        "profile_json": {
            "gender": "male",
            "age_group": "mature",
            "languages_detected": ["en"],
            "accent_dialect": "British RP",
            "timbre_tags": ["resonant", "warm", "measured"],
            "delivery_style": "classic_documentary",
            "summary": (
                "Mature British baritone suited for non-fiction narration "
                "and classic literary prose."
            ),
        },
    },
    {
        "id": uuid.UUID("00000000-0000-4000-8000-000000000102"),
        "name": "Clara Vance",
        "is_starter": True,
        "model_type": "lora_voxcpm2",
        "training_status": "ready",
        "ref_wav_r2_key": "voices/00000000-0000-4000-8000-000000000102/emotions/neutral.wav",
        "lora_r2_key": "voices/00000000-0000-4000-8000-000000000102/lora/v1/adapter.safetensors",
        "lora_version": 1,
        "voice_design_prompt": None,
        "profile_json": {
            "gender": "female",
            "age_group": "young",
            "languages_detected": ["en"],
            "accent_dialect": "General American",
            "timbre_tags": ["crisp", "expressive", "bright"],
            "delivery_style": "intimate_storyteller",
            "summary": (
                "Clear young American voice adaptable across brisk dialogue "
                "and emotional fiction scenes."
            ),
        },
    },
    {
        "id": uuid.UUID("00000000-0000-4000-8000-000000000103"),
        "name": "Chi-Yuen Chan (陳志遠)",
        "is_starter": True,
        "model_type": "lora_voxcpm2",
        "training_status": "ready",
        "ref_wav_r2_key": "voices/00000000-0000-4000-8000-000000000103/emotions/neutral.wav",
        "lora_r2_key": "voices/00000000-0000-4000-8000-000000000103/lora/v1/adapter.safetensors",
        "lora_version": 1,
        "voice_design_prompt": None,
        "profile_json": {
            "gender": "male",
            "age_group": "middle_aged",
            "languages_detected": ["yue", "en"],
            "accent_dialect": "Hong Kong Cantonese",
            "timbre_tags": ["deep", "warm", "slightly_raspy"],
            "delivery_style": "restrained_authoritative",
            "summary": (
                "Mid-40s calm Hong Kong male voice suited for reflective narration "
                "or seasoned leads."
            ),
        },
    },
    {
        "id": uuid.UUID("00000000-0000-4000-8000-000000000104"),
        "name": "Hiu-Tung Lam (林曉彤)",
        "is_starter": True,
        "model_type": "lora_voxcpm2",
        "training_status": "ready",
        "ref_wav_r2_key": "voices/00000000-0000-4000-8000-000000000104/emotions/neutral.wav",
        "lora_r2_key": "voices/00000000-0000-4000-8000-000000000104/lora/v1/adapter.safetensors",
        "lora_version": 1,
        "voice_design_prompt": None,
        "profile_json": {
            "gender": "female",
            "age_group": "young",
            "languages_detected": ["yue", "en"],
            "accent_dialect": "Hong Kong Cantonese",
            "timbre_tags": ["clear", "agile", "warm"],
            "delivery_style": "conversational_expressive",
            "summary": (
                "Natural young Hong Kong voice handling literary Cantonese "
                "and code-switched dialogue cleanly."
            ),
        },
    },
    {
        "id": uuid.UUID("00000000-0000-4000-8000-000000000105"),
        "name": "Mingxuan Zhou (周明軒)",
        "is_starter": True,
        "model_type": "lora_voxcpm2",
        "training_status": "ready",
        "ref_wav_r2_key": "voices/00000000-0000-4000-8000-000000000105/emotions/neutral.wav",
        "lora_r2_key": "voices/00000000-0000-4000-8000-000000000105/lora/v1/adapter.safetensors",
        "lora_version": 1,
        "voice_design_prompt": None,
        "profile_json": {
            "gender": "male",
            "age_group": "mature",
            "languages_detected": ["zh"],
            "accent_dialect": "Standard Mandarin",
            "timbre_tags": ["rich", "steady", "grounded"],
            "delivery_style": "editorial_narrator",
            "summary": (
                "Composed Mandarin baritone crafted for history, essays, "
                "and dramatic fiction narration."
            ),
        },
    },
    {
        "id": uuid.UUID("00000000-0000-4000-8000-000000000106"),
        "name": "Wanqing Su (蘇婉清)",
        "is_starter": True,
        "model_type": "zero_shot",
        "training_status": "ready",
        "ref_wav_r2_key": "voices/00000000-0000-4000-8000-000000000106/emotions/neutral.wav",
        "lora_r2_key": None,
        "lora_version": 0,
        "voice_design_prompt": None,
        "profile_json": {
            "gender": "female",
            "age_group": "young",
            "languages_detected": ["zh", "en"],
            "accent_dialect": "Standard Mandarin",
            "timbre_tags": ["soft", "lyrical", "intimate"],
            "delivery_style": "gentle_storyteller",
            "summary": (
                "Gentle bilingual Mandarin-English voice ideal for literary fiction "
                "and reflective passages."
            ),
        },
    },
]

SOUND_VAULT_SEED: list[dict[str, Any]] = [
    {
        "id": uuid.UUID("00000000-0000-4000-8000-00000000b001"),
        "asset_type": "bgm",
        "canonical_tag": "noir_tension",
        "mood_or_category": "tension",
        "r2_wav_key": "sound_vault/bgm/noir_tension.wav",
        "duration_ms": 32000,
        "tags": ["noir", "drama"],
    },
    {
        "id": uuid.UUID("00000000-0000-4000-8000-00000000b002"),
        "asset_type": "bgm",
        "canonical_tag": "calm_reflection",
        "mood_or_category": "calm",
        "r2_wav_key": "sound_vault/bgm/calm_reflection.wav",
        "duration_ms": 32000,
        "tags": ["calm", "narration"],
    },
    {
        "id": uuid.UUID("00000000-0000-4000-8000-00000000b003"),
        "asset_type": "bgm",
        "canonical_tag": "warm_intimate",
        "mood_or_category": "warm",
        "r2_wav_key": "sound_vault/bgm/warm_intimate.wav",
        "duration_ms": 28000,
        "tags": ["warm", "romance"],
    },
    {
        "id": uuid.UUID("00000000-0000-4000-8000-00000000a001"),
        "asset_type": "ambience",
        "canonical_tag": "rain_on_window",
        "mood_or_category": "rain",
        "r2_wav_key": "sound_vault/ambience/rain_on_window.wav",
        "duration_ms": 30000,
        "tags": ["rain", "interior"],
    },
    {
        "id": uuid.UUID("00000000-0000-4000-8000-00000000a002"),
        "asset_type": "ambience",
        "canonical_tag": "harbor_night",
        "mood_or_category": "waterfront",
        "r2_wav_key": "sound_vault/ambience/harbor_night.wav",
        "duration_ms": 30000,
        "tags": ["harbor", "night"],
    },
    {
        "id": uuid.UUID("00000000-0000-4000-8000-00000000a003"),
        "asset_type": "ambience",
        "canonical_tag": "cafe_interior",
        "mood_or_category": "urban",
        "r2_wav_key": "sound_vault/ambience/cafe_interior.wav",
        "duration_ms": 30000,
        "tags": ["cafe", "crowd"],
    },
    {
        "id": uuid.UUID("00000000-0000-4000-8000-00000000f001"),
        "asset_type": "sfx",
        "canonical_tag": "heavy wooden door creaking open",
        "mood_or_category": "foley",
        "r2_wav_key": "sound_vault/sfx/heavy_wooden_door_creaking_open.wav",
        "duration_ms": 1800,
        "tags": ["door", "creak"],
    },
    {
        "id": uuid.UUID("00000000-0000-4000-8000-00000000f002"),
        "asset_type": "sfx",
        "canonical_tag": "footsteps on wet pavement",
        "mood_or_category": "foley",
        "r2_wav_key": "sound_vault/sfx/footsteps_on_wet_pavement.wav",
        "duration_ms": 1400,
        "tags": ["footsteps", "rain"],
    },
    {
        "id": uuid.UUID("00000000-0000-4000-8000-00000000f003"),
        "asset_type": "sfx",
        "canonical_tag": "distant thunder",
        "mood_or_category": "weather",
        "r2_wav_key": "sound_vault/sfx/distant_thunder.wav",
        "duration_ms": 2200,
        "tags": ["thunder", "weather"],
    },
]


async def seed_starter_voices(session: AsyncSession) -> list[Voice]:
    """Idempotently upsert the 6 starter voices (existing R2 ref WAVs are left in place)."""
    voices: list[Voice] = []
    for entry in STARTER_VOICES:
        voice_id: uuid.UUID = entry["id"]
        existing = await session.get(Voice, voice_id)
        fields = {
            "user_id": None,
            "name": entry["name"],
            "is_starter": entry["is_starter"],
            "model_type": entry["model_type"],
            "training_status": entry["training_status"],
            "ref_wav_r2_key": entry["ref_wav_r2_key"],
            "lora_r2_key": entry["lora_r2_key"],
            "lora_version": entry["lora_version"],
            "voice_design_prompt": entry["voice_design_prompt"],
            "profile_json": entry["profile_json"],
        }
        if existing is None:
            voice = Voice(id=voice_id, **fields)
            session.add(voice)
        else:
            voice = existing
            for key, value in fields.items():
                setattr(voice, key, value)
        voices.append(voice)
    await session.flush()
    return voices


async def seed_sound_vault(session: AsyncSession) -> list[SoundVaultAsset]:
    """Idempotently upsert curated Sound Vault catalog entries."""
    assets: list[SoundVaultAsset] = []
    for entry in SOUND_VAULT_SEED:
        existing = await session.get(SoundVaultAsset, entry["id"])
        fields = {
            "asset_type": entry["asset_type"],
            "canonical_tag": entry["canonical_tag"],
            "mood_or_category": entry["mood_or_category"],
            "r2_wav_key": entry["r2_wav_key"],
            "duration_ms": entry["duration_ms"],
            "is_generated": False,
            "tags": entry["tags"],
        }
        if existing is None:
            stmt = select(SoundVaultAsset).where(
                SoundVaultAsset.asset_type == entry["asset_type"],
                SoundVaultAsset.canonical_tag == entry["canonical_tag"],
            )
            existing = (await session.execute(stmt)).scalar_one_or_none()
        if existing is None:
            asset = SoundVaultAsset(id=entry["id"], **fields)
            session.add(asset)
        else:
            asset = existing
            for key, value in fields.items():
                setattr(asset, key, value)
        assets.append(asset)
    await session.flush()
    return assets


async def _main() -> None:
    engine = create_db_engine()
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            async with session.begin():
                seeded = await seed_starter_voices(session)
                vault = await seed_sound_vault(session)
                print(f"Seeded {len(seeded)} starter voices and {len(vault)} sound vault assets.")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(_main())
