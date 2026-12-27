"""CLI to apply and verify Cloudflare R2 lifecycle rules for temp uploads (T7.3).

Usage:
    python -m scripts.configure_r2_lifecycle --dry-run
    python -m scripts.configure_r2_lifecycle --verify
    python -m scripts.configure_r2_lifecycle
"""

from __future__ import annotations

import argparse
import json
import sys

import boto3
from botocore.config import Config

from app.config import get_settings
from app.services.r2_lifecycle import (
    apply_r2_lifecycle_rules,
    build_r2_lifecycle_configuration,
    verify_r2_lifecycle_rules,
)


def main() -> int:
    parser = argparse.ArgumentParser(description="Configure Cloudflare R2 lifecycle rules.")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print policy JSON without applying.",
    )
    parser.add_argument(
        "--verify",
        action="store_true",
        help="Verify existing bucket lifecycle configuration without modifying it.",
    )
    parser.add_argument("--expiry-days", type=int, default=7)
    parser.add_argument("--abort-multipart-days", type=int, default=1)
    args = parser.parse_args()

    policy = build_r2_lifecycle_configuration(
        temp_upload_expiry_days=args.expiry_days,
        abort_multipart_days=args.abort_multipart_days,
    )
    if args.dry_run:
        print(json.dumps(policy, indent=2))
        return 0 if verify_r2_lifecycle_rules(policy) else 1

    settings = get_settings()
    if not settings.r2_endpoint_url or not settings.r2_access_key_id:
        print("R2 credentials are not configured in environment.", file=sys.stderr)
        return 1

    s3 = boto3.client(
        "s3",
        endpoint_url=settings.r2_endpoint_url,
        aws_access_key_id=settings.r2_access_key_id,
        aws_secret_access_key=settings.r2_secret_access_key,
        region_name="auto",
        config=Config(signature_version="s3v4"),
    )

    if args.verify:
        current = s3.get_bucket_lifecycle_configuration(Bucket=settings.r2_bucket_name)
        ok = verify_r2_lifecycle_rules(current)
        print(json.dumps({"bucket": settings.r2_bucket_name, "valid": ok, "rules": current}))
        return 0 if ok else 1

    applied = apply_r2_lifecycle_rules(
        s3,
        settings.r2_bucket_name,
        temp_upload_expiry_days=args.expiry_days,
        abort_multipart_days=args.abort_multipart_days,
    )
    print(json.dumps({"bucket": settings.r2_bucket_name, "applied": applied}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
