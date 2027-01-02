"""RunPod Serverless handler for Nano-vLLM-VoxCPM 2 batch synthesis (T6.1).

Invariants:
- VoxCPM 2 base weights load once at module startup (FlashBoot-safe).
- User LoRA adapters and reference WAVs are pulled dynamically from Cloudflare R2
  into an ephemeral local disk cache (/tmp/r2_cache).
- Synthesizes strictly one pre-chunked sentence per call.
- Uploads synthesized 48 kHz WAV clips keyed by deterministic SHA-256 hash to R2
  and posts optional HMAC-SHA256 signed completion webhooks.

This module is copied into the unpublished VoxCPM image only. The live GPT-SoVITS
GHCR :latest image continues to use services/tts-worker/handler.py.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import boto3
import httpx
from botocore.config import Config
from botocore.exceptions import ClientError

try:
    from voxcpm.engine import (
        NanoVllmVoxCPMEngine,
        build_generate_kwargs,
        compose_target_text,
        create_pretrained_server,
        has_running_event_loop,
        prepare_lora_checkpoint_dir,
    )
except ImportError:  # /app/handler.py next to copied engine.py
    from engine import (  # type: ignore[no-redef]
        NanoVllmVoxCPMEngine,
        build_generate_kwargs,
        compose_target_text,
        create_pretrained_server,
        has_running_event_loop,
        prepare_lora_checkpoint_dir,
    )

logger = logging.getLogger(__name__)

MODEL_VERSION = os.environ.get("MODEL_VERSION", "voxcpm2-1.0")
BASE_WEIGHTS_DIR = Path(os.environ.get("VOXCPM_BASE_DIR", "/opt/voxcpm2/weights"))
DEFAULT_CACHE_DIR = Path(os.environ.get("R2_LOCAL_CACHE_DIR", "/tmp/r2_cache"))
_NOT_FOUND_CODES = frozenset({"404", "NoSuchKey", "NotFound"})


def compute_clip_hash(
    spoken_text: str,
    voice_id: str,
    lora_version: int,
    style_prompt: str,
    model_version: str,
) -> str:
    payload = (
        f"{spoken_text.strip()}|{voice_id}|{lora_version}|"
        f"{style_prompt.strip()}|{model_version}"
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@dataclass
class BaseWeightState:
    base_dir: Path
    loaded: bool = False
    load_count: int = 0


class InferenceEngine(Protocol):
    def load_base_weights(self, base_dir: Path) -> None: ...

    def load_lora(self, lora_path: Path | None) -> None: ...

    def synthesize_single_line(
        self,
        *,
        text: str,
        lang: str,
        style_prompt: str,
        ref_wav_path: Path | None,
        voice_design_prompt: str | None,
        mode: str,
        prompt_text: str = "",
    ) -> bytes: ...


class MockNanoVllmEngine:
    """Test-only engine. Production images must not use this without VOXCPM_FORCE_MOCK."""

    def __init__(self) -> None:
        self.base_loads = 0
        self.lora_loads: list[str | None] = []

    def load_base_weights(self, base_dir: Path) -> None:
        del base_dir
        self.base_loads += 1

    def load_lora(self, lora_path: Path | None) -> None:
        self.lora_loads.append(lora_path.name if lora_path else None)

    def synthesize_single_line(
        self,
        *,
        text: str,
        lang: str,
        style_prompt: str,
        ref_wav_path: Path | None,
        voice_design_prompt: str | None,
        mode: str,
        prompt_text: str = "",
    ) -> bytes:
        del lang, style_prompt, ref_wav_path, voice_design_prompt, mode, prompt_text
        # Mock ignores lang; production folds yue into the VoxCPM control prefix.
        return f"WAV:{text}".encode()


_BASE_STATE = BaseWeightState(base_dir=BASE_WEIGHTS_DIR)
_ENGINE: InferenceEngine | None = None


def _force_mock() -> bool:
    return os.environ.get("VOXCPM_FORCE_MOCK", "").lower() in {"1", "true", "yes"}


def get_engine() -> InferenceEngine:
    global _ENGINE
    if _ENGINE is None:
        if _force_mock():
            _ENGINE = MockNanoVllmEngine()
        else:
            _ENGINE = NanoVllmVoxCPMEngine()
    if not _BASE_STATE.loaded:
        _ENGINE.load_base_weights(_BASE_STATE.base_dir)
        _BASE_STATE.loaded = True
        _BASE_STATE.load_count += 1
    return _ENGINE


def set_engine(engine: InferenceEngine | None) -> None:
    global _ENGINE
    _ENGINE = engine
    _BASE_STATE.loaded = False
    _BASE_STATE.load_count = 0


def _s3_client() -> Any:
    return boto3.client(
        "s3",
        endpoint_url=os.environ.get("R2_ENDPOINT_URL", ""),
        aws_access_key_id=os.environ.get("R2_ACCESS_KEY_ID", ""),
        aws_secret_access_key=os.environ.get("R2_SECRET_ACCESS_KEY", ""),
        region_name="auto",
        config=Config(signature_version="s3v4"),
    )


def cache_r2_object(key: str, cache_dir: Path, s3_client: Any | None = None) -> Path:
    """Download an R2 object once into local cache."""
    dest = cache_dir / key
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_file() and dest.stat().st_size > 0:
        return dest
    client = s3_client or _s3_client()
    bucket = os.environ.get("R2_BUCKET_NAME", "audiobook-studio")
    try:
        response = client.get_object(Bucket=bucket, Key=key)
        dest.write_bytes(response["Body"].read())
    except ClientError as exc:
        code = str(exc.response.get("Error", {}).get("Code", ""))
        if code in _NOT_FOUND_CODES:
            raise FileNotFoundError(f"R2 object missing: {key}") from exc
        raise
    return dest


def sign_webhook(body: bytes, secret: str) -> str:
    return hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


def post_webhook(url: str, payload: dict[str, Any], secret: str) -> None:
    if not url:
        return
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    signature = sign_webhook(body, secret)
    with httpx.Client(timeout=15.0) as client:
        client.post(
            url,
            content=body,
            headers={
                "Content-Type": "application/json",
                "X-RunPod-Signature": signature,
            },
        )


def process_lines(job: dict[str, Any], *, s3_client: Any | None = None) -> dict[str, Any]:
    engine = get_engine()
    cache_dir = DEFAULT_CACHE_DIR
    cache_dir.mkdir(parents=True, exist_ok=True)
    client = s3_client or _s3_client()
    bucket = os.environ.get("R2_BUCKET_NAME", "audiobook-studio")
    model_version = str(job.get("model_version") or MODEL_VERSION)
    results: list[dict[str, Any]] = []
    started = time.time()

    for line in job.get("lines") or []:
        text = str(line.get("text") or "")
        voice_id = str(line.get("voice_id") or "unknown")
        style_prompt = str(line.get("style_prompt") or "(calm, measured, natural)")
        lora_version = int(line.get("lora_version") or 0)
        mode = str(line.get("mode") or "clone")
        prompt_text = str(line.get("prompt_text") or line.get("ref_text") or "")
        lora_path = None
        ref_path = None
        if line.get("lora_r2_key"):
            try:
                lora_path = cache_r2_object(str(line["lora_r2_key"]), cache_dir, client)
                config_key = str(Path(str(line["lora_r2_key"])).with_name("lora_config.json"))
                try:
                    cache_r2_object(config_key, cache_dir, client)
                except FileNotFoundError:
                    pass
                engine.load_lora(lora_path)
            except FileNotFoundError:
                lora_path = None
                mode = "clone" if line.get("ref_wav_r2_key") else "voice_design"
        if lora_path is None and line.get("ref_wav_r2_key"):
            try:
                ref_path = cache_r2_object(str(line["ref_wav_r2_key"]), cache_dir, client)
                if mode == "lora":
                    mode = "clone"
            except FileNotFoundError:
                ref_path = None
        wav = engine.synthesize_single_line(
            text=text,
            lang=str(line.get("lang") or "en"),
            style_prompt=style_prompt,
            ref_wav_path=ref_path,
            voice_design_prompt=line.get("voice_design_prompt"),
            mode=mode,
            prompt_text=prompt_text,
        )
        clip_hash = compute_clip_hash(text, voice_id, lora_version, style_prompt, model_version)
        r2_key = f"clips/{clip_hash}.wav"
        client.put_object(Bucket=bucket, Key=r2_key, Body=wav, ContentType="audio/wav")
        results.append(
            {
                "line_id": line.get("line_id"),
                "clip_hash": clip_hash,
                "clip_r2_key": r2_key,
            }
        )

    output = {
        "job_id": job.get("job_id"),
        "chapter_id": job.get("chapter_id"),
        "status": "succeeded",
        "model_version": model_version,
        "results": results,
        "elapsed_ms": int((time.time() - started) * 1000),
        "generated_at": time.time(),
    }
    webhook_url = str(job.get("webhook_url") or "")
    secret = os.environ.get("RUNPOD_WEBHOOK_SECRET", "")
    if webhook_url and secret:
        post_webhook(webhook_url, output, secret)
    return output


_TRAINING_TASKS = frozenset({"train_lora", "voice_lora_train", "train"})


def worker_role() -> str:
    """Return infer (default synthesis) or train (dedicated LoRA endpoint)."""
    role = os.environ.get("VOXCPM_WORKER_ROLE", "infer").strip().lower()
    return role or "infer"


def is_training_job(job: dict[str, Any]) -> bool:
    task = str(job.get("task") or job.get("job_type") or "").strip().lower()
    return task in _TRAINING_TASKS


def _load_training_runtime() -> tuple[Any, Any, Any]:
    try:
        from voxcpm.train_voxcpm_lora import (
            VoxCPMLoRATrainer,
            _build_r2_client,
            run_training_job,
        )
    except ImportError:  # /app/handler.py next to copied train_voxcpm_lora.py
        from train_voxcpm_lora import (  # type: ignore[no-redef]
            VoxCPMLoRATrainer,
            _build_r2_client,
            run_training_job,
        )
    return run_training_job, VoxCPMLoRATrainer, _build_r2_client


def process_training_job(
    job: dict[str, Any],
    *,
    s3_client: Any | None = None,
    trainer: Any | None = None,
) -> dict[str, Any]:
    """Run VoxCPM LoRA training from a serverless job payload and upload the adapter."""
    voice_id = str(job.get("voice_id") or "").strip()
    job_id = str(job.get("job_id") or "").strip()
    if not voice_id or not job_id:
        return {
            "job_id": job_id or None,
            "voice_id": voice_id or None,
            "status": "failed",
            "error": "LoRA training jobs require voice_id and job_id.",
        }
    lora_version = int(job.get("lora_version") or 1)
    dataset_prefix = str(job.get("dataset_prefix") or f"voices/{voice_id}/dataset/")
    out_lora_key = str(
        job.get("out_lora") or f"voices/{voice_id}/lora/v{lora_version}/adapter.safetensors"
    )
    run_training_job, trainer_cls, build_r2_client = _load_training_runtime()
    return run_training_job(
        voice_id=voice_id,
        dataset_prefix=dataset_prefix,
        out_lora_key=out_lora_key,
        job_id=job_id,
        webhook_url=str(job.get("webhook_url") or ""),
        lora_rank=int(job.get("lora_rank") or 32),
        lora_version=lora_version,
        bucket_name=os.environ.get("R2_BUCKET_NAME", "audiobook-studio"),
        s3_client=s3_client or build_r2_client(),
        trainer=trainer or trainer_cls(),
        webhook_secret=os.environ.get("RUNPOD_WEBHOOK_SECRET", ""),
    )


def handler(event: dict[str, Any]) -> dict[str, Any]:
    """RunPod Serverless entrypoint for synthesis or dedicated LoRA training."""
    job = event.get("input") or event
    role = worker_role()
    training_job = is_training_job(job)
    if role in {"train", "training"}:
        if not training_job:
            return {
                "status": "failed",
                "error": (
                    "This endpoint only runs LoRA training jobs. "
                    "Send synthesis batches to RUNPOD_VOXCPM_ENDPOINT_ID."
                ),
            }
        return process_training_job(job)
    if training_job:
        return {
            "job_id": job.get("job_id"),
            "voice_id": job.get("voice_id"),
            "status": "failed",
            "error": (
                "LoRA training jobs must be sent to "
                "RUNPOD_VOXCPM_TRAINING_ENDPOINT_ID."
            ),
        }
    return process_lines(job)


def start_serverless(runpod_module: Any | None = None) -> None:
    """Block on the RunPod Serverless job loop (same contract as GPT-SoVITS handler.py)."""
    if runpod_module is not None:
        runpod_module.serverless.start({"handler": handler})
        return
    import runpod  # type: ignore[import-not-found]

    runpod.serverless.start({"handler": handler})


if __name__ == "__main__":
    start_serverless()


# Re-exported for unit tests.
__all__ = [
    "MockNanoVllmEngine",
    "NanoVllmVoxCPMEngine",
    "build_generate_kwargs",
    "compose_target_text",
    "compute_clip_hash",
    "create_pretrained_server",
    "get_engine",
    "handler",
    "has_running_event_loop",
    "is_training_job",
    "prepare_lora_checkpoint_dir",
    "process_lines",
    "process_training_job",
    "set_engine",
    "sign_webhook",
    "start_serverless",
    "worker_role",
]
