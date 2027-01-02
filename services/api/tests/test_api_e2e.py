"""End-to-end FastAPI TestClient integration test covering Section 8 API flows (T3.3)."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import io
import json
import os
import tempfile
from collections.abc import AsyncIterator
from pathlib import Path
from urllib.parse import urlparse

import numpy as np
import soundfile as sf
from ebooklib import epub
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings, get_settings
from app.db import Base, create_db_engine, seed_starter_voices
from app.db.session import get_db_session
from app.main import create_app
from app.services.storage import LocalDiskStorageBackend
from app.tasks.pipeline import get_storage_dep
from tests.book_wait import wait_for_book_status


def _build_wav_bytes(duration_s: float = 3.0) -> bytes:
    sr = 24_000
    t = np.linspace(0.0, duration_s, int(sr * duration_s), endpoint=False)
    wave = (0.25 * np.sin(2.0 * np.pi * 165.0 * t)).astype(np.float32)
    buf = io.BytesIO()
    sf.write(buf, wave, sr, format="WAV", subtype="PCM_16")
    return buf.getvalue()


def _build_fiction_epub() -> bytes:
    book = epub.EpubBook()
    book.set_identifier("urn:uuid:e2e-audiobook-test")
    book.set_title("Night Ferry / 夜航渡輪")
    book.set_language("yue")
    book.add_author("E2E Tester")
    ch1 = epub.EpubHtml(title="Chapter 1: Kowloon Pier", file_name="ch1.xhtml", lang="en")
    ch1.content = (
        "<html><body>"
        "<h1>Chapter 1: Kowloon Pier</h1>"
        "<p>Rain drummed against the ferry terminal glass.</p>"
        "<p>Julian Vance checked the harbor clock quietly.</p>"
        '<p>"Stay near the gate," Julian Vance whispered.</p>'
        "<p>「你唔使再講，我自己處理。」</p>"
        "<p>The lantern swung once in the warm wind.</p>"
        "</body></html>"
    )
    book.add_item(ch1)
    book.toc = (ch1,)
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = ["nav", ch1]

    fd, path = tempfile.mkstemp(suffix=".epub")
    os.close(fd)
    try:
        epub.write_epub(path, book)
        return Path(path).read_bytes()
    finally:
        if os.path.exists(path):
            os.unlink(path)


def test_full_end_to_end_api_flow(tmp_path: Path) -> None:
    db_path = tmp_path / "e2e.db"
    db_url = f"sqlite+aiosqlite:///{db_path}"
    storage_dir = tmp_path / "storage"
    storage = LocalDiskStorageBackend(storage_dir, public_base_url="http://testserver")
    webhook_secret = "super-secret-runpod-hmac"
    test_settings = Settings(
        app_env="test",
        storage_mode="local",
        local_storage_path=str(storage_dir),
        llm_mode="mock",
        tts_provider="mock",
        runpod_webhook_secret=webhook_secret,
    )

    engine = create_db_engine(db_url)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    async def _init_db() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with session_factory() as session:
            async with session.begin():
                await seed_starter_voices(session)

    asyncio.run(_init_db())

    app = create_app()

    async def _override_db() -> AsyncIterator[AsyncSession]:
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_storage_dep] = lambda: storage
    app.dependency_overrides[get_settings] = lambda: test_settings

    try:
        with TestClient(app) as client:
            # 1. Voices: list starter voices, presign + upload + create custom voice, preview
            yue_resp = client.get("/v1/voices", params={"lang": "yue"})
            assert yue_resp.status_code == 200
            yue_voices = yue_resp.json()
            assert len(yue_voices) == 2

            presign_v = client.post(
                "/v1/voices/presign-upload",
                json={"filename": "my_voice.wav", "content_type": "audio/wav"},
            )
            assert presign_v.status_code == 200
            v_upload_path = urlparse(presign_v.json()["upload_url"]).path
            put_v = client.put(
                v_upload_path,
                content=_build_wav_bytes(),
                headers={"Content-Type": "audio/wav"},
            )
            assert put_v.status_code == 200

            create_v = client.post(
                "/v1/voices",
                json={
                    "id": presign_v.json()["resource_id"],
                    "name": "My HK Voice",
                    "raw_r2_key": presign_v.json()["r2_key"],
                    "lang_hint": "yue",
                },
            )
            assert create_v.status_code == 201
            my_voice_id = create_v.json()["id"]

            preview_v = client.post(
                f"/v1/voices/{my_voice_id}/preview",
                json={
                    "text": "Testing my new voice.",
                    "lang": "en",
                    "style_prompt": "(calm, measured, natural)",
                },
            )
            assert preview_v.status_code == 200
            assert preview_v.json()["audio_url"].startswith("http://testserver/v1/local-storage/")

            # 2. Upload EPUB -> create book -> directs + auto-casts -> awaiting_cast_review
            presign_b = client.post(
                "/v1/books/presign-upload",
                json={"source_format": "epub"},
            )
            assert presign_b.status_code == 200
            b_upload_path = urlparse(presign_b.json()["upload_url"]).path
            put_b = client.put(
                b_upload_path,
                content=_build_fiction_epub(),
                headers={"Content-Type": "application/epub+zip"},
            )
            assert put_b.status_code == 200

            create_b = client.post(
                "/v1/books",
                json={
                    "id": presign_b.json()["resource_id"],
                    "title": "Night Ferry",
                    "source_r2_key": presign_b.json()["r2_key"],
                    "source_format": "epub",
                    "mode": "fiction",
                    "primary_lang": "yue",
                    "cantonese_register": "adapted_yue",
                    "soundscape_mode": "audio_drama",
                },
            )
            assert create_b.status_code == 201
            book_id = create_b.json()["id"]
            book = wait_for_book_status(client, book_id)
            assert book["status"] == "awaiting_cast_review"
            assert len(book["chapters"]) == 1
            chapter_id = book["chapters"][0]["id"]

            # 3. Cast review -> swap character voice -> script preview
            cast_resp = client.get(f"/v1/books/{book_id}/cast")
            assert cast_resp.status_code == 200
            cast_data = cast_resp.json()
            assert cast_data["narrator"] is not None
            target_char = (
                cast_data["characters"][0] if cast_data["characters"] else cast_data["narrator"]
            )
            swap_resp = client.patch(
                f"/v1/books/{book_id}/characters/{target_char['id']}",
                json={"assigned_voice_id": my_voice_id},
            )
            assert swap_resp.status_code == 200
            assert swap_resp.json()["assigned_voice_id"] == my_voice_id

            script_resp = client.get(f"/v1/books/{book_id}/chapters/{chapter_id}/script")
            assert script_resp.status_code == 200
            lines = script_resp.json()["lines"]
            assert len(lines) >= 4

            # 4. Render book (Chapter 1 priority) -> playback + sync manifest
            render_resp = client.post(f"/v1/books/{book_id}/render")
            assert render_resp.status_code == 200
            ready = wait_for_book_status(client, book_id, wanted={"ready", "failed"})
            assert ready["status"] == "ready"

            pb_resp = client.get(f"/v1/books/{book_id}/chapters/{chapter_id}/playback")
            assert pb_resp.status_code == 200
            pb = pb_resp.json()
            before_lines = pb["sync_manifest"]["lines"]
            assert len(before_lines) == len(lines)

            m4a_path = urlparse(pb["audio_url"]).path
            audio_dl = client.get(m4a_path)
            assert audio_dl.status_code == 200
            assert len(audio_dl.content) > 500

            # 5. Regenerate line #3 (index 2) with longer override & verify timestamp shift
            line_3 = before_lines[2]
            old_duration = line_3["end_ms"] - line_3["start_ms"]
            regen_resp = client.patch(
                f"/v1/lines/{line_3['line_id']}/regenerate",
                json={
                    "style_prompt": "(tense, restrained, slightly faster)",
                    "pronunciation_override": (
                        "Stay very close to the harbor gate until the entire night ferry "
                        "has safely cleared the outer Kowloon breakwater."
                    ),
                },
            )
            assert regen_resp.status_code == 200
            after_lines = regen_resp.json()["sync_manifest"]["lines"]
            new_duration = after_lines[2]["end_ms"] - after_lines[2]["start_ms"]
            delta_ms = new_duration - old_duration
            assert delta_ms > 500
            assert after_lines[3]["start_ms"] - before_lines[3]["start_ms"] == delta_ms
            assert after_lines[3]["end_ms"] - before_lines[3]["end_ms"] == delta_ms

            # 6. Export M4B
            m4b_resp = client.post(f"/v1/books/{book_id}/export-m4b")
            assert m4b_resp.status_code == 200
            assert m4b_resp.json()["m4b_r2_key"] == f"books/{book_id}/export/book.m4b"

            # 7. RunPod webhook HMAC verification (401 invalid, 200 valid)
            wh_body = json.dumps({"status": "completed"}).encode("utf-8")
            bad_wh = client.post(
                "/v1/webhooks/runpod",
                content=wh_body,
                headers={"X-RunPod-Signature": "bad-sig"},
            )
            assert bad_wh.status_code == 401

            valid_sig = hmac.new(
                webhook_secret.encode("utf-8"),
                wh_body,
                hashlib.sha256,
            ).hexdigest()
            good_wh = client.post(
                "/v1/webhooks/runpod",
                content=wh_body,
                headers={"X-RunPod-Signature": valid_sig},
            )
            assert good_wh.status_code == 200
            assert good_wh.json()["accepted"] is True
    finally:
        asyncio.run(engine.dispose())
