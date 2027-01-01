"""Curated Sound Vault resolver and optional generative SFX fallback (T3.2)."""

from __future__ import annotations

import io
import math
from collections.abc import Awaitable, Callable
from typing import Protocol

import numpy as np
import soundfile as sf
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import SoundVaultAsset
from app.db.seed import SOUND_VAULT_SEED
from app.services.storage import StorageBackend, sound_vault_key

GenerativeSfxFn = Callable[[str], Awaitable[bytes]]


class SoundVaultHit(Protocol):
    canonical_tag: str
    r2_wav_key: str
    asset_type: str


def _tokenize(value: str) -> set[str]:
    return {tok for tok in value.lower().replace("_", " ").replace("-", " ").split() if tok}


def score_tag_match(query: str, canonical_tag: str, extra_tags: list[str] | None = None) -> float:
    """Simple token overlap score for semantic vault matching."""
    q = _tokenize(query)
    t = _tokenize(canonical_tag)
    extras = set()
    for tag in extra_tags or []:
        extras |= _tokenize(tag)
    if not q:
        return 0.0
    if query.strip().lower() == canonical_tag.strip().lower():
        return 100.0
    overlap = len(q & (t | extras))
    return overlap / max(1, len(q)) * 10.0


def generate_placeholder_wav(
    *,
    duration_ms: int,
    sample_rate: int = 48_000,
    seed: int = 0,
    asset_type: str = "sfx",
) -> bytes:
    """Deterministic loop used when a vault WAV is not yet in R2."""
    if asset_type == "bgm":
        from app.db.seed import generate_underscore_pcm

        pcm = generate_underscore_pcm(duration_ms, seed, sample_rate=sample_rate)
        buf = io.BytesIO()
        sf.write(buf, pcm, sample_rate, format="WAV", subtype="PCM_16")
        return buf.getvalue()
    n = max(1, round(duration_ms * sample_rate / 1000.0))
    rng = np.random.default_rng(seed)
    noise = rng.standard_normal(n).astype(np.float64) * 0.02
    t = np.linspace(0.0, duration_ms / 1000.0, n, endpoint=False)
    tone = 0.04 * np.sin(2.0 * np.pi * (110.0 + (seed % 40)) * t)
    pcm = (noise + tone).astype(np.float32)
    buf = io.BytesIO()
    sf.write(buf, pcm, sample_rate, format="WAV", subtype="PCM_16")
    return buf.getvalue()


async def resolve_vault_asset(
    session: AsyncSession,
    *,
    asset_type: str,
    query: str | None,
    storage: StorageBackend,
    generative_fallback: GenerativeSfxFn | None = None,
) -> SoundVaultAsset | None:
    """Cache-first lookup of BGM / ambience / SFX; optional generate-and-cache on miss."""
    if not query:
        return None

    stmt = select(SoundVaultAsset).where(SoundVaultAsset.asset_type == asset_type)
    assets = list((await session.execute(stmt)).scalars())
    if not assets:
        # Fall back to in-memory catalog so mock tests work without a prior seed
        assets = [
            SoundVaultAsset(
                id=item["id"],
                asset_type=item["asset_type"],
                canonical_tag=item["canonical_tag"],
                mood_or_category=item["mood_or_category"],
                r2_wav_key=item["r2_wav_key"],
                duration_ms=item["duration_ms"],
                is_generated=False,
                tags=item["tags"],
            )
            for item in SOUND_VAULT_SEED
            if item["asset_type"] == asset_type
        ]

    ranked = sorted(
        assets,
        key=lambda a: score_tag_match(query, a.canonical_tag, list(a.tags or [])),
        reverse=True,
    )
    best = ranked[0] if ranked else None
    if best is not None and score_tag_match(query, best.canonical_tag, list(best.tags or [])) <= 0:
        best = None

    if best is not None:
        if not storage.object_exists(best.r2_wav_key):
            # Live ambience beds are incomplete; never invent a placeholder WAV.
            if asset_type == "ambience":
                return None
            storage.put_bytes(
                best.r2_wav_key,
                generate_placeholder_wav(
                    duration_ms=best.duration_ms,
                    seed=hash(best.canonical_tag) % 10_000,
                    asset_type=asset_type,
                ),
                content_type="audio/wav",
            )
        return best

    if generative_fallback is None:
        return None

    wav = await generative_fallback(query)
    key = sound_vault_key("sfx" if asset_type == "sfx" else asset_type, query)
    storage.put_bytes(key, wav, content_type="audio/wav")
    duration_ms = 1000
    try:
        samples, sr = sf.read(io.BytesIO(wav))
        duration_ms = max(1, int(math.ceil(len(samples) / sr * 1000)))
    except Exception:
        duration_ms = 1000
    asset = SoundVaultAsset(
        asset_type=asset_type,
        canonical_tag=query.strip().lower(),
        mood_or_category="generated",
        r2_wav_key=key,
        duration_ms=duration_ms,
        is_generated=True,
        tags=[query.strip().lower()],
    )
    session.add(asset)
    await session.flush()
    return asset
