"""Guardrails, R2 lifecycle, deploy configs, and real 1-ch PDF/EPUB tests (T7.3)."""

from __future__ import annotations

import asyncio
import json
import logging
import subprocess
import tempfile
import tomllib
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from urllib.parse import urlparse

import pymupdf
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings, get_settings
from app.db import Base, create_db_engine, seed_starter_voices
from app.db.session import get_db_session
from app.main import create_app
from app.services.guardrails import (
    estimate_book_cost,
    record_user_usage,
    reset_in_memory_usage,
)
from app.services.r2_lifecycle import (
    apply_r2_lifecycle_rules,
    build_r2_lifecycle_configuration,
    verify_r2_lifecycle_rules,
)
from app.services.storage import LocalDiskStorageBackend
from app.tasks.pipeline import get_storage_dep
from tests.book_wait import wait_for_book_status
from tests.test_api_e2e import _build_fiction_epub, _build_wav_bytes

REPO_ROOT = Path(__file__).resolve().parents[3]


def _make_test_app(
    tmp_path: Path,
    *,
    max_book_estimated_cost_usd: float = 3.00,
    daily_user_token_limit: int = 2_000_000,
    daily_user_gpu_seconds_limit: int = 3_600,
):
    reset_in_memory_usage()
    db_path = tmp_path / "guardrails.db"
    db_url = f"sqlite+aiosqlite:///{db_path}"
    storage_dir = tmp_path / "storage"
    storage = LocalDiskStorageBackend(storage_dir, public_base_url="http://testserver")
    settings = Settings(
        app_env="test",
        storage_mode="local",
        local_storage_path=str(storage_dir),
        llm_mode="mock",
        tts_provider="mock",
        auto_seed_demo=False,
        max_book_estimated_cost_usd=max_book_estimated_cost_usd,
        daily_user_token_limit=daily_user_token_limit,
        daily_user_gpu_seconds_limit=daily_user_gpu_seconds_limit,
    )
    engine = create_db_engine(db_url)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    async def _init() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with session_factory() as session:
            async with session.begin():
                await seed_starter_voices(session)

    asyncio.run(_init())

    app = create_app()

    async def _override_db() -> AsyncIterator[AsyncSession]:
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_storage_dep] = lambda: storage
    app.dependency_overrides[get_settings] = lambda: settings
    return app, engine


def _build_one_chapter_pdf() -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    lines = [
        (72, 72, "Chapter 1: Victoria Harbour Morning", 18),
        (
            72,
            116,
            "Fog drifted slowly across Central Pier as early commuters stepped off the ferry.",
            12,
        ),
        (
            72,
            144,
            "The city's maritime archive opened at nine o'clock sharp every weekday morning.",
            12,
        ),
        (
            72,
            172,
            "Historians traced decades of shipping routes across the Pearl River Delta.",
            12,
        ),
        (
            72,
            200,
            "Every ledger entry preserved names, cargo weights, and monsoon arrival times.",
            12,
        ),
    ]
    for x, y, text, fontsize in lines:
        page.insert_text((x, y), text, fontsize=fontsize)
    return doc.tobytes()


def test_cost_alert_threshold_and_estimate_endpoint(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    small = estimate_book_cost(char_count=1200, chapter_count=1, mode="fiction", max_cost_usd=3.0)
    assert small.cost_alert is False
    assert small.alert_message is None

    with caplog.at_level(logging.WARNING):
        huge = estimate_book_cost(
            char_count=2_500_000,
            chapter_count=40,
            mode="fiction",
            max_cost_usd=3.0,
        )
    assert huge.cost_alert is True
    assert huge.alert_message is not None and "$3.00" in huge.alert_message
    assert any("COST_ALERT" in rec.message for rec in caplog.records)

    doubao = estimate_book_cost(
        char_count=1200,
        chapter_count=1,
        mode="fiction",
        tts_engine="doubao_pro",
        max_cost_usd=3.0,
    )
    assert doubao.cost_alert is True
    assert doubao.alert_message is not None and "Doubao" in doubao.alert_message

    app, engine = _make_test_app(tmp_path, max_book_estimated_cost_usd=0.0001)
    user_id = str(uuid.uuid4())
    try:
        with TestClient(app) as client:
            est_resp = client.post(
                "/v1/books/estimate",
                json={"char_count": 50000, "chapter_count": 5, "mode": "fiction"},
            )
            assert est_resp.status_code == 200
            assert est_resp.json()["cost_alert"] is True

            presign = client.post(
                "/v1/books/presign-upload",
                json={"source_format": "epub"},
                headers={"X-User-Id": user_id},
            )
            client.put(
                urlparse(presign.json()["upload_url"]).path,
                content=_build_fiction_epub(),
                headers={"Content-Type": "application/epub+zip"},
            )
            created = client.post(
                "/v1/books",
                json={
                    "id": presign.json()["resource_id"],
                    "title": "Alert Book",
                    "source_r2_key": presign.json()["r2_key"],
                    "source_format": "epub",
                    "mode": "fiction",
                    "primary_lang": "yue",
                },
                headers={"X-User-Id": user_id},
            )
            assert created.status_code == 201
            directed = wait_for_book_status(
                client,
                created.json()["id"],
                headers={"X-User-Id": user_id},
            )
            progress = directed["progress_json"]
            assert progress["cost_alert"] is True
            assert progress["cost_alert_message"] is not None
            assert progress["tokens_used"] > 0
    finally:
        reset_in_memory_usage()
        asyncio.run(engine.dispose())


def test_daily_token_and_gpu_rate_limits_return_429(tmp_path: Path) -> None:
    app, engine = _make_test_app(
        tmp_path,
        daily_user_token_limit=2000,
        daily_user_gpu_seconds_limit=100,
    )
    user_a = uuid.uuid4()
    user_b = uuid.uuid4()
    headers_a = {"X-User-Id": str(user_a)}
    headers_b = {"X-User-Id": str(user_b)}

    try:
        with TestClient(app) as client:
            # Token limit: first voice tag uses 1500 tokens (allowed), second requires +1500 -> 429
            pv1 = client.post("/v1/voices/presign-upload", json={}, headers=headers_a)
            client.put(
                urlparse(pv1.json()["upload_url"]).path,
                content=_build_wav_bytes(),
                headers={"Content-Type": "audio/wav"},
            )
            cv1 = client.post(
                "/v1/voices",
                json={
                    "id": pv1.json()["resource_id"],
                    "name": "Voice One",
                    "raw_r2_key": pv1.json()["r2_key"],
                    "lang_hint": "yue",
                },
                headers=headers_a,
            )
            assert cv1.status_code == 201
            voice_id = cv1.json()["id"]

            usage_a = client.get("/v1/books/usage/daily", headers=headers_a)
            assert usage_a.status_code == 200
            assert usage_a.json()["tokens_used"] == 1500

            pv2 = client.post("/v1/voices/presign-upload", json={}, headers=headers_a)
            client.put(
                urlparse(pv2.json()["upload_url"]).path,
                content=_build_wav_bytes(),
                headers={"Content-Type": "audio/wav"},
            )
            cv2 = client.post(
                "/v1/voices",
                json={
                    "id": pv2.json()["resource_id"],
                    "name": "Voice Two",
                    "raw_r2_key": pv2.json()["r2_key"],
                    "lang_hint": "yue",
                },
                headers=headers_a,
            )
            assert cv2.status_code == 429

            # Another user has an independent daily quota
            pv_b = client.post("/v1/voices/presign-upload", json={}, headers=headers_b)
            client.put(
                urlparse(pv_b.json()["upload_url"]).path,
                content=_build_wav_bytes(),
                headers={"Content-Type": "audio/wav"},
            )
            cv_b = client.post(
                "/v1/voices",
                json={
                    "id": pv_b.json()["resource_id"],
                    "name": "User B Voice",
                    "raw_r2_key": pv_b.json()["r2_key"],
                    "lang_hint": "en",
                },
                headers=headers_b,
            )
            assert cv_b.status_code == 201

            # GPU limit: training requires 600s > 100s limit -> 429
            for clip_idx in range(1, 5):
                extra = client.post(
                    "/v1/voices/presign-upload",
                    json={"voice_id": voice_id, "clip_idx": clip_idx},
                    headers=headers_a,
                )
                client.put(
                    urlparse(extra.json()["upload_url"]).path,
                    content=_build_wav_bytes(),
                    headers={"Content-Type": "audio/wav"},
                )
            tr_resp = client.post(f"/v1/voices/{voice_id}/train", headers=headers_a)
            assert tr_resp.status_code == 429

            # GPU limit on render_book: fresh user_c has 0 tokens used and 99.5s/100s GPU used
            user_c = uuid.uuid4()
            headers_c = {"X-User-Id": str(user_c)}
            record_user_usage(user_c, gpu_seconds=99.5)
            pb = client.post(
                "/v1/books/presign-upload",
                json={"source_format": "epub"},
                headers=headers_c,
            )
            client.put(
                urlparse(pb.json()["upload_url"]).path,
                content=_build_fiction_epub(),
                headers={"Content-Type": "application/epub+zip"},
            )
            created_c = client.post(
                "/v1/books",
                json={
                    "id": pb.json()["resource_id"],
                    "title": "Quota Test",
                    "source_r2_key": pb.json()["r2_key"],
                    "source_format": "epub",
                    "mode": "fiction",
                    "primary_lang": "yue",
                },
                headers=headers_c,
            )
            assert created_c.status_code == 201
            wait_for_book_status(client, created_c.json()["id"], headers=headers_c)
            render_resp = client.post(
                f"/v1/books/{created_c.json()['id']}/render",
                headers=headers_c,
            )
            assert render_resp.status_code == 429
    finally:
        reset_in_memory_usage()
        asyncio.run(engine.dispose())


def test_r2_lifecycle_policy_and_apply_mock() -> None:
    file_policy = json.loads((REPO_ROOT / "infra" / "r2-lifecycle.json").read_text("utf-8"))
    built_policy = build_r2_lifecycle_configuration()
    assert file_policy == built_policy
    assert verify_r2_lifecycle_rules(file_policy) is True

    # Reject dangerous rule expiring permanent books/ prefix
    bad_policy = {
        "Rules": [
            {
                "ID": "bad-expire",
                "Status": "Enabled",
                "Filter": {"Prefix": "books/"},
                "Expiration": {"Days": 7},
            }
        ]
    }
    assert verify_r2_lifecycle_rules(bad_policy) is False

    class _MockS3:
        def __init__(self) -> None:
            self.stored: dict | None = None

        def put_bucket_lifecycle_configuration(self, Bucket: str, LifecycleConfiguration: dict):
            assert Bucket == "audiobook-studio"
            self.stored = LifecycleConfiguration

        def get_bucket_lifecycle_configuration(self, Bucket: str) -> dict:
            assert Bucket == "audiobook-studio"
            assert self.stored is not None
            return self.stored

    mock_s3 = _MockS3()
    applied = apply_r2_lifecycle_rules(mock_s3, "audiobook-studio")
    assert verify_r2_lifecycle_rules(applied) is True


def test_deploy_configs_hk_sg_and_dockerfile() -> None:
    fly_cfg = tomllib.loads((REPO_ROOT / "fly.toml").read_text("utf-8"))
    assert fly_cfg["primary_region"] == "hkg"
    # Single-machine deploy runs jobs inline; arq + worker process needs Redis.
    assert fly_cfg["env"]["JOB_EXECUTION_MODE"] in ("inline", "arq")
    if fly_cfg["env"]["JOB_EXECUTION_MODE"] == "arq":
        assert "worker" in fly_cfg["processes"]
    assert fly_cfg["http_service"]["checks"][0]["path"] == "/health"

    railway_cfg = tomllib.loads((REPO_ROOT / "railway.toml").read_text("utf-8"))
    assert railway_cfg["build"]["builder"] == "DOCKERFILE"
    assert railway_cfg["deploy"]["healthcheckPath"] == "/health"
    assert railway_cfg["deploy"]["region"] == "asia-southeast1"

    dockerfile = (REPO_ROOT / "services" / "api" / "Dockerfile").read_text("utf-8")
    assert "ffmpeg" in dockerfile
    assert "libsndfile1" in dockerfile
    assert "uvicorn" in dockerfile


def test_arq_job_execution_mode_enqueues_nonblocking(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.routers import books as books_router

    app, engine = _make_test_app(tmp_path)
    storage_dir = tmp_path / "storage"
    arq_settings = Settings(
        app_env="test",
        storage_mode="local",
        local_storage_path=str(storage_dir),
        llm_mode="mock",
        tts_provider="mock",
        auto_seed_demo=False,
        job_execution_mode="arq",
    )
    app.dependency_overrides[get_settings] = lambda: arq_settings

    enqueued: list[tuple[str, tuple]] = []

    async def _fake_enqueue(settings: Settings, task_name: str, *args: object) -> str:
        del settings
        enqueued.append((task_name, args))
        return "fake-arq-job-id"

    monkeypatch.setattr(books_router, "enqueue_arq_job", _fake_enqueue)

    user_id = str(uuid.uuid4())
    headers = {"X-User-Id": user_id}
    try:
        with TestClient(app) as client:
            presign = client.post(
                "/v1/books/presign-upload",
                json={"source_format": "epub"},
                headers=headers,
            )
            client.put(
                urlparse(presign.json()["upload_url"]).path,
                content=_build_fiction_epub(),
                headers={"Content-Type": "application/epub+zip"},
            )
            created = client.post(
                "/v1/books",
                json={
                    "id": presign.json()["resource_id"],
                    "title": "Queued Book",
                    "source_r2_key": presign.json()["r2_key"],
                    "source_format": "epub",
                    "mode": "fiction",
                    "primary_lang": "yue",
                },
                headers=headers,
            )
            assert created.status_code == 201
            assert created.json()["status"] == "uploaded"
            assert len(enqueued) == 1
            assert enqueued[0][0] == "book_direct_task"
            assert enqueued[0][1][0] == created.json()["id"]
    finally:
        reset_in_memory_usage()
        asyncio.run(engine.dispose())


def test_real_one_chapter_pdf_and_epub_end_to_end_aac(tmp_path: Path) -> None:
    app, engine = _make_test_app(tmp_path)
    user_id = str(uuid.uuid4())
    headers = {"X-User-Id": user_id}

    samples = [
        ("pdf", "application/pdf", _build_one_chapter_pdf(), "nonfiction", "en"),
        ("epub", "application/epub+zip", _build_fiction_epub(), "fiction", "yue"),
    ]
    try:
        with TestClient(app) as client:
            for fmt, content_type, payload, mode, lang in samples:
                presign = client.post(
                    "/v1/books/presign-upload",
                    json={"source_format": fmt},
                    headers=headers,
                )
                assert presign.status_code == 200
                put_resp = client.put(
                    urlparse(presign.json()["upload_url"]).path,
                    content=payload,
                    headers={"Content-Type": content_type},
                )
                assert put_resp.status_code == 200

                created = client.post(
                    "/v1/books",
                    json={
                        "id": presign.json()["resource_id"],
                        "title": f"1-Ch Real {fmt.upper()}",
                        "source_r2_key": presign.json()["r2_key"],
                        "source_format": fmt,
                        "mode": mode,
                        "primary_lang": lang,
                    },
                    headers=headers,
                )
                assert created.status_code == 201
                book_id = created.json()["id"]
                directed = wait_for_book_status(client, book_id, headers=headers)
                assert directed["status"] == "awaiting_cast_review"
                chapter_id = directed["chapters"][0]["id"]

                cast = client.get(f"/v1/books/{book_id}/cast", headers=headers)
                assert cast.status_code == 200
                assert cast.json()["narrator"] is not None

                rendered = client.post(f"/v1/books/{book_id}/render", headers=headers)
                assert rendered.status_code == 200
                ready = wait_for_book_status(
                    client, book_id, wanted={"ready", "failed"}, headers=headers
                )
                assert ready["status"] == "ready"
                assert ready["progress_json"]["gpu_seconds_used"] > 0

                pb = client.get(
                    f"/v1/books/{book_id}/chapters/{chapter_id}/playback",
                    headers=headers,
                )
                assert pb.status_code == 200
                manifest = pb.json()["sync_manifest"]
                assert len(manifest["lines"]) >= 3
                assert manifest["lines"][0]["start_ms"] == 0
                for idx in range(1, len(manifest["lines"])):
                    assert (
                        manifest["lines"][idx]["start_ms"]
                        >= manifest["lines"][idx - 1]["end_ms"]
                    )

                m4a_bytes = client.get(urlparse(pb.json()["audio_url"]).path).content
                with tempfile.NamedTemporaryFile(suffix=".m4a") as tmp_m4a:
                    tmp_m4a.write(m4a_bytes)
                    tmp_m4a.flush()
                    probe = subprocess.run(
                        [
                            "ffprobe",
                            "-v",
                            "error",
                            "-select_streams",
                            "a:0",
                            "-show_entries",
                            "stream=codec_name",
                            "-of",
                            "csv=p=0",
                            tmp_m4a.name,
                        ],
                        capture_output=True,
                        text=True,
                        check=True,
                    )
                    assert probe.stdout.strip() == "aac"
    finally:
        reset_in_memory_usage()
        asyncio.run(engine.dispose())


def test_e2e_smoke_verifier_against_asgi_app(tmp_path: Path) -> None:
    import httpx

    from app.services.e2e_verifier import run_e2e_smoke_verification

    app, engine = _make_test_app(tmp_path)

    async def _run() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            report = await run_e2e_smoke_verification(
                "http://testserver",
                http_client=client,
            )
        assert report.passed is True
        assert report.health_ok is True
        assert report.voice_count == 6
        assert report.line_count >= 2
        assert report.audio_bytes_len > 64
        assert report.updated_duration_ms > 0

    try:
        asyncio.run(_run())
    finally:
        reset_in_memory_usage()
        asyncio.run(engine.dispose())


def test_build_r2_cors_configuration() -> None:
    from app.services.r2_lifecycle import build_r2_cors_configuration

    cfg = build_r2_cors_configuration()
    rules = cfg["CORSRules"]
    assert len(rules) == 1
    rule = rules[0]
    assert rule["AllowedOrigins"] == ["*"]
    assert set(rule["AllowedMethods"]) == {"GET", "HEAD", "PUT"}
    assert "Content-Range" in rule["ExposeHeaders"]
    assert "Accept-Ranges" in rule["ExposeHeaders"]
