"""VoxCPM 2 LoRA trainer that uploads adapter.safetensors to R2 then exits.

The dedicated training Serverless endpoint calls `run_training_job`. The same
entrypoint still runs inside an on-demand GPU pod built from Dockerfile.voxcpm.
It never stores adapters only on the worker. It does not write placeholder bytes.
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
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

import boto3
import httpx
import yaml  # type: ignore[import-untyped]
from botocore.config import Config

logger = logging.getLogger(__name__)

_TRANSCRIPT_SUFFIXES = frozenset({".txt", ".lab", ".json"})
DEFAULT_LORA_RANK = 32


class TrainingEngine(Protocol):
    def train(
        self,
        voice_id: str,
        wav_paths: list[Path],
        work_dir: Path,
        *,
        lora_rank: int,
        transcripts: dict[str, str],
    ) -> Path:
        """Train a LoRA and return the local adapter.safetensors path."""


class ClipTranscriber(Protocol):
    def transcribe(self, wav_path: Path) -> str:
        """Return a verbatim transcript for one dataset WAV."""


class FasterWhisperTranscriber:
    """GPU-pod ASR fallback when the API did not write dataset .txt sidecars."""

    def transcribe(self, wav_path: Path) -> str:
        try:
            from faster_whisper import WhisperModel
        except ImportError as exc:
            raise RuntimeError(
                "Dataset clips have no transcripts and faster-whisper is not installed. "
                "The API should write dataset/*.txt before launching this pod."
            ) from exc
        model_name = os.environ.get("VOXCPM_ASR_MODEL", "base")
        device = os.environ.get("VOXCPM_ASR_DEVICE", "cuda")
        model = WhisperModel(model_name, device=device)
        segments, _info = model.transcribe(str(wav_path))
        return " ".join(seg.text.strip() for seg in segments if getattr(seg, "text", "")).strip()


def lookup_transcript(wav_path: Path, transcripts: dict[str, str]) -> str:
    base_stem = _strip_index_prefix(wav_path.stem)
    return (
        transcripts.get(wav_path.name)
        or transcripts.get(wav_path.stem)
        or transcripts.get(base_stem)
        or ""
    )


def fill_missing_transcripts(
    wav_paths: list[Path],
    transcripts: dict[str, str],
    transcriber: ClipTranscriber,
) -> dict[str, str]:
    """ASR any WAV that has no sidecar / transcripts.json entry."""
    filled = dict(transcripts)
    for wav_path in wav_paths:
        if lookup_transcript(wav_path, filled).strip():
            continue
        text = transcriber.transcribe(wav_path).strip()
        if not text:
            raise RuntimeError(f"Transcription produced empty text for {wav_path.name}.")
        filled[wav_path.name] = text
        filled[wav_path.stem] = text
        filled[_strip_index_prefix(wav_path.stem)] = text
        wav_path.with_suffix(".txt").write_text(text, encoding="utf-8")
    return filled


def _strip_index_prefix(stem: str) -> str:
    parts = stem.split("_", 1)
    if len(parts) == 2 and parts[0].isdigit() and len(parts[0]) == 4:
        return parts[1]
    return stem


def load_transcripts_map(raw_dir: Path) -> dict[str, str]:
    mapping: dict[str, str] = {}
    json_path = raw_dir / "transcripts.json"
    if json_path.is_file():
        loaded = json.loads(json_path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            for key, value in loaded.items():
                if isinstance(value, str) and value.strip():
                    mapping[Path(str(key)).stem] = value.strip()
                    mapping[str(key)] = value.strip()
    for sidecar in sorted(raw_dir.iterdir()):
        if sidecar.suffix.lower() in {".txt", ".lab"} and sidecar.is_file():
            text = sidecar.read_text(encoding="utf-8").strip()
            if text:
                mapping[sidecar.stem] = text
    return mapping


def build_train_manifest(
    wav_paths: list[Path],
    transcripts: dict[str, str],
    dest: Path,
) -> Path:
    """Write OpenBMB VoxCPM JSONL (`audio` + `text`) for LoRA fine-tuning."""
    lines: list[str] = []
    missing: list[str] = []
    for wav_path in wav_paths:
        text = lookup_transcript(wav_path, transcripts)
        if not text:
            missing.append(wav_path.name)
            continue
        record = {"audio": str(wav_path.resolve()), "text": text}
        lines.append(json.dumps(record, ensure_ascii=False))
    if missing:
        raise RuntimeError(
            "VoxCPM LoRA training requires a transcript for every clip. Missing text for: "
            + ", ".join(missing)
            + ". Upload matching .txt sidecars or transcripts.json next to dataset WAVs."
        )
    if len(lines) < 5:
        raise RuntimeError(
            f"VoxCPM LoRA training requires at least 5 transcribed clips, got {len(lines)}."
        )
    dest.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return dest


def write_lora_train_yaml(
    *,
    dest: Path,
    pretrained_path: str,
    train_manifest: Path,
    save_path: Path,
    lora_rank: int,
    max_steps: int,
) -> Path:
    payload = {
        "pretrained_path": pretrained_path,
        "train_manifest": str(train_manifest),
        "val_manifest": "",
        "sample_rate": 16000,
        "out_sample_rate": 48000,
        "batch_size": 1,
        "grad_accum_steps": 8,
        "num_workers": 2,
        "preprocessing_num_workers": 1,
        "num_iters": max_steps,
        "log_interval": 10,
        "valid_interval": max(max_steps, 1),
        "save_interval": max(max_steps, 1),
        "learning_rate": 0.0001,
        "weight_decay": 0.01,
        "warmup_steps": min(100, max_steps),
        "max_steps": max_steps,
        "max_batch_tokens": 8192,
        "max_grad_norm": 1.0,
        "save_path": str(save_path),
        "tensorboard": str(save_path / "logs"),
        "lambdas": {"loss/diff": 1.0, "loss/stop": 1.0},
        "lora": {
            "enable_lm": True,
            "enable_dit": True,
            "enable_proj": False,
            "r": lora_rank,
            "alpha": lora_rank,
            "dropout": 0.0,
        },
        "hf_model_id": "openbmb/VoxCPM2",
        "distribute": True,
    }
    dest.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")
    return dest


def find_trained_lora_weights(save_dir: Path) -> Path:
    latest = save_dir / "latest" / "lora_weights.safetensors"
    if latest.is_file() and latest.stat().st_size > 0:
        return latest
    candidates = sorted(save_dir.glob("**/lora_weights.safetensors"))
    if not candidates:
        raise RuntimeError(
            f"VoxCPM LoRA training finished without lora_weights.safetensors under {save_dir}."
        )
    return candidates[-1]


class VoxCPMLoRATrainer:
    """Runs OpenBMB `scripts/train_voxcpm_finetune.py` against baked or HF VoxCPM 2 weights."""

    def __init__(
        self,
        *,
        repo_dir: Path | None = None,
        pretrained_path: str | None = None,
        runner: Callable[..., Any] | None = None,
    ) -> None:
        self.repo_dir = Path(
            repo_dir or os.environ.get("VOXCPM_REPO_DIR", "/opt/voxcpm")
        )
        self.pretrained_path = pretrained_path or os.environ.get(
            "VOXCPM_BASE_DIR", "/opt/voxcpm2/weights"
        )
        self._run = runner or subprocess.run

    def train(
        self,
        voice_id: str,
        wav_paths: list[Path],
        work_dir: Path,
        *,
        lora_rank: int,
        transcripts: dict[str, str],
    ) -> Path:
        del voice_id
        script = self.repo_dir / "scripts" / "train_voxcpm_finetune.py"
        if not script.is_file():
            raise RuntimeError(
                f"OpenBMB VoxCPM trainer missing at {script}. "
                "Build Dockerfile.voxcpm (git clone OpenBMB/VoxCPM into /opt/voxcpm). "
                "The live GPT-SoVITS image does not include this script."
            )
        pretrained = Path(self.pretrained_path)
        pretrained_arg = str(pretrained)
        if not (pretrained / "config.json").is_file():
            pretrained_arg = os.environ.get("VOXCPM_HF_MODEL", "openbmb/VoxCPM2")
        manifest = build_train_manifest(wav_paths, transcripts, work_dir / "train.jsonl")
        ckpt_dir = work_dir / "checkpoints"
        ckpt_dir.mkdir(parents=True, exist_ok=True)
        max_steps = int(os.environ.get("VOXCPM_LORA_MAX_STEPS", "1000"))
        config_path = write_lora_train_yaml(
            dest=work_dir / "voxcpm_finetune_lora.yaml",
            pretrained_path=pretrained_arg,
            train_manifest=manifest,
            save_path=ckpt_dir,
            lora_rank=lora_rank,
            max_steps=max_steps,
        )
        env = os.environ.copy()
        env["PYTHONPATH"] = (
            f"{self.repo_dir / 'src'}{os.pathsep}{env.get('PYTHONPATH', '')}"
        ).rstrip(os.pathsep)
        self._run(
            ["python3", str(script), "--config_path", str(config_path)],
            cwd=str(self.repo_dir),
            env=env,
            check=True,
        )
        weights = find_trained_lora_weights(ckpt_dir)
        adapter = work_dir / "adapter.safetensors"
        shutil.copy2(weights, adapter)
        config_json = weights.parent / "lora_config.json"
        if config_json.is_file():
            shutil.copy2(config_json, work_dir / "lora_config.json")
        if adapter.stat().st_size < 1024:
            raise RuntimeError(
                f"Trained LoRA adapter is implausibly small ({adapter.stat().st_size} bytes)."
            )
        return adapter


def sign_webhook_payload(raw_body: bytes, secret: str) -> str:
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
    dataset_prefix: str,
    out_lora_key: str,
    job_id: str,
    webhook_url: str,
    lora_rank: int,
    lora_version: int,
    bucket_name: str,
    s3_client: Any,
    trainer: TrainingEngine,
    webhook_secret: str = "",
    http_client: httpx.Client | None = None,
    transcriber: ClipTranscriber | None = None,
) -> dict[str, Any]:
    """Download dataset clips, train a real LoRA, upload adapter.safetensors, webhook."""
    work_dir = Path(tempfile.mkdtemp(prefix=f"voxcpm_lora_{voice_id[:8]}_"))
    try:
        raw_dir = work_dir / "dataset"
        raw_dir.mkdir(parents=True, exist_ok=True)
        listed = s3_client.list_objects_v2(Bucket=bucket_name, Prefix=dataset_prefix)
        contents = list(listed.get("Contents") or [])
        wav_keys = [
            str(obj["Key"])
            for obj in contents
            if str(obj.get("Key", "")).lower().endswith(".wav")
        ]
        transcript_keys = [
            str(obj["Key"])
            for obj in contents
            if Path(str(obj.get("Key", ""))).suffix.lower() in _TRANSCRIPT_SUFFIXES
        ]
        if not wav_keys:
            raise FileNotFoundError(f"No .wav files found in R2 prefix {dataset_prefix!r}.")
        local_wavs: list[Path] = []
        for idx, key in enumerate(sorted(wav_keys)):
            dest = raw_dir / f"{idx:04d}_{Path(key).name}"
            obj = s3_client.get_object(Bucket=bucket_name, Key=key)
            dest.write_bytes(bytes(obj["Body"].read()))
            local_wavs.append(dest)
        for key in sorted(transcript_keys):
            dest = raw_dir / Path(key).name
            obj = s3_client.get_object(Bucket=bucket_name, Key=key)
            dest.write_bytes(bytes(obj["Body"].read()))
        transcripts = fill_missing_transcripts(
            local_wavs,
            load_transcripts_map(raw_dir),
            transcriber or FasterWhisperTranscriber(),
        )
        adapter_path = trainer.train(
            voice_id,
            local_wavs,
            work_dir,
            lora_rank=lora_rank,
            transcripts=transcripts,
        )
        s3_client.put_object(
            Bucket=bucket_name,
            Key=out_lora_key,
            Body=adapter_path.read_bytes(),
            ContentType="application/octet-stream",
        )
        config_local = work_dir / "lora_config.json"
        if config_local.is_file():
            s3_client.put_object(
                Bucket=bucket_name,
                Key=str(Path(out_lora_key).with_name("lora_config.json")),
                Body=config_local.read_bytes(),
                ContentType="application/json",
            )
        payload: dict[str, Any] = {
            "job_id": job_id,
            "voice_id": voice_id,
            "status": "succeeded",
            "lora_r2_key": out_lora_key,
            "lora_version": lora_version,
        }
        _post_signed_webhook(
            webhook_url,
            payload,
            secret=webhook_secret,
            http_client=http_client,
        )
        Path("/tmp/train_complete.json").write_text(json.dumps(payload), encoding="utf-8")
        return payload
    except Exception as exc:
        logger.exception("VoxCPM LoRA training job %s failed for voice %s", job_id, voice_id)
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
    parser = argparse.ArgumentParser(description="Train a VoxCPM 2 LoRA from R2 dataset clips.")
    parser.add_argument("--voice-id", required=True)
    parser.add_argument("--dataset-prefix", required=True)
    parser.add_argument("--out-lora", required=True)
    parser.add_argument("--lora-rank", type=int, default=DEFAULT_LORA_RANK)
    parser.add_argument("--lora-version", type=int, default=1)
    parser.add_argument("--job-id", required=True)
    parser.add_argument("--webhook-url", default="")
    args = parser.parse_args()

    result = run_training_job(
        voice_id=args.voice_id,
        dataset_prefix=args.dataset_prefix,
        out_lora_key=args.out_lora,
        job_id=args.job_id,
        webhook_url=args.webhook_url,
        lora_rank=args.lora_rank,
        lora_version=args.lora_version,
        bucket_name=os.environ.get("R2_BUCKET_NAME", "audiobook-studio"),
        s3_client=_build_r2_client(),
        trainer=VoxCPMLoRATrainer(),
        webhook_secret=os.environ.get("RUNPOD_WEBHOOK_SECRET", ""),
    )
    print(json.dumps(result))
    return 0 if result["status"] == "succeeded" else 1


if __name__ == "__main__":
    raise SystemExit(main())
