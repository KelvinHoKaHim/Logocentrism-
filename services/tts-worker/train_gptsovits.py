"""Stateless RunPod On-Demand GPT-SoVITS v2Pro fine-tuning entrypoint.

Invoked by `build_training_pod_command` in `services/api/app/services/tts/runpod_gptsovits.py`:
1. Downloads all raw WAV recordings (and optional sidecar `.txt`/`.lab`/`.json` transcripts)
   under `--raw-prefix` from Cloudflare R2 to `/tmp`.
2. Runs the full GPT-SoVITS v2Pro pipeline via `TrainingEngine`:
   - Slice long WAVs (>12s) into 4–10s segments on low-energy boundaries
   - Build dataset `.list` manifest from transcripts or `fasterwhisper_asr.py`
   - Stage 1A: `1-get-text.py` (merge `2-name2text-0.txt` -> `2-name2text.txt`)
   - Stage 1B: `2-get-hubert-wav32k.py` + `2-get-sv.py`
   - Stage 1C: `3-get-semantic.py` (merge `6-name2semantic-0.tsv` with header)
   - Stage 2A: `s2_train.py --config tmp_s2.json`
   - Stage 2B: `s1_train.py --config_file tmp_s1.yaml`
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
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

import boto3
import httpx
import numpy as np
import soundfile as sf
import yaml  # type: ignore[import-untyped]
from botocore.config import Config

logger = logging.getLogger(__name__)

_TRANSCRIPT_SUFFIXES = frozenset({".txt", ".lab", ".json"})
_LANG_TO_LIST_CODE = {"en": "EN", "zh": "ZH", "yue": "YUE"}
_LANG_TO_ASR_CODE = {"en": "en", "zh": "zh", "yue": "zh"}


class TrainingEngine(Protocol):
    """Protocol implemented by GPT-SoVITS v2Pro trainer and test mocks."""

    def train(
        self,
        voice_id: str,
        raw_wav_paths: list[Path],
        work_dir: Path,
    ) -> tuple[Path, Path]:
        """Fine-tune voice from raw WAV paths and return (gpt_ckpt_path, sovits_pth_path)."""


def _find_split_sample(
    mono: np.ndarray,
    sample_rate: int,
    *,
    min_s: float = 4.0,
    max_s: float = 10.0,
) -> int:
    """Choose the lowest-energy split boundary between `min_s` and `max_s` seconds."""
    low = min(len(mono), max(1, int(min_s * sample_rate)))
    high = min(len(mono), max(low + 1, int(max_s * sample_rate)))
    win = max(1, int(0.15 * sample_rate))
    if high - low <= win:
        return high
    best_idx = high
    best_energy = float("inf")
    step = max(1, int(0.05 * sample_rate))
    for start in range(low, high - win + 1, step):
        seg = mono[start : start + win]
        energy = float(np.mean(np.square(seg, dtype=np.float64)))
        if energy < best_energy:
            best_energy = energy
            best_idx = start + win // 2
    return best_idx


def slice_wav_for_training(
    wav_path: Path,
    out_dir: Path,
    *,
    max_clip_s: float = 12.0,
    min_clip_s: float = 1.5,
    target_min_s: float = 4.0,
    target_max_s: float = 10.0,
) -> list[Path]:
    """Slice WAV files longer than `max_clip_s` into 4–10s mono PCM16 training clips."""
    out_dir.mkdir(parents=True, exist_ok=True)
    audio, sr = sf.read(str(wav_path), dtype="float32", always_2d=True)
    mono = audio.mean(axis=1)
    total_s = len(mono) / max(1, sr)
    if total_s < min_clip_s:
        return []

    if total_s <= max_clip_s:
        dest = out_dir / f"{wav_path.stem}_000.wav"
        sf.write(str(dest), mono, sr, format="WAV", subtype="PCM_16")
        return [dest]

    clips: list[Path] = []
    offset = 0
    chunk_idx = 0
    while offset < len(mono):
        remaining = mono[offset:]
        if len(remaining) / sr <= max_clip_s:
            if len(remaining) / sr >= min_clip_s:
                dest = out_dir / f"{wav_path.stem}_{chunk_idx:03d}.wav"
                sf.write(str(dest), remaining, sr, format="WAV", subtype="PCM_16")
                clips.append(dest)
            break
        split_len = _find_split_sample(remaining, sr, min_s=target_min_s, max_s=target_max_s)
        segment = remaining[:split_len]
        if len(segment) / sr >= min_clip_s:
            dest = out_dir / f"{wav_path.stem}_{chunk_idx:03d}.wav"
            sf.write(str(dest), segment, sr, format="WAV", subtype="PCM_16")
            clips.append(dest)
            chunk_idx += 1
        offset += split_len
    return clips


def _load_transcripts_map(raw_dir: Path) -> dict[str, str]:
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


def _strip_index_prefix(stem: str) -> str:
    """Strip leading `0000_` download prefix if present so sidecar keys match."""
    parts = stem.split("_", 1)
    if len(parts) == 2 and parts[0].isdigit() and len(parts[0]) == 4:
        return parts[1]
    return stem


class GPTSoVITSTrainer:
    """Production trainer executing the full GPT-SoVITS v2Pro fine-tuning pipeline."""

    def __init__(
        self,
        repo_dir: Path = Path("/opt/gptsovits"),
        *,
        lang: str = "",
        runner: Callable[..., Any] | None = None,
    ) -> None:
        self.repo_dir = repo_dir
        self.lang = (lang or os.environ.get("VOICE_LANG", "yue")).strip().lower() or "yue"
        self._run = runner or subprocess.run

    def _run_step(self, cmd: list[str], *, env: dict[str, str]) -> None:
        self._run(cmd, cwd=str(self.repo_dir), env=env, check=True)

    def prepare_dataset_list(
        self,
        *,
        voice_id: str,
        raw_wav_paths: list[Path],
        work_dir: Path,
        base_env: dict[str, str],
    ) -> tuple[Path, Path]:
        """Slice raw WAVs into 4–10s clips and produce a GPT-SoVITS `.list` manifest."""
        sliced_dir = work_dir / "sliced"
        sliced_dir.mkdir(parents=True, exist_ok=True)
        raw_dir = raw_wav_paths[0].parent if raw_wav_paths else work_dir / "raw"
        transcripts = _load_transcripts_map(raw_dir) if raw_dir.is_dir() else {}

        sliced_pairs: list[tuple[Path, str]] = []
        all_have_transcripts = True
        for wav_path in raw_wav_paths:
            clips = slice_wav_for_training(wav_path, sliced_dir)
            base_stem = _strip_index_prefix(wav_path.stem)
            transcript = (
                transcripts.get(wav_path.name)
                or transcripts.get(wav_path.stem)
                or transcripts.get(base_stem)
                or ""
            )
            if not clips:
                continue
            if not transcript:
                all_have_transcripts = False
            elif len(clips) > 1:
                # Multi-segment sliced audio requires per-segment ASR alignment.
                all_have_transcripts = False
            for clip_path in clips:
                sliced_pairs.append((clip_path, transcript))

        if not sliced_pairs:
            # Fall back to copying raw files untouched if all clips were shorter than 1.5s.
            for wav_path in raw_wav_paths:
                dest = sliced_dir / wav_path.name
                shutil.copy2(wav_path, dest)
                base_stem = _strip_index_prefix(wav_path.stem)
                transcript = transcripts.get(wav_path.stem) or transcripts.get(base_stem) or ""
                sliced_pairs.append((dest, transcript))
                if not transcript:
                    all_have_transcripts = False

        list_code = _LANG_TO_LIST_CODE.get(self.lang, "YUE")
        if all_have_transcripts:
            manifest_path = work_dir / "dataset.list"
            lines = [
                f"{clip_path}|{voice_id}|{list_code}|{text}"
                for clip_path, text in sliced_pairs
            ]
            manifest_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            return sliced_dir, manifest_path

        asr_dir = work_dir / "asr"
        asr_dir.mkdir(parents=True, exist_ok=True)
        asr_lang = _LANG_TO_ASR_CODE.get(self.lang, "zh")
        self._run_step(
            [
                "python3",
                "-s",
                "tools/asr/fasterwhisper_asr.py",
                "-i",
                str(sliced_dir),
                "-o",
                str(asr_dir),
                "-s",
                "medium",
                "-l",
                asr_lang,
                "-p",
                "float16",
            ],
            env=base_env,
        )
        list_path = asr_dir / f"{sliced_dir.name}.list"
        if not list_path.is_file():
            candidates = sorted(asr_dir.glob("*.list"))
            if not candidates:
                raise RuntimeError(f"fasterwhisper_asr.py produced no .list file in {asr_dir}.")
            list_path = candidates[0]
        return sliced_dir, list_path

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

        exp_name = f"voice_{voice_id.replace('-', '')[:12]}"
        exp_dir = work_dir / "exp" / exp_name
        exp_dir.mkdir(parents=True, exist_ok=True)
        sovits_out_dir = work_dir / "weights" / "sovits"
        gpt_out_dir = work_dir / "weights" / "gpt"
        sovits_out_dir.mkdir(parents=True, exist_ok=True)
        gpt_out_dir.mkdir(parents=True, exist_ok=True)

        base_env = {**os.environ, "VOICE_ID": voice_id, "VOICE_LANG": self.lang}
        sliced_dir, manifest_path = self.prepare_dataset_list(
            voice_id=voice_id,
            raw_wav_paths=raw_wav_paths,
            work_dir=work_dir,
            base_env=base_env,
        )

        prep_env = {
            **base_env,
            "inp_text": str(manifest_path),
            "inp_wav_dir": str(sliced_dir),
            "exp_name": exp_name,
            "i_part": "0",
            "all_parts": "1",
            "_CUDA_VISIBLE_DEVICES": "0",
            "opt_dir": str(exp_dir),
            "bert_pretrained_dir": "GPT_SoVITS/pretrained_models/chinese-roberta-wwm-ext-large",
            "cnhubert_base_dir": "GPT_SoVITS/pretrained_models/chinese-hubert-base",
            "sv_path": "GPT_SoVITS/pretrained_models/sv/pretrained_eres2netv2w24s4ep4.ckpt",
            "pretrained_s2G": "GPT_SoVITS/pretrained_models/v2Pro/s2Gv2Pro.pth",
            "s2config_path": "GPT_SoVITS/configs/s2v2Pro.json",
            "version": "v2Pro",
            "is_half": "True",
        }

        # Stage 1A: Text tokenization & BERT features
        self._run_step(
            ["python3", "-s", "GPT_SoVITS/prepare_datasets/1-get-text.py"],
            env=prep_env,
        )
        part_text = exp_dir / "2-name2text-0.txt"
        merged_text = exp_dir / "2-name2text.txt"
        if part_text.is_file():
            content = part_text.read_text(encoding="utf-8").strip("\n")
            merged_text.write_text(content + "\n", encoding="utf-8")
            part_text.unlink()
        if not merged_text.is_file() or not merged_text.read_text(encoding="utf-8").strip():
            raise RuntimeError(f"Stage 1A failed to produce non-empty {merged_text}.")

        # Stage 1B: HuBERT 32k SSL features + ERes2NetV2 speaker verification embeddings (v2Pro)
        self._run_step(
            ["python3", "-s", "GPT_SoVITS/prepare_datasets/2-get-hubert-wav32k.py"],
            env=prep_env,
        )
        self._run_step(
            ["python3", "-s", "GPT_SoVITS/prepare_datasets/2-get-sv.py"],
            env=prep_env,
        )

        # Stage 1C: Semantic token extraction
        self._run_step(
            ["python3", "-s", "GPT_SoVITS/prepare_datasets/3-get-semantic.py"],
            env=prep_env,
        )
        part_sem = exp_dir / "6-name2semantic-0.tsv"
        merged_sem = exp_dir / "6-name2semantic.tsv"
        if part_sem.is_file():
            rows = part_sem.read_text(encoding="utf-8").strip("\n").splitlines()
            merged_sem.write_text(
                "\n".join(["item_name\tsemantic_audio", *rows]) + "\n",
                encoding="utf-8",
            )
            part_sem.unlink()
        if not merged_sem.is_file():
            raise RuntimeError(f"Stage 1C failed to produce {merged_sem}.")

        # Stage 2A: SoVITS v2Pro fine-tuning
        s2_template_path = self.repo_dir / "GPT_SoVITS" / "configs" / "s2v2Pro.json"
        if not s2_template_path.is_file():
            raise RuntimeError(f"Expected s2v2Pro config template at {s2_template_path}.")
        s2_epochs = int(os.environ.get("GPTSOVITS_S2_EPOCHS", "8"))
        s2_batch_size = int(os.environ.get("GPTSOVITS_S2_BATCH_SIZE", "8"))
        s2_cfg = json.loads(s2_template_path.read_text(encoding="utf-8"))
        s2_cfg["train"]["batch_size"] = s2_batch_size
        s2_cfg["train"]["epochs"] = s2_epochs
        s2_cfg["train"]["save_every_epoch"] = s2_epochs
        s2_cfg["train"]["if_save_latest"] = True
        s2_cfg["train"]["if_save_every_weights"] = True
        s2_cfg["train"]["gpu_numbers"] = "0"
        s2_cfg["train"]["pretrained_s2G"] = "GPT_SoVITS/pretrained_models/v2Pro/s2Gv2Pro.pth"
        s2_cfg["train"]["pretrained_s2D"] = "GPT_SoVITS/pretrained_models/v2Pro/s2Dv2Pro.pth"
        s2_cfg["model"]["version"] = "v2Pro"
        s2_cfg["version"] = "v2Pro"
        s2_cfg["data"]["exp_dir"] = str(exp_dir)
        s2_cfg["s2_ckpt_dir"] = str(exp_dir)
        s2_cfg["save_weight_dir"] = str(sovits_out_dir)
        s2_cfg["name"] = exp_name
        tmp_s2_path = work_dir / "tmp_s2.json"
        tmp_s2_path.write_text(json.dumps(s2_cfg, indent=2), encoding="utf-8")
        (exp_dir / "logs_s2_v2Pro").mkdir(parents=True, exist_ok=True)
        self._run_step(
            ["python3", "-s", "GPT_SoVITS/s2_train.py", "--config", str(tmp_s2_path)],
            env=prep_env,
        )

        # Stage 2B: GPT T2S fine-tuning
        s1_template_path = self.repo_dir / "GPT_SoVITS" / "configs" / "s1longer-v2.yaml"
        if not s1_template_path.is_file():
            raise RuntimeError(f"Expected s1longer-v2 config template at {s1_template_path}.")
        s1_epochs = int(os.environ.get("GPTSOVITS_S1_EPOCHS", "15"))
        s1_batch_size = int(os.environ.get("GPTSOVITS_S1_BATCH_SIZE", "8"))
        s1_cfg = yaml.safe_load(s1_template_path.read_text(encoding="utf-8"))
        s1_cfg["train"]["batch_size"] = s1_batch_size
        s1_cfg["train"]["epochs"] = s1_epochs
        s1_cfg["train"]["save_every_n_epoch"] = s1_epochs
        s1_cfg["train"]["if_save_every_weights"] = True
        s1_cfg["train"]["if_save_latest"] = True
        s1_cfg["train"]["if_dpo"] = False
        s1_cfg["train"]["half_weights_save_dir"] = str(gpt_out_dir)
        s1_cfg["train"]["exp_name"] = exp_name
        s1_cfg["pretrained_s1"] = "GPT_SoVITS/pretrained_models/s1v3.ckpt"
        s1_cfg["train_semantic_path"] = str(merged_sem)
        s1_cfg["train_phoneme_path"] = str(merged_text)
        s1_logs_dir = exp_dir / "logs_s1_v2Pro"
        s1_logs_dir.mkdir(parents=True, exist_ok=True)
        s1_cfg["output_dir"] = str(s1_logs_dir)
        tmp_s1_path = work_dir / "tmp_s1.yaml"
        tmp_s1_path.write_text(yaml.safe_dump(s1_cfg, sort_keys=False), encoding="utf-8")
        s1_env = {**prep_env, "hz": "25hz"}
        self._run_step(
            ["python3", "-s", "GPT_SoVITS/s1_train.py", "--config_file", str(tmp_s1_path)],
            env=s1_env,
        )

        gpt_candidates = sorted(gpt_out_dir.glob("*.ckpt"))
        sovits_candidates = sorted(sovits_out_dir.glob("*.pth"))
        if not gpt_candidates or not sovits_candidates:
            raise RuntimeError(
                f"Training finished without producing both .ckpt in {gpt_out_dir} "
                f"and .pth in {sovits_out_dir}."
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
    """Download raw WAVs/transcripts from R2, fine-tune, upload checkpoints, and send webhook."""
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
        transcript_keys = [
            str(obj["Key"])
            for obj in contents
            if Path(str(obj.get("Key", ""))).suffix.lower() in _TRANSCRIPT_SUFFIXES
        ]
        if not wav_keys:
            raise FileNotFoundError(f"No .wav files found in R2 prefix {raw_prefix!r}.")

        local_wavs: list[Path] = []
        for idx, key in enumerate(sorted(wav_keys)):
            dest = raw_dir / f"{idx:04d}_{Path(key).name}"
            obj = s3_client.get_object(Bucket=bucket_name, Key=key)
            dest.write_bytes(bytes(obj["Body"].read()))
            local_wavs.append(dest)

        # Download optional sidecar transcripts (.txt/.lab/.json) next to raw WAVs.
        for key in sorted(transcript_keys):
            dest = raw_dir / Path(key).name
            obj = s3_client.get_object(Bucket=bucket_name, Key=key)
            dest.write_bytes(bytes(obj["Body"].read()))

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
    parser.add_argument("--lang", default=os.environ.get("VOICE_LANG", "yue"))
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
        trainer=GPTSoVITSTrainer(lang=args.lang),
        webhook_secret=os.environ.get("RUNPOD_WEBHOOK_SECRET", ""),
    )
    print(json.dumps(result))
    return 0 if result["status"] == "succeeded" else 1


if __name__ == "__main__":
    raise SystemExit(main())
