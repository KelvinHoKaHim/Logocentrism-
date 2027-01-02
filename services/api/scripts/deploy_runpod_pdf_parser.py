"""CLI to create or update the scale-to-zero Runpod Serverless CPU PDF parser endpoint.

Usage:
    python -m scripts.deploy_runpod_pdf_parser --dry-run
    python -m scripts.deploy_runpod_pdf_parser \
        --image ghcr.io/kelvinhokahim/logocentrism-api:pdf-worker-sha-xxxxxxx \
        --workers-min 0 --workers-max 1 --write-env .env
"""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from app.config import get_settings
from app.services.cloud_provisioner import upsert_env_file
from app.services.parsers.runpod_pdf_client import (
    DEFAULT_CPU_CONFIGS,
    deploy_pdf_parser_endpoint,
)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Deploy scale-to-zero Runpod Serverless CPU PDF parser endpoint."
    )
    parser.add_argument(
        "--image",
        default="ghcr.io/kelvinhokahim/logocentrism-api:pdf-worker",
        help="Container image URI pushed to GHCR.",
    )
    parser.add_argument("--name", default="audiobook-pdf-parser")
    parser.add_argument("--workers-min", type=int, default=0)
    parser.add_argument("--workers-max", type=int, default=1)
    parser.add_argument("--idle-timeout", type=int, default=5)
    parser.add_argument("--disk-gb", type=int, default=10)
    parser.add_argument("--timeout-ms", type=int, default=900_000)
    parser.add_argument(
        "--write-env",
        type=Path,
        default=None,
        help="Optional path to persist RUNPOD_PDF_PARSER_ENDPOINT_ID (0600 permissions).",
    )
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    payload = {
        "image_name": args.image,
        "endpoint_name": args.name,
        "cpu_configs": DEFAULT_CPU_CONFIGS,
        "workers_min": args.workers_min,
        "workers_max": args.workers_max,
        "idle_timeout": args.idle_timeout,
        "disk_gb": args.disk_gb,
        "timeout_ms": args.timeout_ms,
    }
    if args.dry_run:
        print(json.dumps({"dry_run": True, **payload}, indent=2))
        return 0

    settings = get_settings()
    result = asyncio.run(deploy_pdf_parser_endpoint(settings=settings, **payload))
    if args.write_env is not None:
        upsert_env_file(
            args.write_env,
            {"RUNPOD_PDF_PARSER_ENDPOINT_ID": result["endpoint_id"]},
        )
    print(json.dumps(result, indent=2))
    print(f"RUNPOD_PDF_PARSER_ENDPOINT_ID={result['endpoint_id']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
