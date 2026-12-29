"""RunPod Serverless handler for stateless GPT-SoVITS v2Pro batch synthesis (T6.1).

Invariants:
- Base GPT-SoVITS v2Pro weights load once at module startup (FlashBoot-safe).
- Custom `.ckpt`/`.pth` checkpoints and emotion WAVs are pulled dynamically from
  Cloudflare R2 into an ephemeral local disk cache (/tmp/r2_cache).
- Synthesizes strictly one pre-chunked sentence per call (cut_method="cut0"); never
  passes raw multi-sentence paragraphs to GPT-SoVITS's internal splitter.
- Uploads synthesized WAV clips keyed by deterministic SHA-256 hash to R2 and posts
  optional HMAC-SHA256 signed completion webhooks.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

import boto3
import httpx
from botocore.config import Config
from botocore.exceptions import ClientError

MODEL_VERSION = os.environ.get("MODEL_VERSION", "gptsovits-v2pro-1.0")
BASE_WEIGHTS_DIR = Path(
    os.environ.get("GPTSOVITS_BASE_DIR", "/opt/gptsovits/GPT_SoVITS/pretrained_models")
)
DEFAULT_CACHE_DIR = Path(os.environ.get("R2_LOCAL_CACHE_DIR", "/tmp/r2_cache"))
_NOT_FOUND_CODES = frozenset({"404", "NoSuchKey", "NotFound"})
_MIN_REAL_WEIGHT_BYTES = 1024
_SUPPORTED_GPTSOVITS_LANGS = frozenset(
    {
        "auto",
        "auto_yue",
        "en",
        "zh",
        "ja",
        "yue",
        "ko",
        "all_zh",
        "all_ja",
        "all_yue",
        "all_ko",
    }
)


def normalize_gptsovits_lang(lang: str) -> str:
    """Normalize app language hints (including 'mixed') to GPT-SoVITS v2Pro codes."""
    normalized = (lang or "").strip().lower()
    if normalized == "mixed":
        return "auto_yue"
    if normalized in _SUPPORTED_GPTSOVITS_LANGS:
        return normalized
    return "auto_yue"


@dataclass
class BaseWeightState:
    """FlashBoot-safe state tracking base weights loaded once at worker startup."""

    base_dir: Path
    loaded: bool = False
    load_count: int = 0
    active_gpt_ckpt: Path | None = None
    active_sovits_pth: Path | None = None


class InferenceEngine(Protocol):
    """Protocol implemented by GPT-SoVITS v2Pro inference adapter and test mocks."""

    def load_base_weights(self, base_dir: Path) -> None:
        """Load baked base pretrained weights once at startup."""

    def set_voice_weights(self, gpt_ckpt_path: Path | None, sovits_pth_path: Path | None) -> None:
        """Switch active custom fine-tuned weights (or revert to base for zero-shot)."""

    def synthesize_single_line(
        self,
        *,
        text: str,
        lang: str,
        ref_wav_path: Path,
        ref_text: str,
        ref_lang: str,
        speed_factor: float,
        cut_method: str = "cut0",
    ) -> bytes:
        """Synthesize one pre-chunked line into WAV bytes without internal splitting."""


def _resolve_weight_target(custom_path: Path | None, base_path: Path) -> Path | None:
    """Pick custom checkpoint when valid, otherwise fall back/reset to base v2Pro weights."""
    if custom_path is not None:
        if (
            custom_path.is_file()
            and custom_path.stat().st_size < _MIN_REAL_WEIGHT_BYTES
            and base_path.is_file()
        ):
            return base_path
        return custom_path
    return base_path


class GPTSoVITSAdapter:
    """Production adapter calling local GPT-SoVITS v2Pro API/runtime inside CUDA container."""

    def __init__(self, endpoint_url: str = "http://127.0.0.1:9880") -> None:
        self.endpoint_url = endpoint_url.rstrip("/")
        self.base_dir: Path = BASE_WEIGHTS_DIR
        self.base_gpt_ckpt: Path = self.base_dir / "s1v3.ckpt"
        self.base_sovits_pth: Path = self.base_dir / "v2Pro" / "s2Gv2Pro.pth"

    def load_base_weights(self, base_dir: Path) -> None:
        # Base weights are loaded by the co-located GPT-SoVITS api_v2.py on startup.
        self.base_dir = base_dir
        self.base_gpt_ckpt = base_dir / "s1v3.ckpt"
        self.base_sovits_pth = base_dir / "v2Pro" / "s2Gv2Pro.pth"
        if os.environ.get("GPTSOVITS_WAIT_FOR_SERVER") == "1":
            deadline = time.monotonic() + 60.0
            while time.monotonic() < deadline:
                try:
                    resp = httpx.get(f"{self.endpoint_url}/docs", timeout=5.0)
                    if resp.status_code < 500:
                        return
                except httpx.HTTPError:
                    pass
                time.sleep(0.5)
            raise RuntimeError(
                f"GPT-SoVITS api_v2.py did not respond at {self.endpoint_url}/docs within 60s."
            )

    def set_voice_weights(self, gpt_ckpt_path: Path | None, sovits_pth_path: Path | None) -> None:
        gpt_target = _resolve_weight_target(gpt_ckpt_path, self.base_gpt_ckpt)
        if gpt_target is not None:
            httpx.get(
                f"{self.endpoint_url}/set_gpt_weights",
                params={"weights_path": str(gpt_target)},
                timeout=30.0,
            ).raise_for_status()
        sovits_target = _resolve_weight_target(sovits_pth_path, self.base_sovits_pth)
        if sovits_target is not None:
            httpx.get(
                f"{self.endpoint_url}/set_sovits_weights",
                params={"weights_path": str(sovits_target)},
                timeout=30.0,
            ).raise_for_status()

    def synthesize_single_line(
        self,
        *,
        text: str,
        lang: str,
        ref_wav_path: Path,
        ref_text: str,
        ref_lang: str,
        speed_factor: float,
        cut_method: str = "cut0",
    ) -> bytes:
        if cut_method != "cut0":
            raise ValueError("Internal sentence splitting is forbidden; pass cut_method='cut0'.")
        resp = httpx.post(
            f"{self.endpoint_url}/tts",
            json={
                "text": text,
                "text_lang": normalize_gptsovits_lang(lang),
                "ref_audio_path": str(ref_wav_path),
                "prompt_text": ref_text,
                "prompt_lang": normalize_gptsovits_lang(ref_lang),
                "speed_factor": speed_factor,
                "text_split_method": "cut0",
                "media_type": "wav",
            },
            timeout=120.0,
        )
        resp.raise_for_status()
        return resp.content


@dataclass
class R2AssetCache:
    """Ephemeral local-disk cache backed by Cloudflare R2 (S3-compatible)."""

    bucket_name: str
    cache_dir: Path
    s3_client: Any
    downloads: list[str] = field(default_factory=list)

    def _local_path(self, r2_key: str) -> Path:
        safe_parts = [p for p in r2_key.replace("\\", "/").split("/") if p and p != ".."]
        if not safe_parts:
            raise ValueError(f"Invalid R2 key: {r2_key!r}")
        path = self.cache_dir.joinpath(*safe_parts)
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    def ensure_local(self, r2_key: str) -> tuple[Path, bool]:
        """Download key from R2 into local cache if absent; return (local_path, cache_hit)."""
        local_path = self._local_path(r2_key)
        if local_path.is_file() and local_path.stat().st_size > 0:
            return local_path, True

        obj = self.s3_client.get_object(Bucket=self.bucket_name, Key=r2_key)
        data = bytes(obj["Body"].read())
        local_path.write_bytes(data)
        self.downloads.append(r2_key)
        return local_path, False

    def ensure_local_optional(self, r2_key: str) -> tuple[Path | None, bool]:
        """Download optional key from R2, returning (None, False) when absent (404/NoSuchKey)."""
        try:
            return self.ensure_local(r2_key)
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code", ""))
            if code in _NOT_FOUND_CODES:
                return None, False
            raise

    def object_exists(self, r2_key: str) -> bool:
        try:
            self.s3_client.head_object(Bucket=self.bucket_name, Key=r2_key)
            return True
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code", ""))
            if code in _NOT_FOUND_CODES:
                return False
            raise

    def upload_bytes(self, r2_key: str, data: bytes, content_type: str = "audio/wav") -> None:
        self.s3_client.put_object(
            Bucket=self.bucket_name,
            Key=r2_key,
            Body=data,
            ContentType=content_type,
        )


def compute_clip_hash(
    normalized_text: str,
    voice_id: str,
    emotion_slot: str,
    speed_factor: float,
    model_version: str = MODEL_VERSION,
) -> str:
    payload = (
        f"{normalized_text.strip()}|{voice_id}|{emotion_slot}|"
        f"{speed_factor:.2f}|{model_version}"
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def sign_webhook_payload(raw_body: bytes, secret: str) -> str:
    digest = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def build_default_s3_client() -> Any:
    return boto3.client(
        "s3",
        endpoint_url=os.environ.get("R2_ENDPOINT_URL", ""),
        aws_access_key_id=os.environ.get("R2_ACCESS_KEY_ID", ""),
        aws_secret_access_key=os.environ.get("R2_SECRET_ACCESS_KEY", ""),
        region_name="auto",
        config=Config(signature_version="s3v4"),
    )


def load_base_weights_at_startup(
    state: BaseWeightState,
    engine: InferenceEngine,
) -> BaseWeightState:
    """Idempotently load baked GPT-SoVITS v2Pro base weights once (FlashBoot-safe)."""
    if not state.loaded:
        engine.load_base_weights(state.base_dir)
        state.loaded = True
        state.load_count += 1
    return state


def process_batch_request(
    event: dict[str, Any],
    *,
    state: BaseWeightState,
    engine: InferenceEngine,
    r2_cache: R2AssetCache,
    webhook_secret: str = "",
    http_post: Any | None = None,
) -> dict[str, Any]:
    """Process one RunPod Serverless TTS batch request with R2 weight caching & HMAC webhook."""
    load_base_weights_at_startup(state, engine)

    payload = event.get("input") or {}
    job_id = payload.get("job_id")
    chapter_id = payload.get("chapter_id")
    model_version = str(payload.get("model_version") or MODEL_VERSION)
    lines: list[dict[str, Any]] = list(payload.get("lines") or [])
    results: list[dict[str, Any]] = []

    for line in lines:
        text = str(line["text"]).strip()
        lang = str(line.get("lang") or "en")
        voice_id = str(line["voice_id"])
        emotion_slot = str(line.get("emotion_slot") or "neutral")
        speed_factor = float(line.get("speed_factor") or 1.0)
        emotion_r2_key = str(line["emotion_r2_wav_key"])
        ref_text = str(line.get("ref_text") or "")
        ref_lang = str(line.get("ref_lang") or lang)
        gpt_ckpt_key = line.get("gpt_ckpt_r2_key")
        sovits_pth_key = line.get("sovits_pth_r2_key")

        clip_hash = compute_clip_hash(
            normalized_text=text,
            voice_id=voice_id,
            emotion_slot=emotion_slot,
            speed_factor=speed_factor,
            model_version=model_version,
        )
        clip_r2_key = f"clips/{clip_hash}.wav"

        if r2_cache.object_exists(clip_r2_key):
            results.append(
                {
                    "line_id": line.get("line_id"),
                    "clip_hash": clip_hash,
                    "clip_r2_key": clip_r2_key,
                    "cache_hit": True,
                }
            )
            continue

        gpt_path: Path | None = None
        sovits_path: Path | None = None
        if gpt_ckpt_key:
            gpt_path, _ = r2_cache.ensure_local_optional(str(gpt_ckpt_key))
        if sovits_pth_key:
            sovits_path, _ = r2_cache.ensure_local_optional(str(sovits_pth_key))

        if (gpt_path, sovits_path) != (state.active_gpt_ckpt, state.active_sovits_pth):
            engine.set_voice_weights(gpt_path, sovits_path)
            state.active_gpt_ckpt = gpt_path
            state.active_sovits_pth = sovits_path

        ref_wav_path, _ = r2_cache.ensure_local(emotion_r2_key)
        wav_bytes = engine.synthesize_single_line(
            text=text,
            lang=lang,
            ref_wav_path=ref_wav_path,
            ref_text=ref_text,
            ref_lang=ref_lang,
            speed_factor=speed_factor,
            cut_method="cut0",
        )
        r2_cache.upload_bytes(clip_r2_key, wav_bytes, content_type="audio/wav")

        results.append(
            {
                "line_id": line.get("line_id"),
                "clip_hash": clip_hash,
                "clip_r2_key": clip_r2_key,
                "cache_hit": False,
            }
        )

    response: dict[str, Any] = {
        "job_id": job_id,
        "chapter_id": chapter_id,
        "status": "succeeded",
        "results": results,
    }

    webhook_url = payload.get("webhook_url")
    if webhook_url:
        raw_body = json.dumps(response).encode("utf-8")
        secret = webhook_secret or os.environ.get("RUNPOD_WEBHOOK_SECRET", "")
        headers = {
            "Content-Type": "application/json",
            "X-RunPod-Signature": sign_webhook_payload(raw_body, secret),
        }
        poster = http_post or httpx.post
        poster(str(webhook_url), content=raw_body, headers=headers, timeout=30.0)

    return response


# Module-level initialization for FlashBoot snapshot safety
_BASE_STATE = BaseWeightState(base_dir=BASE_WEIGHTS_DIR)
_ENGINE: InferenceEngine = GPTSoVITSAdapter()
load_base_weights_at_startup(_BASE_STATE, _ENGINE)


def handler(event: dict[str, Any]) -> dict[str, Any]:
    """RunPod Serverless entrypoint."""
    r2_cache = R2AssetCache(
        bucket_name=os.environ.get("R2_BUCKET_NAME", "audiobook-studio"),
        cache_dir=DEFAULT_CACHE_DIR,
        s3_client=build_default_s3_client(),
    )
    return process_batch_request(
        event,
        state=_BASE_STATE,
        engine=_ENGINE,
        r2_cache=r2_cache,
    )


if __name__ == "__main__":
    import runpod  # type: ignore[import-not-found]

    runpod.serverless.start({"handler": handler})
