"""Tests for Runpod Serverless CPU PDF parser client, deployer, and pipeline offload."""

from __future__ import annotations

import asyncio
import json
import uuid
from pathlib import Path
from typing import Any

import httpx
import pymupdf
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db import Base, create_db_engine, seed_starter_voices
from app.db.models import Book, Job
from app.services.parsers.control import ParseCancelled
from app.services.parsers.models import ParsedBook, ParsedChapter
from app.services.parsers.pdf_parser import (
    LowTextPDFError,
    configure_onnx_cpu_runtime,
    detect_effective_cpu_limit,
    parse_pdf,
)
from app.services.parsers.runpod_pdf_client import (
    RunPodPDFParserClient,
    deploy_pdf_parser_endpoint,
    deserialize_parsed_book_gz,
    serialize_parsed_book_gz,
)
from app.services.storage import LocalDiskStorageBackend, parsed_pdf_result_key
from app.services.tts.runpod_voxcpm import RunPodDispatchError
from app.tasks.pipeline import run_book_direct_job


def _sample_parsed_book() -> ParsedBook:
    return ParsedBook(
        title="Sample Monograph",
        author="Ada Example",
        language="en",
        description="Test description",
        cover_bytes=b"\xff\xd8\xff\xe0fake-jpeg-bytes",
        cover_mime_type="image/jpeg",
        chapters=[
            ParsedChapter(
                chapter_index=0,
                title="Chapter 1",
                heading_path="Chapter 1",
                paragraphs=["First paragraph.", "Second paragraph."],
                text="First paragraph.\n\nSecond paragraph.",
            )
        ],
    )


def _sample_pdf_bytes(pages: int = 3) -> bytes:
    doc = pymupdf.open()
    doc.set_metadata({"title": "Batch Parity Book", "author": "Test"})
    for idx in range(pages):
        page = doc.new_page()
        page.insert_text((72, 80), f"Section {idx + 1}", fontsize=18)
        page.insert_text(
            (72, 130),
            f"Body sentence number {idx + 1} validating batched layout extraction.",
            fontsize=11,
        )
    data = doc.tobytes()
    doc.close()
    return data


def test_parse_pdf_batched_matches_unbatched_and_reports_progress() -> None:
    pdf_bytes = _sample_pdf_bytes(pages=4)
    unbatched = parse_pdf(pdf_bytes)
    progress: list[tuple[int, int]] = []
    batched = parse_pdf(
        pdf_bytes,
        page_batch_size=2,
        progress_callback=lambda done, total: progress.append((done, total)),
    )
    assert batched == unbatched
    assert progress == [(2, 4), (4, 4)]


def test_detect_effective_cpu_limit_cgroup_v2(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("PDF_LAYOUT_THREADS", raising=False)
    cg_dir = tmp_path / "cgroup"
    cg_dir.mkdir()
    (cg_dir / "cpu.max").write_text("400000 100000\n", encoding="utf-8")
    count, source = detect_effective_cpu_limit(max_threads=8, cgroup_root=cg_dir)
    assert count == 4
    assert source == "cgroup_v2:cpu.max"

    (cg_dir / "cpu.max").write_text("max 100000\n", encoding="utf-8")
    fallback_count, fallback_source = detect_effective_cpu_limit(max_threads=8, cgroup_root=cg_dir)
    assert 1 <= fallback_count <= 8
    assert fallback_source != "cgroup_v2:cpu.max"

    monkeypatch.setenv("PDF_LAYOUT_THREADS", "3")
    env_count, env_source = detect_effective_cpu_limit(max_threads=8, cgroup_root=cg_dir)
    assert env_count == 3
    assert env_source == "env:PDF_LAYOUT_THREADS"


def test_configure_onnx_cpu_runtime_preserves_explicit_threads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import onnxruntime as ort

    recorded: list[tuple[int, int, str | None]] = []

    class _FakeSession:
        def __init__(
            self,
            path_or_bytes: Any,
            sess_options: Any = None,
            providers: Any = None,
            provider_options: Any = None,
            **kwargs: Any,
        ) -> None:
            del path_or_bytes, providers, provider_options, kwargs
            assert sess_options is not None
            recorded.append(
                (
                    sess_options.intra_op_num_threads,
                    sess_options.inter_op_num_threads,
                    sess_options.execution_mode.name,
                )
            )

    monkeypatch.setenv("PDF_LAYOUT_THREADS", "3")
    monkeypatch.setattr(ort, "InferenceSession", _FakeSession)
    info = configure_onnx_cpu_runtime(max_threads=8)
    assert info["effective_cpus"] == 3

    ort.InferenceSession("default.onnx")
    explicit = ort.SessionOptions()
    explicit.intra_op_num_threads = 1
    explicit.inter_op_num_threads = 1
    ort.InferenceSession("explicit.onnx", sess_options=explicit)

    assert recorded[0] == (3, 1, "ORT_SEQUENTIAL")
    assert recorded[1] == (1, 1, "ORT_SEQUENTIAL")


def test_serialize_roundtrip_parsed_book_gz() -> None:
    book = _sample_parsed_book()
    gz = serialize_parsed_book_gz(book)
    assert deserialize_parsed_book_gz(gz) == book


def test_client_polls_progress_loads_result_and_cleans_up(tmp_path: Path) -> None:
    storage = LocalDiskStorageBackend(tmp_path / "store")
    book_id = uuid.uuid4()
    result_key = parsed_pdf_result_key(book_id)
    expected = _sample_parsed_book()
    calls: list[tuple[str, str]] = []
    poll_count = 0

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal poll_count
        calls.append((request.method, str(request.url)))
        if request.method == "POST" and request.url.path.endswith("/run"):
            body = json.loads(request.content)
            assert body["input"]["result_r2_key"] == result_key
            return httpx.Response(200, json={"id": "job-123", "status": "IN_QUEUE"})
        if request.method == "GET" and request.url.path.endswith("/status/job-123"):
            poll_count += 1
            if poll_count == 1:
                return httpx.Response(
                    200,
                    json={
                        "id": "job-123",
                        "status": "IN_PROGRESS",
                        "output": {"stage": "parsing", "pages_done": 25, "pages_total": 100},
                    },
                )
            storage.put_bytes(
                result_key,
                serialize_parsed_book_gz(expected),
                content_type="application/gzip",
            )
            return httpx.Response(
                200,
                json={
                    "id": "job-123",
                    "status": "COMPLETED",
                    "output": {"ok": True, "result_r2_key": result_key},
                },
            )
        return httpx.Response(404)

    progress: list[tuple[int, int]] = []

    async def _on_progress(done: int, total: int) -> None:
        progress.append((done, total))

    async def _run() -> ParsedBook:
        async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
            client = RunPodPDFParserClient(
                api_key="rp_test",
                endpoint_id="ep_pdf",
                storage=storage,
                poll_interval_seconds=0.0,
                http_client=http,
            )
            return await client.parse_pdf_from_storage(
                book_id=book_id,
                source_r2_key="uploads/u1/b1/source.pdf",
                on_progress=_on_progress,
            )

    parsed = asyncio.run(_run())
    assert parsed == expected
    assert progress == [(25, 100)]
    assert not storage.object_exists(result_key)


def test_client_propagates_low_text_and_failures(tmp_path: Path) -> None:
    storage = LocalDiskStorageBackend(tmp_path / "store")

    def _make_handler(status_json: dict[str, Any]):
        def _handler(request: httpx.Request) -> httpx.Response:
            if request.method == "POST":
                return httpx.Response(200, json={"id": "job-err", "status": "IN_QUEUE"})
            return httpx.Response(200, json=status_json)

        return _handler

    async def _run(status_json: dict[str, Any]) -> None:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(_make_handler(status_json))
        ) as http:
            client = RunPodPDFParserClient(
                api_key="rp_test",
                endpoint_id="ep_pdf",
                storage=storage,
                poll_interval_seconds=0.0,
                http_client=http,
            )
            await client.parse_pdf_from_storage(
                book_id=uuid.uuid4(),
                source_r2_key="uploads/u1/b1/source.pdf",
            )

    with pytest.raises(LowTextPDFError):
        asyncio.run(
            _run(
                {
                    "id": "job-err",
                    "status": "COMPLETED",
                    "output": {
                        "ok": False,
                        "error_code": "LOW_TEXT_PDF",
                        "error_message": "Empty PDF",
                    },
                }
            )
        )

    with pytest.raises(RunPodDispatchError):
        asyncio.run(_run({"id": "job-err", "status": "FAILED", "error": "boom"}))


def test_deploy_pdf_parser_endpoint_creates_cpu_endpoint_and_strips_env() -> None:
    captured: list[tuple[str, str, dict[str, Any] | None]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        captured.append((request.method, str(request.url), body))
        if request.method == "GET":
            return httpx.Response(
                200,
                json={
                    "endpoints": [
                        {"id": "3fd26rycjix397", "name": "audiobook-gptsovits-v2pro"},
                        {"id": "gjv214xy7c0qwa", "name": "audiobook-voxcpm2"},
                    ]
                },
            )
        assert request.method == "POST"
        return httpx.Response(
            201,
            json={
                "id": "cpu_ep_1",
                "name": "audiobook-pdf-parser",
                "cpu": body["cpu"],
                "workers": body["workers"],
                "env": {"R2_SECRET_ACCESS_KEY": "must-not-leak"},
            },
        )

    settings = Settings(
        app_env="test",
        runpod_api_key="rp_test",
        r2_endpoint_url="https://example.r2.cloudflarestorage.com",
        r2_bucket_name="audiobook-studio",
        r2_access_key_id="ak",
        r2_secret_access_key="sk",
    )

    async def _run() -> dict[str, Any]:
        async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
            return await deploy_pdf_parser_endpoint(
                image_name="ghcr.io/kelvinhokahim/logocentrism-api:pdf-worker-sha-1234567",
                settings=settings,
                http_client=http,
            )

    result = asyncio.run(_run())
    assert result["action"] == "created"
    assert result["endpoint_id"] == "cpu_ep_1"
    assert "env" not in result["endpoint"]
    create_body = captured[1][2]
    assert create_body is not None
    assert "gpu" not in create_body
    assert create_body["type"] == "QUEUE"
    assert create_body["workers"]["min"] == 0
    assert create_body["workers"]["max"] == 1
    assert create_body["flashboot"] == "OFF"
    assert {"id": "cpu3c", "vcpuCount": 4} in create_body["cpu"]


def test_run_book_direct_job_offloads_pdf_without_downloading_source(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    storage = LocalDiskStorageBackend(tmp_path / "store")
    source_key = "uploads/u1/b1/source.pdf"
    storage.put_bytes(source_key, b"%PDF-fake", content_type="application/pdf")

    orig_get_bytes = storage.get_bytes

    def _guarded_get_bytes(key: str) -> bytes:
        if key == source_key:
            raise AssertionError("API must not download source PDF when PDF_PARSER_MODE=runpod")
        return orig_get_bytes(key)

    monkeypatch.setattr(storage, "get_bytes", _guarded_get_bytes)

    expected = _sample_parsed_book()
    seen_progress: list[tuple[int, int]] = []
    seen_progress_json: list[dict[str, Any]] = []
    session_holder: dict[str, AsyncSession] = {}

    async def _fake_parse_from_storage(
        self: RunPodPDFParserClient,
        *,
        book_id: uuid.UUID | str,
        source_r2_key: str,
        footnote_mode: str = "skip",
        min_chars_per_page: int = 35,
        on_progress: Any = None,
        should_stop: Any = None,
    ) -> ParsedBook:
        del self, footnote_mode, min_chars_per_page, should_stop
        assert source_r2_key == source_key
        if on_progress is not None:
            await on_progress(10, 20)
            seen_progress.append((10, 20))
        live_session = session_holder["session"]
        live = await live_session.get(Book, book_id)
        if live is not None:
            await live_session.refresh(live)
            seen_progress_json.append(dict(live.progress_json or {}))
        return expected

    monkeypatch.setattr(
        RunPodPDFParserClient,
        "parse_pdf_from_storage",
        _fake_parse_from_storage,
    )

    db_url = f"sqlite+aiosqlite:///{tmp_path / 'test.db'}"
    engine = create_db_engine(db_url)
    settings = Settings(
        app_env="test",
        storage_mode="local",
        llm_mode="mock",
        tts_provider="mock",
        pdf_parser_mode="runpod",
        runpod_api_key="rp_test",
        runpod_pdf_parser_endpoint_id="ep_pdf",
    )

    async def _run() -> Book:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with AsyncSession(engine, expire_on_commit=False) as session:
            await seed_starter_voices(session)
            book_id = uuid.uuid4()
            user_id = uuid.uuid4()
            book = Book(
                id=book_id,
                user_id=user_id,
                title="Pending Title",
                source_r2_key=source_key,
                source_format="pdf",
                mode="nonfiction",
                primary_lang="en",
                status="uploaded",
                progress_json={"stage": "uploaded"},
            )
            job = Job(user_id=user_id, job_type="book_direct", target_id=book_id, status="queued")
            session.add_all([book, job])
            await session.commit()
            session_holder["session"] = session

            updated = await run_book_direct_job(
                session,
                book_id=book_id,
                storage=storage,
                qwen_client=None,
                settings=settings,
                job_id=job.id,
            )
            await session.commit()
            return updated

    try:
        updated_book = asyncio.run(_run())
        assert updated_book.status == "awaiting_cast_review"
        assert seen_progress == [(10, 20)]
        assert seen_progress_json, "Remote parse never published stage-1 progress."
        remote_progress = seen_progress_json[0]
        assert remote_progress.get("phase") == "reading_source"
        assert remote_progress.get("pages_done") == 10
        assert remote_progress.get("pages_total") == 20
        assert remote_progress.get("stage") == "parsing"
    finally:
        asyncio.run(engine.dispose())


def test_client_cancels_job_and_deletes_result_when_stop_requested(tmp_path: Path) -> None:
    storage = LocalDiskStorageBackend(tmp_path / "store")
    book_id = uuid.uuid4()
    result_key = parsed_pdf_result_key(book_id)
    cancel_calls: list[str] = []
    stop_requested = False
    cancelled = False

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal cancelled
        if request.method == "POST" and request.url.path.endswith("/run"):
            return httpx.Response(200, json={"id": "job-cancel", "status": "IN_QUEUE"})
        if request.method == "POST" and "/cancel/" in request.url.path:
            cancel_calls.append(str(request.url))
            cancelled = True
            storage.put_bytes(
                result_key,
                serialize_parsed_book_gz(_sample_parsed_book()),
                content_type="application/gzip",
            )
            return httpx.Response(200, json={"id": "job-cancel", "status": "CANCELLED"})
        if request.method == "GET" and request.url.path.endswith("/status/job-cancel"):
            if cancelled:
                return httpx.Response(200, json={"id": "job-cancel", "status": "CANCELLED"})
            return httpx.Response(
                200,
                json={
                    "id": "job-cancel",
                    "status": "IN_PROGRESS",
                    "output": {
                        "stage": "parsing",
                        "phase": "reading_source",
                        "pages_done": 4,
                        "pages_total": 12,
                    },
                },
            )
        return httpx.Response(404)

    async def _on_progress(done: int, total: int) -> None:
        nonlocal stop_requested
        del done, total
        stop_requested = True

    async def _should_stop() -> bool:
        return stop_requested

    async def _run() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
            client = RunPodPDFParserClient(
                api_key="rp_test",
                endpoint_id="ep_pdf",
                storage=storage,
                poll_interval_seconds=0.0,
                http_client=http,
            )
            await client.parse_pdf_from_storage(
                book_id=book_id,
                source_r2_key="uploads/u1/b1/source.pdf",
                on_progress=_on_progress,
                should_stop=_should_stop,
            )

    with pytest.raises(ParseCancelled):
        asyncio.run(_run())
    assert cancel_calls, "Remote parse stop did not call Runpod /cancel."
    assert storage.object_exists(result_key) is False
