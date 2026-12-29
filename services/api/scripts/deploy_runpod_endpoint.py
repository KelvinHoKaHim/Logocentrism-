"""CLI to deploy the RunPod Serverless GPT-SoVITS v2Pro FlashBoot endpoint (T6.3).

Usage:
    python -m scripts.deploy_runpod_endpoint --dry-run
    python -m scripts.deploy_runpod_endpoint \
        --image ghcr.io/kelvinhokahim/logocentrism-tts-worker:latest
"""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from app.config import get_settings
from app.services.cloud_provisioner import upsert_env_file
from app.services.tts.benchmark import deploy_serverless_endpoint


def main() -> int:
    parser = argparse.ArgumentParser(description="Deploy RunPod Serverless TTS endpoint.")
    parser.add_argument(
        "--image",
        default="ghcr.io/kelvinhokahim/logocentrism-tts-worker:latest",
        help="Container image URI pushed to GHCR or DockerHub.",
    )
    parser.add_argument("--name", default="audiobook-gptsovits-v2pro")
    parser.add_argument("--gpu-ids", default="ADA_24,AMPERE_24")
    parser.add_argument("--workers-min", type=int, default=0)
    parser.add_argument("--workers-max", type=int, default=3)
    parser.add_argument("--idle-timeout", type=int, default=5)
    parser.add_argument("--registry-auth-id", default="")
    parser.add_argument("--no-flashboot", action="store_true")
    parser.add_argument(
        "--write-env",
        type=Path,
        default=None,
        help="Optional path to persist RUNPOD_TTS_ENDPOINT_ID (0600 permissions).",
    )
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    payload = {
        "image_name": args.image,
        "endpoint_name": args.name,
        "gpu_ids": args.gpu_ids,
        "workers_min": args.workers_min,
        "workers_max": args.workers_max,
        "idle_timeout": args.idle_timeout,
        "flashboot": not args.no_flashboot,
        "container_registry_auth_id": args.registry_auth_id,
    }
    if args.dry_run:
        print(json.dumps({"dry_run": True, **payload}, indent=2))
        return 0

    settings = get_settings()
    result = asyncio.run(deploy_serverless_endpoint(settings=settings, **payload))
    if args.write_env is not None:
        upsert_env_file(args.write_env, {"RUNPOD_TTS_ENDPOINT_ID": result["endpoint_id"]})
    print(json.dumps(result, indent=2))
    print(f"RUNPOD_TTS_ENDPOINT_ID={result['endpoint_id']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
