"""Playback must read legacy chapter sync manifests without regenerating audio."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.db import Base, create_db_engine
from app.db.demo_seed import DEMO_OWNER_USER_ID
from app.db.models import Book, Chapter
from app.db.seed import seed_starter_voices
from app.db.session import get_db_session
from app.main import create_app
from app.services.audio_master import (
    ChapterSyncManifest,
    StitchLineInput,
    master_chapter_audio,
    parse_chapter_sync_manifest,
)
from app.services.storage import LocalDiskStorageBackend
from app.tasks.pipeline import get_storage_dep
from tests.test_api_e2e import _build_wav_bytes


def _legacy_manifest_payload() -> dict[str, object]:
    line_id = uuid.UUID("00000000-0000-4000-8000-00000000e001")
    return {
        "chapter_id": "00000000-0000-4000-8000-00000000c001",
        "chapter_index": 0,
        "duration_ms": 4200,
        "lines": [
            {
                "line_id": str(line_id),
                "line_index": 0,
                "character_id": None,
                "speaker_name": "Narrator",
                "is_narrator": True,
                "accent_color_idx": 0,
                "emotion_slot": "neutral",
                "display_text": "Rain drummed against the ferry terminal glass.",
                "start_ms": 0,
                "end_ms": 4200,
            }
        ],
    }


def test_parse_legacy_manifest_defaults_missing_style_prompt() -> None:
    manifest = parse_chapter_sync_manifest(json.dumps(_legacy_manifest_payload()))
    assert len(manifest.lines) == 1
    assert manifest.lines[0].style_prompt == ""
    assert manifest.lines[0].display_text.startswith("Rain drummed")


def test_parse_legacy_manifest_treats_null_style_prompt_as_empty() -> None:
    payload = _legacy_manifest_payload()
    lines = payload["lines"]
    assert isinstance(lines, list)
    first = lines[0]
    assert isinstance(first, dict)
    first["style_prompt"] = None
    manifest = parse_chapter_sync_manifest(json.dumps(payload))
    assert manifest.lines[0].style_prompt == ""


def test_new_render_keeps_real_style_prompt() -> None:
    line_id = uuid.uuid4()
    style = "(tense, restrained, slightly faster)"
    _audio, manifest, _bgm = master_chapter_audio(
        chapter_id=uuid.uuid4(),
        chapter_index=0,
        lines=[
            StitchLineInput(
                line_id=line_id,
                line_index=0,
                style_prompt=style,
                display_text="Julian checked the harbor clock.",
                wav_bytes=_build_wav_bytes(0.4),
                pause_after_ms=200,
            )
        ],
    )
    assert isinstance(manifest, ChapterSyncManifest)
    assert manifest.lines[0].style_prompt == style


def test_playback_reads_legacy_demo_manifest_without_rewriting_storage(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy_playback.db"
    storage_dir = tmp_path / "storage"
    storage = LocalDiskStorageBackend(storage_dir, public_base_url="http://testserver")
    settings = Settings(
        app_env="test",
        storage_mode="local",
        local_storage_path=str(storage_dir),
        llm_mode="mock",
        tts_provider="mock",
        auto_seed_demo=False,
    )
    engine = create_db_engine(f"sqlite+aiosqlite:///{db_path}")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    sample_book_id = uuid.UUID("bcfb0864-f8c3-4c2c-a5fb-a349d8ee83c0")
    sample_chapter_id = uuid.UUID("8309fdd6-ec0b-4fea-aaa4-8e05b2e14f4d")
    audio_key = f"books/{sample_book_id}/chapters/ch_000.m4a"
    sync_key = f"books/{sample_book_id}/chapters/ch_000_sync.json"
    line_id = uuid.UUID("00000000-0000-4000-8000-00000000e001")
    manifest = {
        "chapter_id": str(sample_chapter_id),
        "chapter_index": 0,
        "duration_ms": 4200,
        "soundscape_mode": "clean",
        "lines": [
            {
                "line_id": str(line_id),
                "line_index": 0,
                "character_id": None,
                "speaker_name": "Narrator",
                "is_narrator": True,
                "accent_color_idx": 0,
                "style_prompt": "(calm, measured, natural)",
                "display_text": "The night tram waited at the empty stop.",
                "start_ms": 0,
                "end_ms": 4200,
            }
        ],
    }
    storage.put_bytes(audio_key, b"fake-m4a-bytes", content_type="audio/mp4")
    storage.put_bytes(
        sync_key,
        json.dumps(manifest, indent=2).encode("utf-8"),
        content_type="application/json",
    )

    async def _init() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with factory() as session:
            async with session.begin():
                await seed_starter_voices(session)
                session.add(
                    Book(
                        id=sample_book_id,
                        user_id=DEMO_OWNER_USER_ID,
                        title="夜班電車 · 廣東話",
                        author="原創",
                        source_r2_key=f"uploads/{DEMO_OWNER_USER_ID}/{sample_book_id}/source.epub",
                        source_format="epub",
                        mode="fiction",
                        primary_lang="yue",
                        settings_json={"test_note": "original short story cantonese sample"},
                        status="ready",
                    )
                )
                session.add(
                    Chapter(
                        id=sample_chapter_id,
                        book_id=sample_book_id,
                        chapter_index=0,
                        title="夜班電車 · 廣東話",
                        status="ready",
                        audio_r2_key=audio_key,
                        sync_json_r2_key=sync_key,
                        duration_ms=4200,
                    )
                )

    asyncio.run(_init())

    app = create_app()

    async def _override_db() -> AsyncIterator[AsyncSession]:
        async with factory() as session:
            yield session

    from app.config import get_settings

    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_storage_dep] = lambda: storage
    app.dependency_overrides[get_settings] = lambda: settings

    with TestClient(app) as client:
        books = client.get("/v1/books")
        assert books.status_code == 200
        chapter = client.get(f"/v1/books/{sample_book_id}").json()["chapters"][0]
        stored_sync_key = chapter["sync_json_r2_key"]
        assert stored_sync_key
        original = json.loads(storage.get_bytes(stored_sync_key).decode("utf-8"))
        assert original["lines"][0]["style_prompt"]

        legacy = json.loads(json.dumps(original))
        for line in legacy["lines"]:
            line.pop("style_prompt", None)
            line["emotion_slot"] = "neutral"
        storage.put_bytes(
            stored_sync_key,
            json.dumps(legacy, indent=2).encode("utf-8"),
            content_type="application/json",
        )

        playback = client.get(f"/v1/books/{sample_book_id}/chapters/{sample_chapter_id}/playback")
        assert playback.status_code == 200, playback.text
        body = playback.json()
        assert body["audio_url"]
        assert body["sync_manifest"]["lines"]
        assert all(line["style_prompt"] == "" for line in body["sync_manifest"]["lines"])

        stored_after = json.loads(storage.get_bytes(stored_sync_key).decode("utf-8"))
        assert "style_prompt" not in stored_after["lines"][0]
        assert stored_after["lines"][0]["emotion_slot"] == "neutral"
