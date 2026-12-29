"""Stateless RunPod On-Demand GPT-SoVITS v2Pro fine-tuning entrypoint.

Invoked by `build_training_pod_command` in `services/api/app/services/tts/runpod_gptsovits.py`:
1. Downloads all raw WAV recordings under `--raw-prefix` from Cloudflare R2 to `/tmp`.
2. Runs GPT-SoVITS v2Pro fine-tuning via `TrainingEngine`.
3. Uploads resulting `gpt.ckpt` and `sovits.pth` to `--out-gpt` and `--out-sovits` in R2.
4. Cleans up ephemeral `/tmp` files and posts an HMAC-SHA256 signed webhook.
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import logging
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Protocol

import boto3
import httpx
from botocore.config import Config

logger = logging.getLogger(__name__)


class TrainingEngine(Protocol):
    """Protocol implemented by GPT-SoVITS v2Pro trainer and test mocks."""

    def train(
        self,
        voice_id: str,
        raw_wav_paths: list[Path],
        work_dir: Path,
    ) -> tuple[Path, Path]:
        """Fine-tune voice from raw WAV paths and return (gpt_ckpt_path, sovits_pth_path)."""


class GPTSoVITSTrainer:
    """Production trainer invoking the baked GPT-SoVITS v2Pro repo inside CUDA container."""

    def __init__(self, repo_dir: Path = Path("/opt/gptsovits")) -> None:
        self.repo_dir = repo_dir

    def train(
        self,
        voice_id: str,
        raw_wav_paths: list[Path],
        work_dir: Path,
    ) -> tuple[Path, Path]:
        if not self.repo_dir.is_dir():
            raise RuntimeError(
                f"GPT-SoVITS repository not found at {self.repo_dir}; "
                "run inside the CUDA training image."
            )
        if not raw_wav_paths:
            raise ValueError(f"No raw WAV recordings provided for voice {voice_id}.")

        raw_dir = work_dir / "raw"
        out_dir = work_dir / "weights"
        out_dir.mkdir(parents=True, exist_ok=True)
        manifest_path = work_dir / "dataset.list"
        manifest_path.write_text(
            "\n".join(str(p) for p in raw_wav_paths) + "\n",
            encoding="utf-8",
        )

        # Invoke GPT-SoVITS v2Pro training pipeline script when present inside container
        entry_script = self.repo_dir / "GPT_SoVITS" / "s2_train.py"
        if not entry_script.is_file():
            raise RuntimeError(f"Expected GPT-SoVITS trainer script at {entry_script}.")

        env = {
            **os.environ,
            "VOICE_ID": voice_id,
            "RAW_AUDIO_DIR": str(raw_dir),
            "OUTPUT_WEIGHTS_DIR": str(out_dir),
        }
        subprocess.run(
            ["python3", str(entry_script)],
            cwd=str(self.repo_dir),
            env=env,
            check=True,
        )

        gpt_candidates = sorted(out_dir.glob("*.ckpt"))
        sovits_candidates = sorted(out_dir.glob("*.pth"))
        if not gpt_candidates or not sovits_candidates:
            raise RuntimeError(
                f"Training finished without producing both .ckpt and .pth in {out_dir}."
            )
        return gpt_candidates[-1], sovits_candidates[-1]


def sign_webhook_payload(raw_body: bytes, secret: str) -> str:
    """Compute HMAC-SHA256 hex digest matching FastAPI `verify_runpod_hmac`."""
    return hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()


def _post_signed_webhook(
    webhook_url: str,
    payload: dict[str, Any],
    *,
    secret: str,
    http_client: httpx.Client | None = None,
) -> None:
    if not webhook_url:
        return
    raw_body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if secret:
        headers["X-RunPod-Signature"] = sign_webhook_payload(raw_body, secret)

    if http_client is not None:
        resp = http_client.post(webhook_url, content=raw_body, headers=headers, timeout=30.0)
        resp.raise_for_status()
        return

    with httpx.Client(timeout=30.0) as client:
        resp = client.post(webhook_url, content=raw_body, headers=headers)
        resp.raise_for_status()


def _build_r2_client() -> Any:
    return boto3.client(
        "s3",
        endpoint_url=os.environ["R2_ENDPOINT_URL"],
        aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"],
        aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"],
        region_name="auto",
        config=Config(signature_version="s3v4"),
    )


def run_training_job(
    *,
    voice_id: str,
    raw_prefix: str,
    out_gpt_key: str,
    out_sovits_key: str,
    job_id: str,
    webhook_url: str,
    bucket_name: str,
    s3_client: Any,
    trainer: TrainingEngine,
    webhook_secret: str = "",
    http_client: httpx.Client | None = None,
) -> dict[str, Any]:
    """Download raw WAVs from R2, fine-tune, upload checkpoints, and send HMAC webhook."""
    work_dir = Path(tempfile.mkdtemp(prefix=f"gptsovits_train_{voice_id[:8]}_"))
    try:
        raw_dir = work_dir / "raw"
        raw_dir.mkdir(parents=True, exist_ok=True)

        listed = s3_client.list_objects_v2(Bucket=bucket_name, Prefix=raw_prefix)
        contents = list(listed.get("Contents") or [])
        wav_keys = [
            str(obj["Key"])
            for obj in contents
            if str(obj.get("Key", "")).lower().endswith(".wav")
        ]
        if not wav_keys:
            raise FileNotFoundError(f"No .wav files found in R2 prefix {raw_prefix!r}.")

        local_wavs: list[Path] = []
        for idx, key in enumerate(sorted(wav_keys)):
            dest = raw_dir / f"{idx:04d}_{Path(key).name}"
            obj = s3_client.get_object(Bucket=bucket_name, Key=key)
            dest.write_bytes(bytes(obj["Body"].read()))
            local_wavs.append(dest)

        gpt_ckpt_path, sovits_pth_path = trainer.train(voice_id, local_wavs, work_dir)

        s3_client.put_object(
            Bucket=bucket_name,
            Key=out_gpt_key,
            Body=gpt_ckpt_path.read_bytes(),
            ContentType="application/octet-stream",
        )
        s3_client.put_object(
            Bucket=bucket_name,
            Key=out_sovits_key,
            Body=sovits_pth_path.read_bytes(),
            ContentType="application/octet-stream",
        )

        payload: dict[str, Any] = {
            "job_id": job_id,
            "voice_id": voice_id,
            "status": "succeeded",
            "gpt_ckpt_r2_key": out_gpt_key,
            "sovits_pth_r2_key": out_sovits_key,
        }
        _post_signed_webhook(
            webhook_url,
            payload,
            secret=webhook_secret,
            http_client=http_client,
        )
        return payload
    except Exception as exc:
        logger.exception("Training job %s failed for voice %s", job_id, voice_id)
        failure_payload: dict[str, Any] = {
            "job_id": job_id,
            "voice_id": voice_id,
            "status": "failed",
            "error": str(exc),
        }
        try:
            _post_signed_webhook(
                webhook_url,
                failure_payload,
                secret=webhook_secret,
                http_client=http_client,
            )
        except Exception:
            logger.exception("Failed to deliver failure webhook for job %s", job_id)
        return failure_payload
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Fine-tune GPT-SoVITS v2Pro custom voice on R2.")
    parser.add_argument("--voice-id", required=True)
    parser.add_argument("--raw-prefix", required=True)
    parser.add_argument("--out-gpt", required=True)
    parser.add_argument("--out-sovits", required=True)
    parser.add_argument("--job-id", required=True)
    parser.add_argument("--webhook-url", default="")
    args = parser.parse_args()

    result = run_training_job(
        voice_id=args.voice_id,
        raw_prefix=args.raw_prefix,
        out_gpt_key=args.out_gpt,
        out_sovits_key=args.out_sovits,
        job_id=args.job_id,
        webhook_url=args.webhook_url,
        bucket_name=os.environ.get("R2_BUCKET_NAME", "audiobook-studio"),
        s3_client=_build_r2_client(),
        trainer=GPTSoVITSTrainer(),
        webhook_secret=os.environ.get("RUNPOD_WEBHOOK_SECRET", ""),
    )
    print(json.dumps(result))
    return 0 if result["status"] == "succeeded" else 1


if __name__ == "__main__":
    raise SystemExit(main())
