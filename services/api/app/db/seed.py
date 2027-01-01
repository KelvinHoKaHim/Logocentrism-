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
        "model_type": "zero_shot",
        "training_status": "ready",
        "ref_wav_r2_key": "voices/00000000-0000-4000-8000-000000000101/emotions/neutral.wav",
        "lora_r2_key": None,
        "lora_version": 0,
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
        "model_type": "zero_shot",
        "training_status": "ready",
        "ref_wav_r2_key": "voices/00000000-0000-4000-8000-000000000102/emotions/neutral.wav",
        "lora_r2_key": None,
        "lora_version": 0,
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
        "model_type": "zero_shot",
        "training_status": "ready",
        "ref_wav_r2_key": "voices/00000000-0000-4000-8000-000000000103/emotions/neutral.wav",
        "lora_r2_key": None,
        "lora_version": 0,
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
        "model_type": "zero_shot",
        "training_status": "ready",
        "ref_wav_r2_key": "voices/00000000-0000-4000-8000-000000000104/emotions/neutral.wav",
        "lora_r2_key": None,
        "lora_version": 0,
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
        "model_type": "zero_shot",
        "training_status": "ready",
        "ref_wav_r2_key": "voices/00000000-0000-4000-8000-000000000105/emotions/neutral.wav",
        "lora_r2_key": None,
        "lora_version": 0,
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
    {
        "id": uuid.UUID("00000000-0000-4000-8000-00000000b004"),
        "asset_type": "bgm",
        "canonical_tag": "mystery",
        "mood_or_category": "mystery",
        "r2_wav_key": "sound_vault/bgm/mystery.wav",
        "duration_ms": 32000,
        "tags": ["mystery", "drama"],
    },
    {
        "id": uuid.UUID("00000000-0000-4000-8000-00000000b005"),
        "asset_type": "bgm",
        "canonical_tag": "chase",
        "mood_or_category": "action",
        "r2_wav_key": "sound_vault/bgm/chase.wav",
        "duration_ms": 28000,
        "tags": ["action", "tension"],
    },
    {
        "id": uuid.UUID("00000000-0000-4000-8000-00000000b006"),
        "asset_type": "bgm",
        "canonical_tag": "melancholy",
        "mood_or_category": "sad",
        "r2_wav_key": "sound_vault/bgm/melancholy.wav",
        "duration_ms": 34000,
        "tags": ["sad", "reflection"],
    },
    {
        "id": uuid.UUID("00000000-0000-4000-8000-00000000b007"),
        "asset_type": "bgm",
        "canonical_tag": "hope",
        "mood_or_category": "hope",
        "r2_wav_key": "sound_vault/bgm/hope.wav",
        "duration_ms": 30000,
        "tags": ["hope", "warm"],
    },
    {
        "id": uuid.UUID("00000000-0000-4000-8000-00000000b008"),
        "asset_type": "bgm",
        "canonical_tag": "urban_night",
        "mood_or_category": "urban",
        "r2_wav_key": "sound_vault/bgm/urban_night.wav",
        "duration_ms": 32000,
        "tags": ["city", "night"],
    },
    {
        "id": uuid.UUID("00000000-0000-4000-8000-00000000b009"),
        "asset_type": "bgm",
        "canonical_tag": "pastoral",
        "mood_or_category": "calm",
        "r2_wav_key": "sound_vault/bgm/pastoral.wav",
        "duration_ms": 36000,
        "tags": ["rural", "calm"],
    },
    {
        "id": uuid.UUID("00000000-0000-4000-8000-00000000b010"),
        "asset_type": "bgm",
        "canonical_tag": "court_intrigue",
        "mood_or_category": "tension",
        "r2_wav_key": "sound_vault/bgm/court_intrigue.wav",
        "duration_ms": 30000,
        "tags": ["period", "intrigue"],
    },
    {
        "id": uuid.UUID("00000000-0000-4000-8000-00000000b011"),
        "asset_type": "bgm",
        "canonical_tag": "ocean_swell",
        "mood_or_category": "adventure",
        "r2_wav_key": "sound_vault/bgm/ocean_swell.wav",
        "duration_ms": 32000,
        "tags": ["sea", "adventure"],
    },
    {
        "id": uuid.UUID("00000000-0000-4000-8000-00000000b012"),
        "asset_type": "bgm",
        "canonical_tag": "winter_quiet",
        "mood_or_category": "calm",
        "r2_wav_key": "sound_vault/bgm/winter_quiet.wav",
        "duration_ms": 34000,
        "tags": ["winter", "quiet"],
    },
    {
        "id": uuid.UUID("00000000-0000-4000-8000-00000000b013"),
        "asset_type": "bgm",
        "canonical_tag": "festival",
        "mood_or_category": "warm",
        "r2_wav_key": "sound_vault/bgm/festival.wav",
        "duration_ms": 28000,
        "tags": ["celebration", "warm"],
    },
    {
        "id": uuid.UUID("00000000-0000-4000-8000-00000000b014"),
        "asset_type": "bgm",
        "canonical_tag": "library_dust",
        "mood_or_category": "calm",
        "r2_wav_key": "sound_vault/bgm/library_dust.wav",
        "duration_ms": 30000,
        "tags": ["study", "quiet"],
    },
    {
        "id": uuid.UUID("00000000-0000-4000-8000-00000000b015"),
        "asset_type": "bgm",
        "canonical_tag": "storm_build",
        "mood_or_category": "tension",
        "r2_wav_key": "sound_vault/bgm/storm_build.wav",
        "duration_ms": 28000,
        "tags": ["storm", "tension"],
    },
    {
        "id": uuid.UUID("00000000-0000-4000-8000-00000000b016"),
        "asset_type": "bgm",
        "canonical_tag": "farewell",
        "mood_or_category": "sad",
        "r2_wav_key": "sound_vault/bgm/farewell.wav",
        "duration_ms": 32000,
        "tags": ["parting", "sad"],
    },
    {
        "id": uuid.UUID("00000000-0000-4000-8000-00000000b017"),
        "asset_type": "bgm",
        "canonical_tag": "childhood",
        "mood_or_category": "warm",
        "r2_wav_key": "sound_vault/bgm/childhood.wav",
        "duration_ms": 30000,
        "tags": ["memory", "warm"],
    },
    {
        "id": uuid.UUID("00000000-0000-4000-8000-00000000a004"),
        "asset_type": "ambience",
        "canonical_tag": "street_traffic",
        "mood_or_category": "urban",
        "r2_wav_key": "sound_vault/ambience/street_traffic.wav",
        "duration_ms": 30000,
        "tags": ["street", "city"],
    },
    {
        "id": uuid.UUID("00000000-0000-4000-8000-00000000a005"),
        "asset_type": "ambience",
        "canonical_tag": "wind_in_trees",
        "mood_or_category": "nature",
        "r2_wav_key": "sound_vault/ambience/wind_in_trees.wav",
        "duration_ms": 30000,
        "tags": ["wind", "forest"],
    },
    {
        "id": uuid.UUID("00000000-0000-4000-8000-00000000a006"),
        "asset_type": "ambience",
        "canonical_tag": "forest_night",
        "mood_or_category": "nature",
        "r2_wav_key": "sound_vault/ambience/forest_night.wav",
        "duration_ms": 30000,
        "tags": ["night", "forest"],
    },
    {
        "id": uuid.UUID("00000000-0000-4000-8000-00000000a007"),
        "asset_type": "ambience",
        "canonical_tag": "ocean_shore",
        "mood_or_category": "waterfront",
        "r2_wav_key": "sound_vault/ambience/ocean_shore.wav",
        "duration_ms": 30000,
        "tags": ["ocean", "waves"],
    },
    {
        "id": uuid.UUID("00000000-0000-4000-8000-00000000a008"),
        "asset_type": "ambience",
        "canonical_tag": "fireplace",
        "mood_or_category": "interior",
        "r2_wav_key": "sound_vault/ambience/fireplace.wav",
        "duration_ms": 28000,
        "tags": ["fire", "interior"],
    },
    {
        "id": uuid.UUID("00000000-0000-4000-8000-00000000a009"),
        "asset_type": "ambience",
        "canonical_tag": "marketplace",
        "mood_or_category": "urban",
        "r2_wav_key": "sound_vault/ambience/marketplace.wav",
        "duration_ms": 30000,
        "tags": ["crowd", "market"],
    },
    {
        "id": uuid.UUID("00000000-0000-4000-8000-00000000a010"),
        "asset_type": "ambience",
        "canonical_tag": "temple_courtyard",
        "mood_or_category": "quiet",
        "r2_wav_key": "sound_vault/ambience/temple_courtyard.wav",
        "duration_ms": 30000,
        "tags": ["temple", "quiet"],
    },
    {
        "id": uuid.UUID("00000000-0000-4000-8000-00000000a011"),
        "asset_type": "ambience",
        "canonical_tag": "office_hvac",
        "mood_or_category": "interior",
        "r2_wav_key": "sound_vault/ambience/office_hvac.wav",
        "duration_ms": 30000,
        "tags": ["office", "roomtone"],
    },
    {
        "id": uuid.UUID("00000000-0000-4000-8000-00000000f004"),
        "asset_type": "sfx",
        "canonical_tag": "glass clink",
        "mood_or_category": "foley",
        "r2_wav_key": "sound_vault/sfx/glass_clink.wav",
        "duration_ms": 900,
        "tags": ["glass", "table"],
    },
    {
        "id": uuid.UUID("00000000-0000-4000-8000-00000000f005"),
        "asset_type": "sfx",
        "canonical_tag": "page turn",
        "mood_or_category": "foley",
        "r2_wav_key": "sound_vault/sfx/page_turn.wav",
        "duration_ms": 800,
        "tags": ["book", "paper"],
    },
    {
        "id": uuid.UUID("00000000-0000-4000-8000-00000000f006"),
        "asset_type": "sfx",
        "canonical_tag": "clock tick",
        "mood_or_category": "foley",
        "r2_wav_key": "sound_vault/sfx/clock_tick.wav",
        "duration_ms": 600,
        "tags": ["clock", "time"],
    },
    {
        "id": uuid.UUID("00000000-0000-4000-8000-00000000f007"),
        "asset_type": "sfx",
        "canonical_tag": "keys jingle",
        "mood_or_category": "foley",
        "r2_wav_key": "sound_vault/sfx/keys_jingle.wav",
        "duration_ms": 1100,
        "tags": ["keys", "metal"],
    },
    {
        "id": uuid.UUID("00000000-0000-4000-8000-00000000f008"),
        "asset_type": "sfx",
        "canonical_tag": "chair scrape",
        "mood_or_category": "foley",
        "r2_wav_key": "sound_vault/sfx/chair_scrape.wav",
        "duration_ms": 1200,
        "tags": ["chair", "wood"],
    },
    {
        "id": uuid.UUID("00000000-0000-4000-8000-00000000f009"),
        "asset_type": "sfx",
        "canonical_tag": "match strike",
        "mood_or_category": "foley",
        "r2_wav_key": "sound_vault/sfx/match_strike.wav",
        "duration_ms": 700,
        "tags": ["fire", "match"],
    },
    {
        "id": uuid.UUID("00000000-0000-4000-8000-00000000f00a"),
        "asset_type": "sfx",
        "canonical_tag": "water drip",
        "mood_or_category": "foley",
        "r2_wav_key": "sound_vault/sfx/water_drip.wav",
        "duration_ms": 900,
        "tags": ["water", "drip"],
    },
    {
        "id": uuid.UUID("00000000-0000-4000-8000-00000000f00b"),
        "asset_type": "sfx",
        "canonical_tag": "crowd murmur",
        "mood_or_category": "foley",
        "r2_wav_key": "sound_vault/sfx/crowd_murmur.wav",
        "duration_ms": 2500,
        "tags": ["crowd", "room"],
    },
]


def generate_underscore_pcm(
    duration_ms: int,
    seed: int,
    *,
    sample_rate: int = 32_000,
) -> Any:
    """Sustained drone/pad/texture bed: no beat, little or no melody."""
    import numpy as np

    n = max(sample_rate // 10, int(sample_rate * duration_ms / 1000.0))
    rng = np.random.default_rng(seed)
    t = np.linspace(0.0, n / sample_rate, n, endpoint=False, dtype=np.float64)
    root = 98.0 + (seed % 36)
    # Slow amplitude drift only; no pulse that could read as a beat.
    drift = 0.82 + 0.18 * np.sin(2.0 * np.pi * (0.03 + (seed % 5) * 0.007) * t)
    # Quiet detuned partials so the bed is a pad, not a melody or RPG cue.
    pad = 0.035 * np.sin(2.0 * np.pi * root * t)
    pad += 0.028 * np.sin(2.0 * np.pi * (root * 1.498) * t + 0.4)
    pad += 0.022 * np.sin(2.0 * np.pi * (root * 2.01) * t + 1.1)
    pad += 0.018 * np.sin(2.0 * np.pi * (root * 2.99) * t + 0.7)
    noise = rng.normal(0.0, 1.0, n).astype(np.float64)
    kernel = np.exp(-np.linspace(0.0, 6.0, 256, dtype=np.float64))
    kernel /= kernel.sum()
    tex = np.convolve(noise, kernel, mode="same")
    # Midrange air so laptop/phone speakers can reproduce the underscore.
    air_kernel = np.exp(-np.linspace(0.0, 3.0, 48, dtype=np.float64))
    air_kernel /= air_kernel.sum()
    air = np.convolve(rng.normal(0.0, 1.0, n).astype(np.float64), air_kernel, mode="same")
    samples = (pad * drift + 0.16 * tex + 0.05 * air).astype(np.float32)
    fade = min(n // 8, sample_rate)
    if fade > 1:
        samples[:fade] *= np.linspace(0.0, 1.0, fade, dtype=np.float32)
        samples[-fade:] *= np.linspace(1.0, 0.0, fade, dtype=np.float32)
    peak = float(np.max(np.abs(samples))) or 1.0
    return (samples * (0.28 / peak)).astype(np.float32)


def placeholder_sound_vault_wav(asset_type: str, duration_ms: int, seed: int) -> bytes:
    """Generate a local mock bed/foley WAV. Never overwrites live R2 objects."""
    import io

    import numpy as np
    import soundfile as sf

    sample_rate = 32_000
    n = max(sample_rate // 10, int(sample_rate * duration_ms / 1000.0))
    rng = np.random.default_rng(seed)
    if asset_type == "bgm":
        samples = generate_underscore_pcm(duration_ms, seed, sample_rate=sample_rate)
    elif asset_type == "ambience":
        samples = 0.035 * rng.normal(0.0, 1.0, n).astype(np.float32)
        fade = min(n // 8, sample_rate)
        if fade > 1:
            samples[:fade] *= np.linspace(0.0, 1.0, fade, dtype=np.float32)
            samples[-fade:] *= np.linspace(1.0, 0.0, fade, dtype=np.float32)
    else:
        env = np.exp(-np.linspace(0.0, 6.0, n, dtype=np.float32))
        samples = 0.18 * rng.normal(0.0, 1.0, n).astype(np.float32) * env
        fade = min(n // 8, sample_rate)
        if fade > 1:
            samples[:fade] *= np.linspace(0.0, 1.0, fade, dtype=np.float32)
            samples[-fade:] *= np.linspace(1.0, 0.0, fade, dtype=np.float32)
    buf = io.BytesIO()
    sf.write(buf, samples.astype(np.float32), sample_rate, format="WAV", subtype="PCM_16")
    return buf.getvalue()


_UNDERSCORE_BGM_MARKER = "sound_vault/bgm/_underscore_v1"


def write_missing_sound_vault_wavs(storage: Any) -> int:
    """Write placeholder vault WAVs only when the object key is missing."""
    written = 0
    for idx, entry in enumerate(SOUND_VAULT_SEED):
        key = str(entry["r2_wav_key"])
        if storage.object_exists(key):
            continue
        wav = placeholder_sound_vault_wav(
            str(entry["asset_type"]),
            int(entry["duration_ms"]),
            seed=1000 + idx,
        )
        storage.put_bytes(key, wav, content_type="audio/wav")
        written += 1
    written += refresh_underscore_bgm_wavs(storage)
    return written


def refresh_underscore_bgm_wavs(storage: Any) -> int:
    """Replace catalog BGM beds with ambient underscore. Never touches voice WAVs."""
    if storage.object_exists(_UNDERSCORE_BGM_MARKER):
        return 0
    written = 0
    for idx, entry in enumerate(SOUND_VAULT_SEED):
        if str(entry["asset_type"]) != "bgm":
            continue
        key = str(entry["r2_wav_key"])
        wav = placeholder_sound_vault_wav(
            "bgm",
            int(entry["duration_ms"]),
            seed=1000 + idx,
        )
        storage.put_bytes(key, wav, content_type="audio/wav")
        written += 1
    storage.put_bytes(_UNDERSCORE_BGM_MARKER, b"underscore-v1", content_type="text/plain")
    return written


async def seed_starter_voices(session: AsyncSession) -> list[Voice]:
    """Insert the 6 starter voices if missing. Never overwrite live rows or transcripts."""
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
            if not voice.ref_wav_r2_key:
                voice.ref_wav_r2_key = entry["ref_wav_r2_key"]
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
            # Point catalog rows at the underscore beds without touching starter voices.
            asset.canonical_tag = str(entry["canonical_tag"])
            asset.mood_or_category = str(entry["mood_or_category"])
            asset.tags = list(entry["tags"])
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
