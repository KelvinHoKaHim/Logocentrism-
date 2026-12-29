"""CLI to run end-to-end verification against local or deployed Audiobook Studio API.

Usage (from services/api):
  .venv/bin/python -m scripts.verify_production_e2e --api-url http://127.0.0.1:8000
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os

from app.services.e2e_verifier import run_e2e_smoke_verification


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify Audiobook Studio API end-to-end.")
    parser.add_argument("--api-url", required=True, help="Base URL of target API.")
    parser.add_argument(
        "--bearer-token",
        default=os.environ.get("SUPABASE_USER_JWT", ""),
        help="Optional Supabase Auth JWT for production verification.",
    )
    parser.add_argument("--timeout", type=float, default=90.0)
    args = parser.parse_args()

    report = asyncio.run(
        run_e2e_smoke_verification(
            args.api_url,
            bearer_token=args.bearer_token,
            poll_timeout_s=args.timeout,
        )
    )
    print(json.dumps(report.model_dump(), indent=2))
    return 0 if report.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
