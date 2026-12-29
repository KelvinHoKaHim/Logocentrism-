"""Unit tests for automated Supabase + Cloudflare R2 cloud provisioner."""

from __future__ import annotations

import json
import stat
from pathlib import Path
from typing import Any

import httpx
from botocore.exceptions import ClientError

from app.services.cloud_provisioner import (
    ensure_r2_bucket_and_lifecycle,
    extract_r2_account_id,
    provision_supabase_project,
    upsert_env_file,
)


class _MockR2Client:
    def __init__(self, *, exists: bool) -> None:
        self.exists = exists
        self.created_buckets: list[str] = []
        self.lifecycle: dict[str, Any] | None = None

    def head_bucket(self, Bucket: str) -> dict[str, Any]:
        if not self.exists:
            raise ClientError(
                {"Error": {"Code": "404"}, "ResponseMetadata": {"HTTPStatusCode": 404}},
                "HeadBucket",
            )
        return {"Bucket": Bucket}

    def create_bucket(self, Bucket: str) -> dict[str, Any]:
        self.created_buckets.append(Bucket)
        self.exists = True
        return {"Bucket": Bucket}

    def put_bucket_lifecycle_configuration(
        self,
        Bucket: str,
        LifecycleConfiguration: dict[str, Any],
    ) -> None:
        del Bucket
        self.lifecycle = LifecycleConfiguration

    def get_bucket_lifecycle_configuration(self, Bucket: str) -> dict[str, Any]:
        del Bucket
        assert self.lifecycle is not None
        return self.lifecycle


def test_extract_r2_account_id() -> None:
    assert (
        extract_r2_account_id("https://0123456789abcdef0123456789abcdef.r2.cloudflarestorage.com")
        == "0123456789abcdef0123456789abcdef"
    )
    assert extract_r2_account_id("https://cdn.example.com") == ""


def test_ensure_r2_bucket_and_lifecycle_creates_and_reuses() -> None:
    mock_new = _MockR2Client(exists=False)
    created_info = ensure_r2_bucket_and_lifecycle(mock_new, "audiobook-studio")
    assert created_info == {
        "bucket_name": "audiobook-studio",
        "created": True,
        "lifecycle_verified": True,
    }
    assert mock_new.created_buckets == ["audiobook-studio"]
    assert mock_new.lifecycle is not None

    mock_existing = _MockR2Client(exists=True)
    reused_info = ensure_r2_bucket_and_lifecycle(mock_existing, "audiobook-studio")
    assert reused_info == {
        "bucket_name": "audiobook-studio",
        "created": False,
        "lifecycle_verified": True,
    }
    assert mock_existing.created_buckets == []


async def test_provision_supabase_project_creates_polls_and_migrates(tmp_path: Path) -> None:
    migrations_dir = tmp_path / "migrations"
    migrations_dir.mkdir()
    (migrations_dir / "001_init.sql").write_text("CREATE TABLE a (id INT);", encoding="utf-8")
    (migrations_dir / "002_seed.sql").write_text("INSERT INTO a VALUES (1);", encoding="utf-8")

    status_polls = 0
    executed_queries: list[str] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal status_polls
        path = request.url.path
        method = request.method

        if method == "GET" and path == "/v1/organizations":
            return httpx.Response(
                200, json=[{"id": "org-1", "slug": "personal-slug", "name": "Personal"}]
            )
        if method == "GET" and path == "/v1/projects":
            return httpx.Response(200, json=[])
        if method == "POST" and path == "/v1/projects":
            body = json.loads(request.content.decode("utf-8"))
            assert body["name"] == "audiobook-studio"
            assert body["organization_slug"] == "personal-slug"
            assert "organization_id" not in body
            assert body["region"] == "ap-southeast-1"
            return httpx.Response(
                201,
                json={
                    "id": "projref123",
                    "ref": "projref123",
                    "region": "ap-southeast-1",
                    "status": "COMING_UP",
                },
            )
        if method == "GET" and path == "/v1/projects/projref123":
            status_polls += 1
            state = "COMING_UP" if status_polls == 1 else "ACTIVE_HEALTHY"
            return httpx.Response(200, json={"id": "projref123", "status": state})
        if method == "GET" and path == "/v1/projects/projref123/api-keys":
            assert request.url.params.get("reveal") == "true"
            return httpx.Response(
                200,
                json=[
                    {"name": "anon", "api_key": "anon-tok"},
                    {"name": "service_role", "api_key": "srv-tok"},
                ],
            )
        if method == "GET" and path == "/v1/projects/projref123/postgrest":
            return httpx.Response(200, json={"jwt_secret": "jwt-sec"})
        if method == "GET" and path == "/v1/projects/projref123/config/database/pooler":
            return httpx.Response(
                200,
                json=[
                    {
                        "pool_mode": "transaction",
                        "db_host": "aws-0-ap-southeast-1.pooler.supabase.com",
                        "db_port": 6543,
                        "db_user": "postgres.projref123",
                        "db_name": "postgres",
                    },
                    {
                        "pool_mode": "session",
                        "db_host": "aws-0-ap-southeast-1.pooler.supabase.com",
                        "db_port": 5432,
                        "db_user": "postgres.projref123",
                        "db_name": "postgres",
                    },
                ],
            )
        if method == "POST" and path == "/v1/projects/projref123/database/query":
            body = json.loads(request.content.decode("utf-8"))
            executed_queries.append(body["query"])
            return httpx.Response(201, json=[])
        raise AssertionError(f"Unexpected request: {method} {path}")

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as client:
        result = await provision_supabase_project(
            access_token="sbp_test",
            region="ap-southeast-1",
            db_password="fixedhexpassword",
            migrations_dir=migrations_dir,
            poll_interval_s=0.0,
            max_wait_s=5.0,
            http_client=client,
        )

    assert result["project_ref"] == "projref123"
    assert result["created"] is True
    assert result["region"] == "ap-southeast-1"
    assert result["supabase_url"] == "https://projref123.supabase.co"
    assert result["anon_key"] == "anon-tok"
    assert result["service_role_key"] == "srv-tok"
    assert result["jwt_secret"] == "jwt-sec"
    assert result["database_url"] == (
        "postgresql+asyncpg://postgres.projref123:fixedhexpassword"
        "@aws-0-ap-southeast-1.pooler.supabase.com:5432/postgres"
    )
    assert result["migrations_applied"] == ["001_init.sql", "002_seed.sql"]
    assert len(executed_queries) == 2
    assert status_polls == 2


async def test_provision_supabase_project_auto_creates_org_when_empty(tmp_path: Path) -> None:
    migrations_dir = tmp_path / "migrations"
    migrations_dir.mkdir()
    (migrations_dir / "001_init.sql").write_text("SELECT 1;", encoding="utf-8")

    org_created = False

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal org_created
        path = request.url.path
        method = request.method

        if method == "GET" and path == "/v1/organizations":
            return httpx.Response(200, json=[])
        if method == "POST" and path == "/v1/organizations":
            body = json.loads(request.content.decode("utf-8"))
            assert body == {"name": "Audiobook Studio"}
            org_created = True
            return httpx.Response(
                201,
                json={"id": "org-new", "slug": "org-slug", "name": "Audiobook Studio"},
            )
        if method == "GET" and path == "/v1/projects":
            return httpx.Response(200, json=[])
        if method == "POST" and path == "/v1/projects":
            body = json.loads(request.content.decode("utf-8"))
            assert body["organization_slug"] == "org-slug"
            return httpx.Response(
                201,
                json={"id": "ref-new", "ref": "ref-new", "region": "ap-southeast-1"},
            )
        if method == "GET" and path == "/v1/projects/ref-new":
            return httpx.Response(200, json={"ref": "ref-new", "status": "ACTIVE_HEALTHY"})
        if method == "GET" and path == "/v1/projects/ref-new/api-keys":
            assert request.url.params.get("reveal") == "true"
            return httpx.Response(
                200,
                json=[
                    {"name": "anon", "api_key": None},
                    {"name": "default", "type": "publishable", "api_key": "sb_pub"},
                    {"name": "default", "type": "secret", "api_key": "sb_sec"},
                ],
            )
        if method == "GET" and path == "/v1/projects/ref-new/postgrest":
            return httpx.Response(200, json={"jwt_secret": "jwt-new"})
        if method == "GET" and path == "/v1/projects/ref-new/config/database/pooler":
            return httpx.Response(
                200,
                json=[
                    {
                        "pool_mode": "transaction",
                        "db_host": "aws-0-ap-southeast-1.pooler.supabase.com",
                        "db_port": 6543,
                        "db_user": "postgres.ref-new",
                        "db_name": "postgres",
                    }
                ],
            )
        if method == "POST" and path == "/v1/projects/ref-new/database/query":
            return httpx.Response(201, json=[])
        raise AssertionError(f"Unexpected request: {method} {path}")

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as client:
        result = await provision_supabase_project(
            access_token="sbp_test",
            db_password="pw with@sym",
            migrations_dir=migrations_dir,
            poll_interval_s=0.0,
            max_wait_s=5.0,
            http_client=client,
        )

    assert org_created is True
    assert result["project_ref"] == "ref-new"
    assert result["anon_key"] == "sb_pub"
    assert result["service_role_key"] == "sb_sec"
    assert result["database_url"] == (
        "postgresql+asyncpg://postgres.ref-new:pw%20with%40sym"
        "@aws-0-ap-southeast-1.pooler.supabase.com:5432/postgres"
    )
    assert result["migrations_applied"] == ["001_init.sql"]


def test_upsert_env_file_copies_example_and_sets_0600(tmp_path: Path) -> None:
    example = tmp_path / ".env.example"
    example.write_text(
        "# Comment preserved\nSTORAGE_MODE=local\nR2_BUCKET_NAME=old-bucket\n",
        encoding="utf-8",
    )
    env_path = tmp_path / ".env"

    upsert_env_file(
        env_path,
        {
            "STORAGE_MODE": "r2",
            "R2_BUCKET_NAME": "audiobook-studio",
            "NEW_KEY": "new-value",
            "RUNPOD_TRAINING_GPU_TYPE": "NVIDIA L4",
            "ALREADY_QUOTED": '"NVIDIA A100"',
        },
    )

    text = env_path.read_text(encoding="utf-8")
    assert "# Comment preserved" in text
    assert "STORAGE_MODE=r2" in text
    assert "R2_BUCKET_NAME=audiobook-studio" in text
    assert "NEW_KEY=new-value" in text
    assert 'RUNPOD_TRAINING_GPU_TYPE="NVIDIA L4"' in text
    assert 'ALREADY_QUOTED="NVIDIA A100"' in text
    mode = stat.S_IMODE(env_path.stat().st_mode)
    assert mode == 0o600
