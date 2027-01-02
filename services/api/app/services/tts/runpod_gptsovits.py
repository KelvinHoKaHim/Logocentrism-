"""RunPod Serverless GPT-SoVITS v2Pro provider and On-Demand Pod training launcher (T6.2)."""

from __future__ import annotations

import asyncio
import base64
import uuid
from collections.abc import Sequence
from typing import Any

import httpx

from app.config import Settings, get_settings
from app.services.offload import run_blocking
from app.services.storage import (
    StorageBackend,
    voice_gpt_weights_key,
    voice_sovits_weights_key,
)
from app.services.tts.base import (
    EmotionClipConfig,
    TTSProvider,
    VoiceConfig,
    compute_clip_hash,
)

_RETRYABLE_STATUS_CODES = frozenset({429, 502, 503, 504})
_STYLE_SLOT_MARKERS: tuple[tuple[str, str], ...] = (
    ("warm", "warm"),
    ("tense", "tense"),
    ("sad", "sad"),
    ("excited", "excited"),
)
_VALID_EMOTION_SLOTS = frozenset({"neutral", "warm", "tense", "sad", "excited"})


def _slot_from_style(style_prompt: str) -> str:
    lowered = style_prompt.lower()
    for marker, mapped in _STYLE_SLOT_MARKERS:
        if marker in lowered:
            return mapped
    return "neutral"


def resolve_slot_and_speed(
    style_prompt: str,
    emotion_slot: str | None = None,
) -> tuple[str, float]:
    """Prefer an explicit emotion_slot; tense lines use main's 0.95 speed."""
    slot = emotion_slot if emotion_slot in _VALID_EMOTION_SLOTS else _slot_from_style(style_prompt)
    speed = 0.95 if slot == "tense" else 1.0
    return slot, speed


def resolve_emotion_clip(
    voice_config: VoiceConfig,
    style_prompt: str,
    lang: str,
    emotion_slot: str | None = None,
) -> EmotionClipConfig:
    """Pick a stored emotion clip, else the tagged ref WAV — never a key tagging did not write."""
    slot, _speed = resolve_slot_and_speed(style_prompt, emotion_slot)
    by_slot = {clip.slot: clip for clip in voice_config.emotion_clips}
    chosen = by_slot.get(slot) or by_slot.get("neutral")
    if chosen is not None:
        return EmotionClipConfig(
            slot=chosen.slot,
            r2_wav_key=chosen.r2_wav_key,
            ref_text=chosen.ref_text,
            ref_lang=chosen.ref_lang,
        )
    return EmotionClipConfig(
        slot=slot,
        r2_wav_key=voice_config.ref_wav_r2_key or "",
        ref_text=voice_config.ref_text,
        ref_lang=voice_config.ref_lang or lang,
    )


def _emotion_from_style(
    style_prompt: str,
    voice_config: VoiceConfig,
    lang: str,
    emotion_slot: str | None = None,
) -> EmotionClipConfig:
    return resolve_emotion_clip(voice_config, style_prompt, lang, emotion_slot=emotion_slot)


RUNPOD_API_BASE = "https://api.runpod.ai/v2"
RUNPOD_REST_API_BASE = "https://api.runpod.io/v2"
RUNPOD_USER_AGENT = "runpod-python/2.5.0"


class RunPodDispatchError(RuntimeError):
    """Raised when RunPod Serverless or REST v2 control-plane requests fail."""


def format_line_payload(
    *,
    line_id: uuid.UUID | str,
    text: str,
    lang: str,
    voice_config: VoiceConfig,
    emotion_clip: EmotionClipConfig | None,
    speed_factor: float,
) -> dict[str, Any]:
    """Format a single pre-chunked sentence with explicit (voice_id, emotion_ref_wav) pair."""
    slot = emotion_clip.slot if emotion_clip is not None else "neutral"
    return {
        "line_id": str(line_id),
        "text": text.strip(),
        "lang": lang,
        "voice_id": str(voice_config.voice_id),
        "emotion_slot": slot,
        "speed_factor": speed_factor,
        "emotion_r2_wav_key": (
            emotion_clip.r2_wav_key
            if emotion_clip is not None
            else (voice_config.ref_wav_r2_key or "")
        ),
        "ref_text": (
            emotion_clip.ref_text
            if emotion_clip is not None
            else voice_config.ref_text
        ),
        "ref_lang": (
            emotion_clip.ref_lang
            if emotion_clip is not None
            else (voice_config.ref_lang or lang)
        ),
        "gpt_ckpt_r2_key": voice_config.gpt_ckpt_r2_key,
        "sovits_pth_r2_key": voice_config.sovits_pth_r2_key,
    }


class RunPodGPTSoVITSProvider(TTSProvider):
    """TTSProvider dispatching single lines or chapter batches to RunPod Serverless."""

    def __init__(
        self,
        *,
        api_key: str,
        endpoint_id: str,
        storage: StorageBackend | None = None,
        model_version: str = "gptsovits-v2pro-1.0",
        webhook_base_url: str = "",
        http_client: httpx.AsyncClient | None = None,
        max_retries: int = 3,
        retry_backoff_seconds: float = 0.05,
    ) -> None:
        self.api_key = api_key
        self.endpoint_id = endpoint_id
        self.storage = storage
        self.model_version = model_version
        self.webhook_base_url = webhook_base_url.rstrip("/")
        self._http_client = http_client
        self.max_retries = max_retries
        self.retry_backoff_seconds = retry_backoff_seconds

    @property
    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": RUNPOD_USER_AGENT,
        }

    async def _post_with_retry(self, url: str, payload: dict[str, Any]) -> dict[str, Any]:
        last_error: Exception | None = None
        owns_client = self._http_client is None
        client = self._http_client or httpx.AsyncClient(timeout=120.0)
        try:
            for attempt in range(self.max_retries + 1):
                try:
                    resp = await client.post(url, json=payload, headers=self._headers)
                    if resp.status_code in _RETRYABLE_STATUS_CODES:
                        last_error = RunPodDispatchError(
                            f"Transient RunPod error {resp.status_code}: {resp.text}"
                        )
                        if attempt < self.max_retries:
                            await asyncio.sleep(self.retry_backoff_seconds * (2**attempt))
                            continue
                        raise last_error
                    resp.raise_for_status()
                    return dict(resp.json())
                except httpx.TransportError as exc:
                    last_error = exc
                    if attempt < self.max_retries:
                        await asyncio.sleep(self.retry_backoff_seconds * (2**attempt))
                        continue
                    raise RunPodDispatchError(
                        f"RunPod transport error after retries: {exc}"
                    ) from exc
        finally:
            if owns_client:
                await client.aclose()
        raise RunPodDispatchError(f"RunPod request failed: {last_error}")

    async def synthesize_line(
        self,
        text: str,
        lang: str,
        voice_config: VoiceConfig,
        style_prompt: str,
        emotion_slot: str | None = None,
        speed_factor: float = 1.0,
    ) -> bytes:
        emotion_clip = resolve_emotion_clip(
            voice_config,
            style_prompt,
            lang,
            emotion_slot=emotion_slot,
        )
        line_payload = format_line_payload(
            line_id=uuid.uuid4(),
            text=text,
            lang=lang,
            voice_config=voice_config,
            emotion_clip=emotion_clip,
            speed_factor=speed_factor,
        )
        request_body = {
            "input": {
                "model_version": voice_config.model_version or self.model_version,
                "lines": [line_payload],
            }
        }
        url = f"{RUNPOD_API_BASE}/{self.endpoint_id}/runsync"
        data = await self._post_with_retry(url, request_body)
        output = data.get("output") or {}
        results = list(output.get("results") or [])

        if results:
            first = results[0]
            if first.get("audio_b64"):
                return base64.b64decode(str(first["audio_b64"]))
            r2_key = str(first.get("clip_r2_key") or "")
            if (
                r2_key
                and self.storage is not None
                and await run_blocking(self.storage.object_exists, r2_key)
            ):
                return await run_blocking(self.storage.get_bytes, r2_key)

        expected_hash = compute_clip_hash(
            spoken_text=text,
            voice_id=voice_config.voice_id,
            lora_version=voice_config.lora_version,
            style_prompt=style_prompt,
            model_version=voice_config.model_version or self.model_version,
        )
        fallback_key = f"clips/{expected_hash}.wav"
        if self.storage is not None and await run_blocking(
            self.storage.object_exists, fallback_key
        ):
            return await run_blocking(self.storage.get_bytes, fallback_key)

        raise RunPodDispatchError("RunPod runsync succeeded but no synthesized WAV was returned.")

    async def dispatch_chapter_batch(
        self,
        *,
        job_id: uuid.UUID | str,
        chapter_id: uuid.UUID | str,
        lines: Sequence[dict[str, Any]],
        webhook_url: str | None = None,
    ) -> dict[str, Any]:
        callback = webhook_url or (
            f"{self.webhook_base_url}/v1/webhooks/runpod" if self.webhook_base_url else None
        )
        payload: dict[str, Any] = {
            "input": {
                "job_id": str(job_id),
                "chapter_id": str(chapter_id),
                "model_version": self.model_version,
                "lines": list(lines),
            }
        }
        if callback:
            payload["input"]["webhook_url"] = callback
        url = f"{RUNPOD_API_BASE}/{self.endpoint_id}/run"
        return await self._post_with_retry(url, payload)


def build_training_pod_command(
    *,
    voice_id: uuid.UUID | str,
    job_id: uuid.UUID | str,
    webhook_url: str,
) -> str:
    """Build stateless self-terminating training script uploading weights to R2."""
    gpt_key = voice_gpt_weights_key(voice_id)
    sovits_key = voice_sovits_weights_key(voice_id)
    return (
        "bash -lc '"
        "set -euo pipefail; "
        "trap \"runpodctl remove pod \\\"$RUNPOD_POD_ID\\\"\" EXIT; "
        f"python3 /app/train_gptsovits.py --voice-id {voice_id} "
        f"--raw-prefix voices/{voice_id}/raw/ "
        f"--out-gpt {gpt_key} --out-sovits {sovits_key} "
        f"--job-id {job_id} --webhook-url {webhook_url}"
        "'"
    )


async def launch_ondemand_training_pod(
    *,
    voice_id: uuid.UUID | str,
    job_id: uuid.UUID | str,
    settings: Settings | None = None,
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Launch an auto-terminating RunPod On-Demand GPU Pod to fine-tune GPT-SoVITS v2Pro."""
    cfg = settings or get_settings()
    webhook_url = (
        f"{cfg.public_webhook_base_url.rstrip('/')}/v1/webhooks/runpod"
        if cfg.public_webhook_base_url
        else ""
    )
    docker_args = build_training_pod_command(
        voice_id=voice_id,
        job_id=job_id,
        webhook_url=webhook_url,
    )
    body: dict[str, Any] = {
        "name": f"audiobook-train-{str(voice_id)[:8]}",
        "image": (
            cfg.runpod_training_image or "ghcr.io/kelvinhokahim/logocentrism-tts-worker:latest"
        ),
        "args": docker_args,
        "cloud": "SECURE",
        "gpu": {
            "id": cfg.runpod_training_gpu_type,
            "count": 1,
            "minCudaVersion": "12.4",
        },
        "env": {
            "R2_ENDPOINT_URL": cfg.r2_endpoint_url,
            "R2_BUCKET_NAME": cfg.r2_bucket_name,
            "R2_ACCESS_KEY_ID": cfg.r2_access_key_id,
            "R2_SECRET_ACCESS_KEY": cfg.r2_secret_access_key,
            "RUNPOD_WEBHOOK_SECRET": cfg.runpod_webhook_secret,
        },
    }
    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=30.0)
    try:
        resp = await client.post(
            f"{RUNPOD_REST_API_BASE}/pods",
            headers={
                "Authorization": f"Bearer {cfg.runpod_api_key}",
                "Accept": "application/json",
                "Content-Type": "application/json",
                "User-Agent": RUNPOD_USER_AGENT,
            },
            json=body,
        )
        if resp.status_code >= 400:
            raise RunPodDispatchError(
                f"RunPod pod create failed ({resp.status_code}): {resp.text}"
            )
        return dict(resp.json())
    finally:
        if owns_client:
            await client.aclose()
