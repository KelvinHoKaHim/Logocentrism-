"""CLI launcher for stateless auto-terminating RunPod VoxCPM 2 LoRA training Pods (T6.2)."""

from __future__ import annotations

import argparse
import asyncio
import json
import uuid

from app.config import get_settings
from app.services.tts.runpod_voxcpm import launch_ondemand_training_pod


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Launch RunPod On-Demand voice training pod. "
            "The API uses this path only when RUNPOD_LORA_TRAINING_BACKEND=ondemand."
        )
    )
    parser.add_argument("--voice-id", required=True, help="Voice UUID to fine-tune")
    parser.add_argument(
        "--job-id",
        default=None,
        help="Optional Job UUID (defaults to newly generated UUID4)",
    )
    args = parser.parse_args()

    voice_id = uuid.UUID(args.voice_id)
    job_id = uuid.UUID(args.job_id) if args.job_id else uuid.uuid4()
    settings = get_settings()

    result = asyncio.run(
        launch_ondemand_training_pod(
            voice_id=voice_id,
            job_id=job_id,
            settings=settings,
        )
    )
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
