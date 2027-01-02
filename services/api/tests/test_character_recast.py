"""Recasting one character regenerates only that character's rendered lines."""

from __future__ import annotations

import asyncio
import os
import tempfile
from collections.abc import AsyncIterator
from pathlib import Path
from urllib.parse import urlparse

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


def _build_fiction_epub() -> bytes:
    book = epub.EpubBook()
    book.set_identifier("urn:uuid:character-recast-test")
    book.set_title("Night Ferry Recast")
    book.set_language("yue")
    book.add_author("Recast Tester")
    ch1 = epub.EpubHtml(title="Chapter 1: Kowloon Pier", file_name="ch1.xhtml", lang="en")
    ch1.content = (
        "<html><body>"
        "<h1>Chapter 1: Kowloon Pier</h1>"
        "<p>Rain drummed against the ferry terminal glass.</p>"
        "<p>Julian Vance checked the harbor clock quietly.</p>"
        '<p>"Stay near the gate," Julian Vance whispered.</p>'
        "<p>「你唔使再講，我自己處理。」</p>"
        "<p>The lantern swung once in the warm wind.</p>"
        "<p>Mei watched the last tram leave the pier.</p>"
        "<p>Julian Vance turned back toward the water.</p>"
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


def _line_clips(lines: list[dict[str, object]]) -> dict[str, tuple[object, object]]:
    return {
        str(line["id"]): (line.get("character_id"), line.get("clip_hash"))
        for line in lines
    }


def test_recast_regenerates_only_the_changed_character(tmp_path: Path) -> None:
    db_path = tmp_path / "recast.db"
    db_url = f"sqlite+aiosqlite:///{db_path}"
    storage_dir = tmp_path / "storage"
    storage = LocalDiskStorageBackend(storage_dir, public_base_url="http://testserver")
    test_settings = Settings(
        app_env="test",
        storage_mode="local",
        local_storage_path=str(storage_dir),
        llm_mode="mock",
        tts_provider="mock",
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
            voices = client.get("/v1/voices").json()
            starter = voices[0]
            starter_sample = client.get(urlparse(starter["sample_url"]).path).content
            replacement = next(voice for voice in voices if voice["id"] != starter["id"])

            presign = client.post("/v1/books/presign-upload", json={"source_format": "epub"})
            assert presign.status_code == 200
            upload = presign.json()
            put = client.put(
                urlparse(upload["upload_url"]).path,
                content=_build_fiction_epub(),
                headers={"Content-Type": "application/epub+zip"},
            )
            assert put.status_code == 200
            created = client.post(
                "/v1/books",
                json={
                    "id": upload["resource_id"],
                    "title": "Night Ferry Recast",
                    "source_r2_key": upload["r2_key"],
                    "source_format": "epub",
                    "mode": "fiction",
                    "primary_lang": "yue",
                    "cantonese_register": "adapted_yue",
                    "soundscape_mode": "audio_drama",
                },
            )
            assert created.status_code == 201
            book_id = created.json()["id"]
            book = wait_for_book_status(client, book_id)
            assert book["status"] == "awaiting_cast_review"
            chapter_id = book["chapters"][0]["id"]

            cast = client.get(f"/v1/books/{book_id}/cast").json()
            narrator = cast["narrator"]
            other = (cast.get("characters") or [narrator])[0]
            target = narrator
            unchanged = other if other["id"] != target["id"] else narrator

            render = client.post(f"/v1/books/{book_id}/render")
            assert render.status_code == 200
            ready = wait_for_book_status(client, book_id, wanted={"ready", "failed"})
            assert ready["status"] == "ready"

            before = client.get(f"/v1/books/{book_id}/chapters/{chapter_id}/script").json()["lines"]
            before_clips = _line_clips(before)
            target_line_ids = [
                line_id
                for line_id, (character_id, _clip) in before_clips.items()
                if character_id == target["id"]
            ]
            other_line_ids = [
                line_id
                for line_id, (character_id, _clip) in before_clips.items()
                if character_id == unchanged["id"] and character_id != target["id"]
            ]
            assert target_line_ids
            assert other_line_ids

            recast = client.patch(
                f"/v1/books/{book_id}/characters/{target['id']}",
                json={"assigned_voice_id": replacement["id"]},
            )
            assert recast.status_code == 200
            assert recast.json()["assigned_voice_id"] == replacement["id"]

            after = client.get(f"/v1/books/{book_id}/chapters/{chapter_id}/script").json()["lines"]
            after_clips = _line_clips(after)
            for line_id in target_line_ids:
                assert after_clips[line_id][1] != before_clips[line_id][1]
            for line_id in other_line_ids:
                assert after_clips[line_id][1] == before_clips[line_id][1]

            playback = client.get(f"/v1/books/{book_id}/chapters/{chapter_id}/playback")
            assert playback.status_code == 200
            sync_lines = playback.json()["sync_manifest"]["lines"]
            assert len(sync_lines) == len(after)
            for index, line in enumerate(sync_lines):
                if index:
                    assert line["start_ms"] >= sync_lines[index - 1]["end_ms"]

            same_voice = client.patch(
                f"/v1/books/{book_id}/characters/{target['id']}",
                json={"assigned_voice_id": replacement["id"]},
            )
            assert same_voice.status_code == 200
            unchanged_after = client.get(
                f"/v1/books/{book_id}/chapters/{chapter_id}/script"
            ).json()["lines"]
            assert _line_clips(unchanged_after) == after_clips

            starter_after = client.get("/v1/voices").json()
            starter_row = next(voice for voice in starter_after if voice["id"] == starter["id"])
            assert starter_row["ref_wav_r2_key"] == starter["ref_wav_r2_key"]
            assert client.get(urlparse(starter_row["sample_url"]).path).content == starter_sample
    finally:
        app.dependency_overrides.clear()
        asyncio.run(engine.dispose())
