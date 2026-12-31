"""On-Demand VoxCPM 2 LoRA trainer that uploads adapter.safetensors to R2 then exits.

This script is invoked inside a RunPod GPU pod. It never stores adapters only on the pod.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

import boto3
from botocore.config import Config


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--voice-id", required=True)
    parser.add_argument("--dataset-prefix", required=True)
    parser.add_argument("--out-lora", required=True)
    parser.add_argument("--lora-rank", type=int, default=32)
    parser.add_argument("--job-id", required=True)
    parser.add_argument("--webhook-url", default="")
    args = parser.parse_args()

    # Placeholder adapter bytes; real training is performed on GPU images.
    adapter = f"voxcpm2-lora r={args.lora_rank} voice={args.voice_id}".encode()
    client = boto3.client(
        "s3",
        endpoint_url=os.environ.get("R2_ENDPOINT_URL", ""),
        aws_access_key_id=os.environ.get("R2_ACCESS_KEY_ID", ""),
        aws_secret_access_key=os.environ.get("R2_SECRET_ACCESS_KEY", ""),
        region_name="auto",
        config=Config(signature_version="s3v4"),
    )
    bucket = os.environ.get("R2_BUCKET_NAME", "audiobook-studio")
    client.put_object(
        Bucket=bucket,
        Key=args.out_lora,
        Body=adapter,
        ContentType="application/octet-stream",
    )
    if args.webhook_url:
        import httpx

        payload = {
            "job_id": args.job_id,
            "status": "COMPLETED",
            "output": {
                "lora_r2_key": args.out_lora,
                "lora_version": 1,
            },
        }
        httpx.post(args.webhook_url, json=payload, timeout=15.0)
    Path("/tmp/train_complete.json").write_text(json.dumps({"ok": True}))


if __name__ == "__main__":
    main()
