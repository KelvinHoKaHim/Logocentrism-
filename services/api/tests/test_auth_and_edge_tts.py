"""Unit tests for ES256/HS256 Supabase JWT auth, guest catalog access, and EdgeTTSProvider."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.auth import get_current_user_id, get_optional_user_id, verify_bearer_token
from app.config import Settings, get_settings
from app.db import Base, create_db_engine
from app.db.demo_seed import DEMO_BOOK_ID, DEMO_CHAPTER_ID, DEMO_OWNER_USER_ID
from app.db.models import Book, Chapter, Voice
from app.db.seed import seed_starter_voices
from app.db.session import get_db_session
from app.main import create_app
from app.services.storage import LocalDiskStorageBackend
from app.services.tts import EdgeTTSProvider, EmotionClipConfig, VoiceConfig
from app.services.tts.edge_provider import compute_prosody, select_edge_voice
from app.tasks.pipeline import get_storage_dep, get_tts_provider_dep
from tests.test_api_e2e import _build_wav_bytes


def test_verify_bearer_token_hs256_and_es256(monkeypatch: pytest.MonkeyPatch) -> None:
    user_id = uuid.uuid4()
    secret = "unit-test-hs256-secret-32-bytes-long!"
    settings = Settings(
        app_env="production",
        supabase_jwt_secret=secret,
        supabase_url="https://example.supabase.co",
    )

    hs_token = jwt.encode({"sub": str(user_id)}, secret, algorithm="HS256")
    assert verify_bearer_token(hs_token, settings) == user_id

    # Generate EC P-256 key pair to verify ES256 JWKS verification path
    priv_key = ec.generate_private_key(ec.SECP256R1())
    pub_key = priv_key.public_key()
    es_token = jwt.encode(
        {"sub": str(user_id)},
        priv_key,
        algorithm="ES256",
        headers={"kid": "test-kid"},
    )
    fake_client = MagicMock()
    fake_client.get_signing_key_from_jwt.return_value = SimpleNamespace(key=pub_key)
    monkeypatch.setattr("app.auth._get_jwks_client", lambda _url: fake_client)

    assert verify_bearer_token(es_token, settings) == user_id

    # Bad token returns 401 on strict auth and None on optional auth
    with pytest.raises(HTTPException) as exc:
        asyncio.run(get_current_user_id(authorization="Bearer invalid.token", settings=settings))
    assert exc.value.status_code == 401

    assert (
        asyncio.run(get_optional_user_id(authorization="Bearer invalid.token", settings=settings))
        is None
    )
    assert asyncio.run(get_optional_user_id(authorization=None, settings=settings)) is None


def test_production_guest_catalog_and_private_isolation(tmp_path: Path) -> None:
    db_path = tmp_path / "prod_guest.db"
    storage_dir = tmp_path / "storage"
    storage = LocalDiskStorageBackend(storage_dir, public_base_url="http://testserver")
    prod_settings = Settings(
        app_env="production",
        storage_mode="local",
        local_storage_path=str(storage_dir),
        llm_mode="mock",
        tts_provider="mock",
        auto_seed_demo=True,
        supabase_jwt_secret="prod-test-secret-must-be-32-bytes!",
        supabase_url="https://example.supabase.co",
    )
    engine = create_db_engine(f"sqlite+aiosqlite:///{db_path}")
    factory = async_sessionmaker(engine, expire_on_commit=False)

    private_book_id = uuid.uuid4()
    private_ch_id = uuid.uuid4()
    private_voice_id = uuid.uuid4()
    other_user_id = uuid.uuid4()

    async def _init() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with factory() as session:
            async with session.begin():
                await seed_starter_voices(session)
                session.add(
                    Voice(
                        id=private_voice_id,
                        user_id=other_user_id,
                        name="Private Voice",
                        is_starter=False,
                        model_type="zero_shot",
                        training_status="ready",
                        profile_json={"gender": "female", "languages_detected": ["en"]},
                    )
                )
                session.add(
                    Book(
                        id=private_book_id,
                        user_id=other_user_id,
                        title="Secret Book",
                        source_r2_key="uploads/x/source.epub",
                        source_format="epub",
                        mode="fiction",
                        primary_lang="en",
                        settings_json={},
                        status="ready",
                    )
                )
                await session.flush()
                session.add(
                    Chapter(
                        id=private_ch_id,
                        book_id=private_book_id,
                        chapter_index=0,
                        title="Secret Ch 1",
                        status="ready",
                    )
                )

    asyncio.run(_init())

    app = create_app()

    async def _override_db() -> AsyncIterator[AsyncSession]:
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_storage_dep] = lambda: storage
    app.dependency_overrides[get_settings] = lambda: prod_settings

    try:
        with TestClient(app) as client:
            # Anonymous visitor gets 6 starter voices, no private voice
            voices_resp = client.get("/v1/voices")
            assert voices_resp.status_code == 200
            voices = voices_resp.json()
            assert len(voices) == 6
            assert all(v["is_starter"] for v in voices)
            assert client.get("/v1/voices?mine_only=true").json() == []

            # Anonymous can preview starter voice, cannot preview private voice
            starter_id = voices[0]["id"]
            ok_prev = client.post(
                f"/v1/voices/{starter_id}/preview",
                json={"text": "Hello", "lang": "en", "emotion_slot": "neutral"},
            )
            assert ok_prev.status_code == 200
            priv_prev = client.post(
                f"/v1/voices/{private_voice_id}/preview",
                json={"text": "Hello", "lang": "en", "emotion_slot": "neutral"},
            )
            assert priv_prev.status_code == 401

            # Anonymous visitor sees seeded demo book only, cannot read private book
            books_resp = client.get("/v1/books")
            assert books_resp.status_code == 200
            books = books_resp.json()
            assert [b["id"] for b in books] == [str(DEMO_BOOK_ID)]
            assert books[0]["user_id"] == str(DEMO_OWNER_USER_ID)
            assert (
                client.get(
                    f"/v1/books/{DEMO_BOOK_ID}/chapters/{DEMO_CHAPTER_ID}/playback"
                ).status_code
                == 200
            )
            assert client.get(f"/v1/books/{private_book_id}").status_code == 401
            assert client.get(f"/v1/books/{private_book_id}/cast").status_code == 401
            assert (
                client.get(
                    f"/v1/books/{private_book_id}/chapters/{private_ch_id}/script"
                ).status_code
                == 401
            )
            assert (
                client.get(
                    f"/v1/books/{private_book_id}/chapters/{private_ch_id}/playback"
                ).status_code
                == 401
            )

            # Mutating endpoint still strictly requires authentication
            assert (
                client.post(
                    "/v1/books/presign-upload",
                    json={"source_format": "epub"},
                ).status_code
                == 401
            )
    finally:
        asyncio.run(engine.dispose())


def test_edge_tts_provider_voice_selection_prosody_and_factory() -> None:
    assert isinstance(get_tts_provider_dep(Settings(tts_provider="edge")), EdgeTTSProvider)

    arthur = VoiceConfig(
        voice_id=uuid.UUID("00000000-0000-4000-8000-000000000101"),
        name="Arthur Pendelton",
        gender="male",
        primary_lang="en",
    )
    chi_yuen = VoiceConfig(
        voice_id=uuid.UUID("00000000-0000-4000-8000-000000000103"),
        name="Chi-Yuen Chan",
        gender="male",
        primary_lang="yue",
    )
    custom_female = VoiceConfig(
        voice_id=uuid.uuid4(),
        name="Custom Female",
        gender="female",
        primary_lang="zh",
    )

    assert select_edge_voice("Good evening.", "en", arthur) == "en-GB-RyanNeural"
    assert select_edge_voice("你好喺度", "yue", arthur) == "zh-HK-WanLungNeural"
    assert select_edge_voice("你好世界", "zh", arthur) == "zh-CN-YunjianNeural"
    assert select_edge_voice("Hold on, check the draft.", "en", chi_yuen) == "zh-HK-WanLungNeural"
    assert select_edge_voice("你好世界", "zh", custom_female) == "zh-CN-XiaoxiaoNeural"
    assert select_edge_voice("你好喺度", "yue", custom_female) == "zh-HK-HiuGaaiNeural"

    pitch_sad, rate_sad = compute_prosody("sad", 1.0)
    assert pitch_sad == "-10Hz"
    assert rate_sad == "-8%"

    pitch_exc, rate_exc = compute_prosody("excited", 1.0)
    assert pitch_exc == "+10Hz"
    assert rate_exc == "+6%"

    calls: list[tuple[str, str, str, str]] = []
    fake_wav = _build_wav_bytes(duration_s=0.4)

    async def _fake_synth(text: str, voice_name: str, rate: str, pitch: str) -> bytes:
        calls.append((text, voice_name, rate, pitch))
        return fake_wav

    provider = EdgeTTSProvider(synth_fn=_fake_synth)
    out = asyncio.run(
        provider.synthesize_line(
            "Evening fog drifted across the pier.",
            "en",
            arthur,
            EmotionClipConfig(
                slot="warm",
                r2_wav_key="voices/x/warm.wav",
                ref_text="ref",
                ref_lang="en",
            ),
            1.0,
        )
    )
    assert out[:4] == b"RIFF"
    assert calls == [
        ("Evening fog drifted across the pier.", "en-GB-RyanNeural", "-3%", "+4Hz")
    ]
