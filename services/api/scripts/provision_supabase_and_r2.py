"""One-command provisioner for Supabase Postgres/Auth and Cloudflare R2.

Reads credentials strictly from environment variables (never prints secret values):
  - SUPABASE_ACCESS_TOKEN
  - R2_ACCESS_KEY_ID
  - R2_SECRET_ACCESS_KEY

Usage (from services/api):
  .venv/bin/python -m scripts.provision_supabase_and_r2 --write-env ../../.env
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import secrets
import sys
from pathlib import Path

import asyncpg
import boto3
import httpx
from botocore.config import Config
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db.demo_seed import DEMO_OWNER_USER_ID, seed_demo_book
from app.db.session import create_db_engine
from app.services.cloud_provisioner import (
    ensure_r2_bucket_and_lifecycle,
    extract_r2_account_id,
    provision_supabase_project,
    upsert_env_file,
)
from app.services.r2_lifecycle import apply_r2_cors_rules
from app.services.storage import R2StorageBackend
from app.services.tts import MockTTSProvider


def _resolve_r2_endpoint(cli_value: str) -> str:
    if cli_value.strip():
        return cli_value.strip()
    env_url = os.environ.get("R2_ENDPOINT_URL", "").strip()
    if env_url:
        return env_url
    account_id = os.environ.get("R2_ACCOUNT_ID", "").strip()
    if account_id:
        return f"https://{account_id}.r2.cloudflarestorage.com"
    return ""


async def _ensure_supabase_demo_user(
    *,
    supabase_url: str,
    service_role_key: str,
    user_id: str = str(DEMO_OWNER_USER_ID),
) -> None:
    """Ensure the demo owner UUID exists in Supabase auth.users for fk_books_user_id."""
    if not supabase_url or not service_role_key:
        return
    headers = {
        "apikey": service_role_key,
        "Authorization": f"Bearer {service_role_key}",
        "Content-Type": "application/json",
    }
    base = supabase_url.rstrip("/")
    async with httpx.AsyncClient(timeout=20.0) as client:
        check = await client.get(f"{base}/auth/v1/admin/users/{user_id}", headers=headers)
        if check.status_code == 200:
            return
        create = await client.post(
            f"{base}/auth/v1/admin/users",
            headers=headers,
            json={
                "id": user_id,
                "email": "demo@audiobook-studio.local",
                "password": secrets.token_urlsafe(24),
                "email_confirm": True,
                "user_metadata": {"display_name": "Audiobook Studio Demo"},
            },
        )
        if create.status_code not in (200, 201, 422):
            create.raise_for_status()


async def _run_demo_seed(
    *,
    database_url: str,
    r2_bucket: str,
    r2_endpoint: str,
    r2_access_key_id: str,
    r2_secret_access_key: str,
    bootstrap_speech: bool = False,
) -> str:
    settings = Settings(
        database_url=database_url,
        storage_mode="r2",
        r2_bucket_name=r2_bucket,
        r2_endpoint_url=r2_endpoint,
        r2_access_key_id=r2_access_key_id,
        r2_secret_access_key=r2_secret_access_key,
        tts_provider="mock",
    )
    storage = R2StorageBackend(
        bucket_name=r2_bucket,
        endpoint_url=r2_endpoint,
        access_key_id=r2_access_key_id,
        secret_access_key=r2_secret_access_key,
    )
    last_exc: Exception | None = None
    for attempt in range(1, 9):
        engine = create_db_engine(database_url)
        try:
            async with AsyncSession(engine, expire_on_commit=False) as session:
                async with session.begin():
                    if bootstrap_speech:
                        from app.services.starter_pack import (
                            bootstrap_neural_starter_voices_and_demo,
                        )

                        result = await bootstrap_neural_starter_voices_and_demo(
                            session,
                            storage=storage,
                            settings=settings,
                            rerender_demo=True,
                        )
                        return str(result["demo_book_id"])
                    book = await seed_demo_book(
                        session,
                        storage=storage,
                        tts_provider=MockTTSProvider(),
                        settings=settings,
                    )
            return str(book.id)
        except (OSError, asyncpg.PostgresConnectionError, OperationalError) as exc:
            last_exc = exc
            if attempt >= 8:
                raise
            await asyncio.sleep(4.0)
        finally:
            await engine.dispose()
    raise RuntimeError(f"Demo seed failed after retries: {last_exc}")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Provision Supabase project, Cloudflare R2 bucket/lifecycle, and demo pack."
    )
    parser.add_argument(
        "--r2-endpoint",
        default="",
        help="Cloudflare R2 S3 endpoint URL (defaults to R2_ENDPOINT_URL or R2_ACCOUNT_ID).",
    )
    parser.add_argument(
        "--r2-bucket",
        default=os.environ.get("R2_BUCKET_NAME") or "audiobook-studio",
        help="Cloudflare R2 bucket name.",
    )
    parser.add_argument(
        "--supabase-name",
        default="audiobook-studio",
        help="Supabase project name.",
    )
    parser.add_argument(
        "--supabase-region",
        default="ap-southeast-1",
        help="Supabase region (default: ap-southeast-1 Singapore).",
    )
    parser.add_argument(
        "--supabase-org-id",
        default=None,
        help="Optional Supabase organization ID (defaults to first org).",
    )
    parser.add_argument(
        "--write-env",
        type=Path,
        default=None,
        help="Optional path to write/update .env (0600 permissions).",
    )
    parser.add_argument(
        "--skip-demo-seed",
        action="store_true",
        help="Skip seeding starter voice assets and the 60s demo chapter.",
    )
    parser.add_argument(
        "--bootstrap-speech",
        action="store_true",
        help="Seed spoken EN/ZH/YUE neural starter WAVs and demo audio via edge-tts.",
    )
    args = parser.parse_args()

    sb_token = os.environ.get("SUPABASE_ACCESS_TOKEN", "").strip()
    r2_endpoint = _resolve_r2_endpoint(args.r2_endpoint)
    r2_access_key = os.environ.get("R2_ACCESS_KEY_ID", "").strip()
    r2_secret_key = os.environ.get("R2_SECRET_ACCESS_KEY", "").strip()

    missing = [
        name
        for name, val in (
            ("SUPABASE_ACCESS_TOKEN", sb_token),
            ("R2_ENDPOINT_URL", r2_endpoint),
            ("R2_ACCESS_KEY_ID", r2_access_key),
            ("R2_SECRET_ACCESS_KEY", r2_secret_key),
        )
        if not val
    ]
    if missing:
        print(
            f"Missing required environment variable(s): {', '.join(missing)}",
            file=sys.stderr,
        )
        return 1

    # 1. Provision Supabase project + apply SQL migrations
    sb_info = asyncio.run(
        provision_supabase_project(
            access_token=sb_token,
            project_name=args.supabase_name,
            region=args.supabase_region,
            organization_id=args.supabase_org_id,
        )
    )

    # 2. Ensure Cloudflare R2 bucket exists & apply verified 7-day temp-upload lifecycle rules
    s3_client = boto3.client(
        "s3",
        endpoint_url=r2_endpoint,
        aws_access_key_id=r2_access_key,
        aws_secret_access_key=r2_secret_key,
        region_name="auto",
        config=Config(signature_version="s3v4"),
    )
    r2_info = ensure_r2_bucket_and_lifecycle(s3_client, args.r2_bucket)
    apply_r2_cors_rules(s3_client, args.r2_bucket)

    # 3. Optionally seed starter voices + 60s demo chapter into Supabase + R2
    demo_seeded = False
    if not args.skip_demo_seed:
        asyncio.run(
            _ensure_supabase_demo_user(
                supabase_url=sb_info["supabase_url"],
                service_role_key=sb_info["service_role_key"],
            )
        )
        asyncio.run(
            _run_demo_seed(
                database_url=sb_info["database_url"],
                r2_bucket=args.r2_bucket,
                r2_endpoint=r2_endpoint,
                r2_access_key_id=r2_access_key,
                r2_secret_access_key=r2_secret_key,
                bootstrap_speech=args.bootstrap_speech,
            )
        )
        demo_seeded = True

    # 4. Optionally write/update .env (never prints secret values)
    env_written_to: str | None = None
    if args.write_env is not None:
        account_id = extract_r2_account_id(r2_endpoint)
        env_updates = {
            "STORAGE_MODE": "r2",
            "DATABASE_URL": sb_info["database_url"],
            "SUPABASE_URL": sb_info["supabase_url"],
            "SUPABASE_ANON_KEY": sb_info["anon_key"],
            "SUPABASE_SERVICE_ROLE_KEY": sb_info["service_role_key"],
            "SUPABASE_JWT_SECRET": sb_info["jwt_secret"],
            "EXPO_PUBLIC_SUPABASE_URL": sb_info["supabase_url"],
            "EXPO_PUBLIC_SUPABASE_ANON_KEY": sb_info["anon_key"],
            "R2_ACCOUNT_ID": account_id,
            "R2_ENDPOINT_URL": r2_endpoint,
            "R2_ACCESS_KEY_ID": r2_access_key,
            "R2_SECRET_ACCESS_KEY": r2_secret_key,
            "R2_BUCKET_NAME": args.r2_bucket,
        }
        openrouter_key = os.environ.get("OPENROUTER_API_KEY", "").strip()
        dashscope_key = os.environ.get("DASHSCOPE_API_KEY", "").strip()
        if openrouter_key:
            env_updates["LLM_MODE"] = "openrouter"
            env_updates["OPENROUTER_API_KEY"] = openrouter_key
        elif dashscope_key:
            env_updates["LLM_MODE"] = "qwen"
            env_updates["DASHSCOPE_API_KEY"] = dashscope_key
        runpod_key = os.environ.get("RUNPOD_API_KEY", "").strip()
        if runpod_key:
            env_updates["RUNPOD_API_KEY"] = runpod_key
        webhook_secret = os.environ.get("RUNPOD_WEBHOOK_SECRET", "").strip()
        if not webhook_secret:
            existing_secret = ""
            if args.write_env.exists():
                for line in args.write_env.read_text(encoding="utf-8").splitlines():
                    if line.strip().startswith("RUNPOD_WEBHOOK_SECRET="):
                        existing_secret = line.split("=", 1)[1].strip()
                        break
            if not existing_secret or existing_secret == "change-me-webhook-hmac-secret":
                env_updates["RUNPOD_WEBHOOK_SECRET"] = secrets.token_hex(24)
        else:
            env_updates["RUNPOD_WEBHOOK_SECRET"] = webhook_secret
        upsert_env_file(args.write_env, env_updates)
        env_written_to = str(args.write_env.resolve())

    # Print strictly non-secret provisioning summary
    summary = {
        "project_ref": sb_info["project_ref"],
        "supabase_url": sb_info["supabase_url"],
        "region": sb_info["region"],
        "supabase_created": sb_info["created"],
        "migrations_applied": sb_info["migrations_applied"],
        "r2_bucket": r2_info["bucket_name"],
        "r2_created": r2_info["created"],
        "lifecycle_verified": r2_info["lifecycle_verified"],
        "demo_seeded": demo_seeded,
        "env_written_to": env_written_to,
    }
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
