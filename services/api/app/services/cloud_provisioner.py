"""Automated Supabase project and Cloudflare R2 bucket provisioner."""

from __future__ import annotations

import asyncio
import os
import re
import secrets
import tempfile
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlparse

import httpx
from botocore.exceptions import ClientError

from app.db.session import DEFAULT_MIGRATIONS_DIR
from app.services.r2_lifecycle import apply_r2_lifecycle_rules

SUPABASE_API_BASE = "https://api.supabase.com/v1"
_R2_HOST_RE = re.compile(r"^([a-fA-F0-9]+)\.(?:[a-z0-9-]+\.)?r2\.cloudflarestorage\.com$")
_BUCKET_NOT_FOUND_CODES = frozenset({"404", "NoSuchBucket", "NotFound"})
_INACTIVE_PROJECT_STATUSES = frozenset({"REMOVED", "INACTIVE"})


def extract_r2_account_id(endpoint_url: str) -> str:
    """Parse Cloudflare Account ID from an R2 S3 endpoint URL, or return '' for custom domains."""
    parsed = urlparse(endpoint_url.strip())
    host = (parsed.hostname or "").lower()
    match = _R2_HOST_RE.match(host)
    return match.group(1) if match else ""


def ensure_r2_bucket_and_lifecycle(
    s3_client: Any,
    bucket_name: str,
    *,
    temp_upload_expiry_days: int = 7,
) -> dict[str, Any]:
    """Ensure the R2 bucket exists and apply/verify temp-upload lifecycle rules."""
    created = False
    try:
        s3_client.head_bucket(Bucket=bucket_name)
    except ClientError as exc:
        code = str(exc.response.get("Error", {}).get("Code", ""))
        http_status = str(exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode", ""))
        if code in _BUCKET_NOT_FOUND_CODES or http_status == "404":
            s3_client.create_bucket(Bucket=bucket_name)
            created = True
        else:
            raise

    apply_r2_lifecycle_rules(
        s3_client,
        bucket_name,
        temp_upload_expiry_days=temp_upload_expiry_days,
    )
    return {
        "bucket_name": bucket_name,
        "created": created,
        "lifecycle_verified": True,
    }


def _select_pooler_database_url(
    pooler_configs: list[dict[str, Any]],
    *,
    project_ref: str,
    db_pass: str,
) -> str:
    """Build an IPv4-compatible postgresql+asyncpg URL preferring session mode on port 5432."""
    encoded_pass = quote(db_pass, safe="")
    selected: dict[str, Any] | None = None
    for cfg in pooler_configs:
        if not isinstance(cfg, dict):
            continue
        if cfg.get("pool_mode") == "session" or cfg.get("db_port") == 5432:
            selected = cfg
            break
    if selected is None and pooler_configs:
        selected = pooler_configs[0]

    if selected and selected.get("db_host"):
        db_user = str(selected.get("db_user") or f"postgres.{project_ref}")
        db_host = str(selected["db_host"])
        db_port = int(selected.get("db_port") or 5432)
        if "pooler.supabase.com" in db_host and db_port == 6543:
            db_port = 5432
        db_name = str(selected.get("db_name") or "postgres")
        return f"postgresql+asyncpg://{db_user}:{encoded_pass}@{db_host}:{db_port}/{db_name}"

    return f"postgresql+asyncpg://postgres:{encoded_pass}@db.{project_ref}.supabase.co:5432/postgres"


async def provision_supabase_project(
    *,
    access_token: str,
    project_name: str = "audiobook-studio",
    region: str = "ap-southeast-1",
    organization_id: str | None = None,
    db_password: str | None = None,
    reset_db_password_if_existing: bool = True,
    migrations_dir: Path | None = None,
    poll_interval_s: float = 5.0,
    max_wait_s: float = 240.0,
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Create/reuse a Supabase project, fetch API/JWT/DB settings, and apply SQL migrations."""
    if not access_token.strip():
        raise ValueError("SUPABASE_ACCESS_TOKEN is required.")

    headers = {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
    }
    db_pass = db_password or secrets.token_hex(20)
    target_migrations_dir = migrations_dir or DEFAULT_MIGRATIONS_DIR

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=30.0)
    try:
        # 1. Resolve organization slug/ID (auto-create when the account has zero orgs)
        if organization_id:
            org_slug = organization_id
            org_id = organization_id
        else:
            orgs_resp = await client.get(f"{SUPABASE_API_BASE}/organizations", headers=headers)
            orgs_resp.raise_for_status()
            orgs = list(orgs_resp.json())
            if not orgs:
                create_org_resp = await client.post(
                    f"{SUPABASE_API_BASE}/organizations",
                    headers=headers,
                    json={"name": "Audiobook Studio"},
                )
                create_org_resp.raise_for_status()
                org = dict(create_org_resp.json())
            else:
                org = dict(orgs[0])
            org_slug = str(org.get("slug") or org["id"])
            org_id = str(org.get("id") or org_slug)

        # 2. Reuse existing active project with same name or create a new one
        projects_resp = await client.get(f"{SUPABASE_API_BASE}/projects", headers=headers)
        projects_resp.raise_for_status()
        projects = list(projects_resp.json())

        org_identifiers = {org_slug, org_id}
        existing = next(
            (
                proj
                for proj in projects
                if proj.get("name") == project_name
                and (
                    proj.get("organization_slug") in org_identifiers
                    or proj.get("organization_id") in org_identifiers
                )
                and str(proj.get("status", "")).upper() not in _INACTIVE_PROJECT_STATUSES
            ),
            None,
        )

        if existing is not None:
            project_ref = str(existing.get("ref") or existing["id"])
            actual_region = str(existing.get("region") or region)
            created = False
            if reset_db_password_if_existing and db_password is None:
                pw_resp = await client.patch(
                    f"{SUPABASE_API_BASE}/projects/{project_ref}/database/password",
                    headers=headers,
                    json={"password": db_pass},
                )
                pw_resp.raise_for_status()
        else:
            create_resp = await client.post(
                f"{SUPABASE_API_BASE}/projects",
                headers=headers,
                json={
                    "name": project_name,
                    "organization_slug": org_slug,
                    "db_pass": db_pass,
                    "region": region,
                },
            )
            create_resp.raise_for_status()
            created_payload = dict(create_resp.json())
            project_ref = str(created_payload.get("ref") or created_payload["id"])
            actual_region = str(created_payload.get("region") or region)
            created = True

        # 3. Poll until project reports ACTIVE_HEALTHY
        deadline = time.monotonic() + max_wait_s
        while True:
            status_resp = await client.get(
                f"{SUPABASE_API_BASE}/projects/{project_ref}",
                headers=headers,
            )
            status_resp.raise_for_status()
            proj_data = dict(status_resp.json())
            proj_status = str(proj_data.get("status") or "").upper()
            if proj_status == "ACTIVE_HEALTHY":
                break
            if time.monotonic() >= deadline:
                raise TimeoutError(
                    f"Supabase project {project_ref} did not reach ACTIVE_HEALTHY "
                    f"within {max_wait_s:.0f}s (last status: {proj_status})."
                )
            await asyncio.sleep(poll_interval_s)

        # 4. Fetch API keys (revealed), JWT secret, and IPv4 pooler database URI
        keys_resp = await client.get(
            f"{SUPABASE_API_BASE}/projects/{project_ref}/api-keys",
            headers=headers,
            params={"reveal": "true"},
        )
        keys_resp.raise_for_status()
        api_keys = list(keys_resp.json())
        anon_key = next(
            (
                str(k["api_key"])
                for k in api_keys
                if k.get("name") == "anon" and k.get("api_key")
            ),
            "",
        ) or next(
            (
                str(k["api_key"])
                for k in api_keys
                if k.get("type") == "publishable" and k.get("api_key")
            ),
            "",
        )
        service_role_key = next(
            (
                str(k["api_key"])
                for k in api_keys
                if k.get("name") == "service_role" and k.get("api_key")
            ),
            "",
        ) or next(
            (
                str(k["api_key"])
                for k in api_keys
                if k.get("type") == "secret" and k.get("api_key")
            ),
            "",
        )

        postgrest_resp = await client.get(
            f"{SUPABASE_API_BASE}/projects/{project_ref}/postgrest",
            headers=headers,
        )
        postgrest_resp.raise_for_status()
        jwt_secret = str(dict(postgrest_resp.json()).get("jwt_secret") or "")

        pooler_resp = await client.get(
            f"{SUPABASE_API_BASE}/projects/{project_ref}/config/database/pooler",
            headers=headers,
        )
        pooler_resp.raise_for_status()
        pooler_configs = list(pooler_resp.json()) if isinstance(pooler_resp.json(), list) else []
        database_url = _select_pooler_database_url(
            pooler_configs,
            project_ref=project_ref,
            db_pass=db_pass,
        )

        # 5. Apply sorted SQL migrations via Management API database/query endpoint
        migrations_applied: list[str] = []
        for sql_file in sorted(target_migrations_dir.glob("*.sql")):
            sql_text = sql_file.read_text(encoding="utf-8")
            query_resp = await client.post(
                f"{SUPABASE_API_BASE}/projects/{project_ref}/database/query",
                headers=headers,
                json={"query": sql_text},
            )
            query_resp.raise_for_status()
            migrations_applied.append(sql_file.name)

        return {
            "project_ref": project_ref,
            "created": created,
            "region": actual_region,
            "supabase_url": f"https://{project_ref}.supabase.co",
            "anon_key": anon_key,
            "service_role_key": service_role_key,
            "jwt_secret": jwt_secret,
            "database_url": database_url,
            "migrations_applied": migrations_applied,
        }
    finally:
        if owns_client:
            await client.aclose()


def _format_env_value(value: str) -> str:
    if any(ch.isspace() for ch in value) and not (
        len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}
    ):
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    return value


def upsert_env_file(env_path: Path, updates: dict[str, str]) -> None:
    """Atomically write/update key=value pairs in env_path with 0600 permissions."""
    resolved = env_path.resolve()
    example_path = resolved.parent / ".env.example"
    if resolved.exists():
        raw_lines = resolved.read_text(encoding="utf-8").splitlines()
    elif example_path.exists():
        raw_lines = example_path.read_text(encoding="utf-8").splitlines()
    else:
        raw_lines = []

    seen: set[str] = set()
    output_lines: list[str] = []
    for line in raw_lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in line:
            output_lines.append(line)
            continue
        key = line.split("=", 1)[0].strip()
        if key in updates:
            output_lines.append(f"{key}={_format_env_value(updates[key])}")
            seen.add(key)
        else:
            output_lines.append(line)

    for key, value in updates.items():
        if key not in seen:
            output_lines.append(f"{key}={_format_env_value(value)}")

    content = "\n".join(output_lines) + "\n"
    resolved.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=resolved.parent, prefix=".tmp_env_")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.chmod(tmp_name, 0o600)
        os.replace(tmp_name, resolved)
        os.chmod(resolved, 0o600)
    except BaseException:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise
