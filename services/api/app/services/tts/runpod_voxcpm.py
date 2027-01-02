"""RunPod Serverless VoxCPM 2 provider and LoRA training dispatch (T6.2)."""

from __future__ import annotations

import asyncio
import base64
import uuid
from collections.abc import Sequence
from typing import Any

import httpx

from app.config import Settings, get_settings
from app.services.offload import run_blocking
from app.services.storage import StorageBackend, voice_lora_key, voice_ref_wav_key
from app.services.tts.base import TTSProvider, VoiceConfig, compute_clip_hash

_RETRYABLE_STATUS_CODES = frozenset({429, 502, 503, 504})
RUNPOD_API_BASE = "https://api.runpod.ai/v2"
RUNPOD_REST_API_BASE = "https://api.runpod.io/v2"
RUNPOD_USER_AGENT = "runpod-python/2.5.0"


class RunPodDispatchError(RuntimeError):
    """Raised when RunPod Serverless or REST v2 control-plane requests fail."""


class LoraTrainingDispatchError(RunPodDispatchError):
    """Raised when a VoxCPM LoRA training job cannot be submitted."""


def next_lora_version(current_version: int) -> int:
    """Return the adapter version a new training job should write."""
    return current_version + 1 if current_version >= 1 else 1


def format_line_payload(
    *,
    line_id: uuid.UUID | str,
    text: str,
    lang: str,
    voice_config: VoiceConfig,
    style_prompt: str,
) -> dict[str, Any]:
    """Format a single pre-chunked sentence for Nano-vLLM-VoxCPM."""
    has_lora = bool(voice_config.lora_r2_key) and voice_config.lora_version >= 1
    design_only = voice_config.model_type == "voice_design" or (
        not voice_config.ref_wav_r2_key and not has_lora
    )
    mode = "voice_design"
    if has_lora and not design_only:
        mode = "lora"
    elif voice_config.ref_wav_r2_key and not design_only:
        mode = "clone"
    # Controllable cloning: omit the stored ref transcript whenever a style
    # prompt is present. Sending prompt_text + latents is Hi-Fi mode, which
    # makes VoxCPM speak the parenthetical instead of using it as delivery.
    styled = bool((style_prompt or "").strip())
    hifi_transcript = "" if styled else (voice_config.ref_text or "")
    ref_key = None
    if mode != "voice_design":
        ref_key = voice_config.ref_wav_r2_key or voice_ref_wav_key(voice_config.voice_id)
    return {
        "line_id": str(line_id),
        "text": text.strip(),
        "lang": lang,
        "voice_id": str(voice_config.voice_id),
        "style_prompt": style_prompt,
        "mode": mode,
        "ref_wav_r2_key": ref_key,
        "lora_r2_key": voice_config.lora_r2_key if has_lora and mode == "lora" else None,
        "lora_version": voice_config.lora_version if has_lora and mode == "lora" else 0,
        "voice_design_prompt": voice_config.voice_design_prompt,
        "prompt_text": hifi_transcript,
        "ref_text": hifi_transcript,
    }


class RunPodVoxCPMProvider(TTSProvider):
    """TTSProvider dispatching single lines or chapter batches to RunPod Serverless."""

    def __init__(
        self,
        *,
        api_key: str,
        endpoint_id: str,
        storage: StorageBackend | None = None,
        model_version: str = "voxcpm2-1.0",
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
        del emotion_slot, speed_factor
        line_payload = format_line_payload(
            line_id=uuid.uuid4(),
            text=text,
            lang=lang,
            voice_config=voice_config,
            style_prompt=style_prompt,
        )
        lora_key = line_payload.get("lora_r2_key")
        if (
            line_payload.get("mode") == "lora"
            and lora_key
            and self.storage is not None
            and not await run_blocking(self.storage.object_exists, str(lora_key))
        ):
            line_payload["mode"] = "clone"
            line_payload["lora_r2_key"] = None
            line_payload["lora_version"] = 0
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


def _training_webhook_url(cfg: Settings) -> str:
    if not cfg.public_webhook_base_url:
        return ""
    return f"{cfg.public_webhook_base_url.rstrip('/')}/v1/webhooks/runpod"


def format_training_job_payload(
    *,
    voice_id: uuid.UUID | str,
    job_id: uuid.UUID | str,
    webhook_url: str = "",
    lora_version: int = 1,
    lora_rank: int = 32,
) -> dict[str, Any]:
    """Format a dedicated serverless LoRA training job (index-only, no book text)."""
    payload: dict[str, Any] = {
        "input": {
            "task": "train_lora",
            "job_id": str(job_id),
            "voice_id": str(voice_id),
            "dataset_prefix": f"voices/{voice_id}/dataset/",
            "out_lora": voice_lora_key(voice_id, lora_version),
            "lora_rank": lora_rank,
            "lora_version": lora_version,
        }
    }
    if webhook_url:
        payload["input"]["webhook_url"] = webhook_url
    return payload


def resolve_training_endpoint_id(settings: Settings) -> str:
    """Return the dedicated training endpoint, refusing synthesis endpoint reuse."""
    endpoint_id = (settings.runpod_voxcpm_training_endpoint_id or "").strip()
    if not endpoint_id:
        raise LoraTrainingDispatchError(
            "LoRA training requires RUNPOD_VOXCPM_TRAINING_ENDPOINT_ID pointing at a "
            "dedicated VoxCPM training Serverless endpoint. Configure that endpoint, "
            "or set RUNPOD_LORA_TRAINING_BACKEND=ondemand to use the explicit "
            "on-demand GPU pod fallback."
        )
    synthesis_ids = {
        (settings.runpod_voxcpm_endpoint_id or "").strip(),
        (settings.runpod_tts_endpoint_id or "").strip(),
    }
    synthesis_ids.discard("")
    if endpoint_id in synthesis_ids:
        raise LoraTrainingDispatchError(
            "RUNPOD_VOXCPM_TRAINING_ENDPOINT_ID must be a dedicated training "
            "Serverless endpoint. Do not reuse RUNPOD_VOXCPM_ENDPOINT_ID or "
            "RUNPOD_TTS_ENDPOINT_ID."
        )
    return endpoint_id


async def submit_serverless_training_job(
    *,
    voice_id: uuid.UUID | str,
    job_id: uuid.UUID | str,
    settings: Settings | None = None,
    http_client: httpx.AsyncClient | None = None,
    lora_version: int = 1,
) -> dict[str, Any]:
    """Queue a LoRA training job on the dedicated VoxCPM training Serverless endpoint."""
    cfg = settings or get_settings()
    if not (cfg.runpod_api_key or "").strip():
        raise LoraTrainingDispatchError("RUNPOD_API_KEY is required to submit LoRA training.")
    endpoint_id = resolve_training_endpoint_id(cfg)
    payload = format_training_job_payload(
        voice_id=voice_id,
        job_id=job_id,
        webhook_url=_training_webhook_url(cfg),
        lora_version=lora_version,
    )
    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=30.0)
    try:
        resp = await client.post(
            f"{RUNPOD_API_BASE}/{endpoint_id}/run",
            headers={
                "Authorization": f"Bearer {cfg.runpod_api_key}",
                "Accept": "application/json",
                "Content-Type": "application/json",
                "User-Agent": RUNPOD_USER_AGENT,
            },
            json=payload,
        )
        if resp.status_code >= 400:
            raise LoraTrainingDispatchError(
                f"RunPod training endpoint submit failed ({resp.status_code}): {resp.text}"
            )
        return dict(resp.json())
    finally:
        if owns_client:
            await client.aclose()


async def dispatch_lora_training_job(
    *,
    voice_id: uuid.UUID | str,
    job_id: uuid.UUID | str,
    settings: Settings | None = None,
    http_client: httpx.AsyncClient | None = None,
    lora_version: int = 1,
) -> dict[str, Any]:
    """Submit LoRA training to the dedicated serverless endpoint, or the explicit pod fallback."""
    cfg = settings or get_settings()
    backend = cfg.runpod_lora_training_backend
    if backend == "ondemand":
        if not (cfg.runpod_api_key or "").strip():
            raise LoraTrainingDispatchError(
                "RUNPOD_API_KEY is required to launch on-demand LoRA training."
            )
        try:
            return await launch_ondemand_training_pod(
                voice_id=voice_id,
                job_id=job_id,
                settings=cfg,
                http_client=http_client,
                lora_version=lora_version,
            )
        except LoraTrainingDispatchError:
            raise
        except RunPodDispatchError as exc:
            raise LoraTrainingDispatchError(str(exc)) from exc
    return await submit_serverless_training_job(
        voice_id=voice_id,
        job_id=job_id,
        settings=cfg,
        http_client=http_client,
        lora_version=lora_version,
    )


def build_training_pod_command(
    *,
    voice_id: uuid.UUID | str,
    job_id: uuid.UUID | str,
    webhook_url: str,
    lora_version: int = 1,
) -> str:
    """Build stateless self-terminating VoxCPM 2 LoRA training script uploading adapters to R2."""
    lora_key = voice_lora_key(voice_id, lora_version)
    return (
        "bash -lc '"
        "set -euo pipefail; "
        "trap \"runpodctl remove pod \\\"$RUNPOD_POD_ID\\\"\" EXIT; "
        f"python3 /app/train_voxcpm_lora.py --voice-id {voice_id} "
        f"--dataset-prefix voices/{voice_id}/dataset/ "
        f"--out-lora {lora_key} --lora-rank 32 --lora-version {lora_version} "
        f"--job-id {job_id} --webhook-url {webhook_url}"
        "'"
    )


async def launch_ondemand_training_pod(
    *,
    voice_id: uuid.UUID | str,
    job_id: uuid.UUID | str,
    settings: Settings | None = None,
    http_client: httpx.AsyncClient | None = None,
    lora_version: int = 1,
) -> dict[str, Any]:
    """Launch an auto-terminating RunPod On-Demand GPU Pod to train a VoxCPM 2 LoRA."""
    cfg = settings or get_settings()
    webhook_url = _training_webhook_url(cfg)
    docker_args = build_training_pod_command(
        voice_id=voice_id,
        job_id=job_id,
        webhook_url=webhook_url,
        lora_version=lora_version,
    )
    body: dict[str, Any] = {
        "name": f"audiobook-lora-{str(voice_id)[:8]}",
        "image": (
            cfg.runpod_voxcpm_training_image
            or "ghcr.io/kelvinhokahim/logocentrism-tts-worker:voxcpm"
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
