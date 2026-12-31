"""CLI to deploy the RunPod Serverless VoxCPM 2 FlashBoot endpoint (T6.3).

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
    parser.add_argument("--name", default="audiobook-voxcpm2")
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
        help="Optional path to persist the endpoint id (0600 permissions).",
    )
    parser.add_argument(
        "--env-key",
        default="",
        help="Env var to write. Defaults to RUNPOD_VOXCPM_ENDPOINT_ID when the "
        "image tag is :voxcpm, else RUNPOD_TTS_ENDPOINT_ID (GPT-SoVITS).",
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
    env_key = args.env_key.strip()
    if not env_key:
        image = str(args.image)
        env_key = (
            "RUNPOD_VOXCPM_ENDPOINT_ID"
            if image.endswith(":voxcpm") or ":voxcpm-" in image
            else "RUNPOD_TTS_ENDPOINT_ID"
        )
    if args.write_env is not None:
        upsert_env_file(args.write_env, {env_key: result["endpoint_id"]})
    print(json.dumps(result, indent=2))
    print(f"{env_key}={result['endpoint_id']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
