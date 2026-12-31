"""End-to-end production & local smoke verifier (T7.3)."""

from __future__ import annotations

import asyncio
import os
import tempfile
import uuid
from typing import Any

import httpx
from ebooklib import epub
from pydantic import BaseModel


class E2EVerificationReport(BaseModel):
    """Structured summary of the live end-to-end Audiobook Studio smoke run."""

    api_base_url: str
    health_ok: bool
    voice_count: int
    estimate_cost_usd: float
    book_id: str
    chapter_id: str
    line_count: int
    duration_ms: int
    audio_bytes_len: int
    regenerated_line_id: str
    updated_duration_ms: int
    passed: bool


def _build_smoke_epub() -> bytes:
    book = epub.EpubBook()
    book.set_identifier(f"urn:uuid:{uuid.uuid4()}")
    book.set_title("Harbor Smoke Test / 煙測")
    book.set_language("yue")
    book.add_author("QA Runner")

    ch0 = epub.EpubHtml(title="Chapter 1: Pier Check", file_name="ch0.xhtml", lang="en")
    ch0.content = (
        "<html><body><h1>Chapter 1: Pier Check</h1>"
        "<p>Morning fog drifted across Victoria Harbour as the first ferry departed.</p>"
        "<p>「唔緊要呀，我哋一齊 check 一次個 sync manifest。」</p>"
        "<p>Julian checked the brass ledger beside the waiting bench.</p>"
        "</body></html>"
    )
    book.add_item(ch0)
    book.toc = (ch0,)
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = ["nav", ch0]

    fd, path = tempfile.mkstemp(suffix=".epub")
    os.close(fd)
    try:
        epub.write_epub(path, book)
        with open(path, "rb") as f:
            return f.read()
    finally:
        if os.path.exists(path):
            os.unlink(path)


def _assert_monotonic_sync(lines: list[dict[str, Any]]) -> None:
    if len(lines) < 2:
        raise AssertionError(f"Expected >=2 sync lines, got {len(lines)}.")
    if int(lines[0]["start_ms"]) != 0:
        raise AssertionError(f"First sync line start_ms must be 0, got {lines[0]['start_ms']}.")
    for idx in range(1, len(lines)):
        prev_end = int(lines[idx - 1]["end_ms"])
        cur_start = int(lines[idx]["start_ms"])
        cur_end = int(lines[idx]["end_ms"])
        if cur_start < prev_end or cur_end <= cur_start:
            raise AssertionError(
                f"Non-monotonic sync line {idx}: prev_end={prev_end}, "
                f"start={cur_start}, end={cur_end}."
            )


def _is_valid_mp4_m4a(data: bytes) -> bool:
    return len(data) > 64 and b"ftyp" in data[:32]


async def _poll_book_status(
    client: httpx.AsyncClient,
    book_id: str,
    target_statuses: set[str],
    *,
    headers: dict[str, str],
    timeout_s: float = 90.0,
) -> dict[str, Any]:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_s
    last_payload: dict[str, Any] = {}
    while loop.time() < deadline:
        resp = await client.get(f"/v1/books/{book_id}", headers=headers)
        resp.raise_for_status()
        last_payload = dict(resp.json())
        status = str(last_payload.get("status", ""))
        if status in target_statuses:
            return last_payload
        if status == "failed":
            raise RuntimeError(f"Book {book_id} entered failed state: {last_payload}")
        await asyncio.sleep(1.0)
    raise TimeoutError(
        f"Book {book_id} did not reach {sorted(target_statuses)} within {timeout_s}s "
        f"(last status={last_payload.get('status')!r})."
    )


def _resolve_asset_url(api_base_url: str, url: str) -> str:
    if url.startswith("http://") or url.startswith("https://"):
        return url
    return f"{api_base_url.rstrip('/')}/{url.lstrip('/')}"


async def run_e2e_smoke_verification(
    api_base_url: str,
    *,
    bearer_token: str = "",
    user_id: str | None = None,
    http_client: httpx.AsyncClient | None = None,
    poll_timeout_s: float = 90.0,
) -> E2EVerificationReport:
    """Verify health, voices, cost estimate, EPUB upload->direct->render->playback->regen."""
    base = api_base_url.rstrip("/")
    headers: dict[str, str] = {}
    if bearer_token:
        headers["Authorization"] = f"Bearer {bearer_token}"
    else:
        headers["X-User-Id"] = user_id or str(uuid.uuid4())

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(base_url=base, timeout=60.0)
    try:
        health_resp = await client.get("/health")
        health_resp.raise_for_status()

        voices_resp = await client.get("/v1/voices", headers=headers)
        voices_resp.raise_for_status()
        voices = list(voices_resp.json())
        ready_voices = [v for v in voices if v.get("training_status") == "ready"]
        if len(ready_voices) < 6:
            raise AssertionError(f"Expected >=6 ready starter voices, got {len(ready_voices)}.")

        est_resp = await client.post(
            "/v1/books/estimate",
            json={"char_count": 2500, "chapter_count": 1, "mode": "fiction"},
            headers=headers,
        )
        est_resp.raise_for_status()
        est_cost = float(est_resp.json()["estimated_total_cost_usd"])

        presign_resp = await client.post(
            "/v1/books/presign-upload",
            json={"source_format": "epub"},
            headers=headers,
        )
        presign_resp.raise_for_status()
        presign = presign_resp.json()
        upload_url = _resolve_asset_url(base, str(presign["upload_url"]))
        epub_bytes = _build_smoke_epub()
        # Use same client when relative/local (including ASGITransport); direct client for R2 URLs.
        if upload_url.startswith(base):
            put_target = upload_url[len(base) :] or "/"
            put_resp = await client.put(
                put_target,
                content=epub_bytes,
                headers={"Content-Type": "application/epub+zip"},
            )
            put_resp.raise_for_status()
        else:
            async with httpx.AsyncClient(timeout=60.0) as ext_client:
                put_resp = await ext_client.put(
                    upload_url,
                    content=epub_bytes,
                    headers={"Content-Type": "application/epub+zip"},
                )
                put_resp.raise_for_status()

        create_resp = await client.post(
            "/v1/books",
            json={
                "id": presign["resource_id"],
                "title": "Smoke Verification Book",
                "source_r2_key": presign["r2_key"],
                "source_format": "epub",
                "mode": "fiction",
                "primary_lang": "yue",
                "cantonese_register": "adapted_yue",
                "soundscape_mode": "audio_drama",
            },
            headers=headers,
        )
        create_resp.raise_for_status()
        book_payload = create_resp.json()
        book_id = str(book_payload["id"])
        if book_payload.get("status") != "awaiting_cast_review":
            book_payload = await _poll_book_status(
                client,
                book_id,
                {"awaiting_cast_review", "ready"},
                headers=headers,
                timeout_s=poll_timeout_s,
            )
        chapters = list(book_payload.get("chapters") or [])
        if not chapters:
            raise AssertionError(f"Book {book_id} directed with 0 chapters.")
        chapter_id = str(chapters[0]["id"])

        render_resp = await client.post(f"/v1/books/{book_id}/render", headers=headers)
        render_resp.raise_for_status()
        render_payload = render_resp.json()
        if render_payload.get("status") != "ready":
            await _poll_book_status(
                client,
                book_id,
                {"ready"},
                headers=headers,
                timeout_s=poll_timeout_s,
            )

        pb_resp = await client.get(
            f"/v1/books/{book_id}/chapters/{chapter_id}/playback",
            headers=headers,
        )
        pb_resp.raise_for_status()
        pb = pb_resp.json()
        manifest = pb["sync_manifest"]
        lines = list(manifest["lines"])
        _assert_monotonic_sync(lines)

        audio_url = _resolve_asset_url(base, str(pb["audio_url"]))
        if audio_url.startswith(base):
            audio_resp = await client.get(audio_url[len(base) :] or "/")
            audio_resp.raise_for_status()
            audio_bytes = audio_resp.content
        else:
            async with httpx.AsyncClient(timeout=60.0) as ext_client:
                audio_resp = await ext_client.get(audio_url)
                audio_resp.raise_for_status()
                audio_bytes = audio_resp.content
        if not _is_valid_mp4_m4a(audio_bytes):
            raise AssertionError("Downloaded chapter audio is not a valid MP4/M4A container.")

        sync_url = _resolve_asset_url(base, str(pb["sync_json_url"]))
        if sync_url.startswith(base):
            sync_resp = await client.get(sync_url[len(base) :] or "/")
            sync_resp.raise_for_status()
        else:
            async with httpx.AsyncClient(timeout=60.0) as ext_client:
                sync_resp = await ext_client.get(sync_url)
                sync_resp.raise_for_status()

        # Verify single-line regeneration shifts/rebuilds sync manifest cleanly.
        target_line_id = str(lines[0]["line_id"])
        regen_resp = await client.patch(
            f"/v1/lines/{target_line_id}/regenerate",
            json={"style_prompt": "(calm, measured, slightly slower)"},
            headers=headers,
        )
        regen_resp.raise_for_status()
        regen_payload = regen_resp.json()
        updated_lines = list(regen_payload["sync_manifest"]["lines"])
        _assert_monotonic_sync(updated_lines)

        return E2EVerificationReport(
            api_base_url=base,
            health_ok=True,
            voice_count=len(ready_voices),
            estimate_cost_usd=est_cost,
            book_id=book_id,
            chapter_id=chapter_id,
            line_count=len(lines),
            duration_ms=int(pb["duration_ms"]),
            audio_bytes_len=len(audio_bytes),
            regenerated_line_id=target_line_id,
            updated_duration_ms=int(regen_payload["duration_ms"]),
            passed=True,
        )
    finally:
        if owns_client:
            await client.aclose()
