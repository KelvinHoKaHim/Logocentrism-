"""Cantonese synthesis routes to GPT-SoVITS while English/Mandarin stay on VoxCPM."""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlalchemy.orm import selectinload

from app.config import Settings
from app.db import Base, Book, Chapter, Character, ScriptLine, Voice, create_db_engine
from app.db.seed import seed_starter_voices
from app.services.storage import LocalDiskStorageBackend
from app.services.tts import (
    LanguageRoutedTTSProvider,
    MockTTSProvider,
    RunPodGPTSoVITSProvider,
    RunPodVoxCPMProvider,
    VoiceConfig,
    compute_clip_hash,
)
from app.services.tts.speech_prep import prepare_line_for_tts
from app.tasks.pipeline import (
    build_voice_config,
    get_tts_provider_dep,
    resolve_tts_provider,
    run_chapter_render_job,
)


def _voxcpm_settings() -> Settings:
    return Settings(
        tts_provider="runpod_voxcpm",
        runpod_api_key="k",
        runpod_tts_endpoint_id="gptsovits-ep",
        runpod_voxcpm_endpoint_id="voxcpm-ep",
    )


class _RecordingTTS(MockTTSProvider):
    def __init__(self, name: str) -> None:
        super().__init__()
        self.name = name
        self.calls: list[tuple[str, str]] = []

    async def synthesize_line(
        self,
        text: str,
        lang: str,
        voice_config: VoiceConfig,
        style_prompt: str,
        emotion_slot: str | None = None,
        speed_factor: float = 1.0,
    ) -> bytes:
        self.calls.append((text, lang))
        return await super().synthesize_line(
            text,
            lang,
            voice_config,
            style_prompt,
            emotion_slot=emotion_slot,
            speed_factor=speed_factor,
        )


def test_runpod_voxcpm_routes_cantonese_to_gptsovits_and_others_to_voxcpm() -> None:
    provider = resolve_tts_provider(_voxcpm_settings())
    assert isinstance(provider, LanguageRoutedTTSProvider)
    assert isinstance(provider.provider_for_lang("yue"), RunPodGPTSoVITSProvider)
    assert provider.provider_for_lang("yue").endpoint_id == "gptsovits-ep"
    assert isinstance(provider.provider_for_lang("en"), RunPodVoxCPMProvider)
    assert isinstance(provider.provider_for_lang("zh"), RunPodVoxCPMProvider)
    assert provider.provider_for_lang("en").endpoint_id == "voxcpm-ep"
    assert provider.provider_for_lang("zh").endpoint_id == "voxcpm-ep"


def test_runpod_voxcpm_requires_gptsovits_endpoint_for_cantonese_routing() -> None:
    with pytest.raises(RuntimeError, match="RUNPOD_TTS_ENDPOINT_ID"):
        get_tts_provider_dep(
            Settings(
                tts_provider="runpod_voxcpm",
                runpod_api_key="k",
                runpod_voxcpm_endpoint_id="voxcpm-ep",
            )
        )


def test_doubao_opt_in_keeps_doubao_for_the_whole_book() -> None:
    from app.services.tts import DoubaoTTSProvider

    provider = resolve_tts_provider(_voxcpm_settings(), tts_engine="doubao_pro")
    assert isinstance(provider, DoubaoTTSProvider)


def test_mixed_book_routes_each_line_by_synthesis_language() -> None:
    routed = resolve_tts_provider(_voxcpm_settings())
    assert isinstance(routed, LanguageRoutedTTSProvider)

    english_text, english_lang, _ = prepare_line_for_tts(
        spoken_text="Stay back.",
        style_prompt="(calm, measured, natural)",
        lang_hint="en",
        primary_lang="yue",
        cantonese_register="literary_yue",
    )
    cantonese_text, cantonese_lang, _ = prepare_line_for_tts(
        spoken_text="你怎么还在这里",
        style_prompt="(calm, measured, natural)",
        lang_hint="zh",
        primary_lang="yue",
        cantonese_register="literary_yue",
    )
    mandarin_text, mandarin_lang, mandarin_style = prepare_line_for_tts(
        spoken_text="你怎么还在这里",
        style_prompt="(calm, measured, natural)",
        lang_hint="zh",
        primary_lang="zh",
        cantonese_register="literary_yue",
    )

    assert english_lang == "en"
    assert isinstance(routed.provider_for_lang(english_lang), RunPodVoxCPMProvider)
    assert english_text == "Stay back."

    assert cantonese_lang == "yue"
    assert isinstance(routed.provider_for_lang(cantonese_lang), RunPodGPTSoVITSProvider)
    assert cantonese_text == "你怎麼還在這裏"

    assert mandarin_lang == "zh"
    assert isinstance(routed.provider_for_lang(mandarin_lang), RunPodVoxCPMProvider)
    assert mandarin_text == "你怎么还在这里"
    assert mandarin_style.startswith("(普通话，")
    assert "广东话" not in mandarin_style


async def test_language_router_sends_preview_langs_to_matching_providers(tmp_path: Path) -> None:
    default = _RecordingTTS("voxcpm")
    cantonese = _RecordingTTS("gptsovits")
    routed = LanguageRoutedTTSProvider(default=default, cantonese=cantonese)
    storage = LocalDiskStorageBackend(tmp_path / "r2")
    voice = VoiceConfig(voice_id=uuid.uuid4(), name="Preview")

    await routed.synthesize_cached(
        "Hello from Audiobook Studio.",
        "en",
        voice,
        "(calm, measured, natural)",
        storage,
    )
    await routed.synthesize_cached(
        "你怎么还在这里",
        "zh",
        voice,
        "(calm, measured, natural)",
        storage,
    )
    await routed.synthesize_cached(
        "你怎麼還在這裡",
        "yue",
        voice,
        "(广东话，书面语朗读, calm)",
        storage,
    )

    assert default.calls == [
        ("Hello from Audiobook Studio.", "en"),
        ("你怎么还在这里", "zh"),
    ]
    assert cantonese.calls == [("你怎麼還在這裡", "yue")]


async def test_chapter_render_routes_mixed_lines_and_keeps_existing_clips(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "route.db"
    engine = create_db_engine(f"sqlite+aiosqlite:///{db_path}")
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    storage = LocalDiskStorageBackend(tmp_path / "r2")
    settings = Settings(
        tts_provider="runpod_voxcpm",
        storage_mode="local",
        llm_mode="mock",
        runpod_api_key="k",
        runpod_tts_endpoint_id="gptsovits-ep",
        runpod_voxcpm_endpoint_id="voxcpm-ep",
    )
    default = _RecordingTTS("voxcpm")
    cantonese = _RecordingTTS("gptsovits")
    routed = LanguageRoutedTTSProvider(default=default, cantonese=cantonese)

    async def _skip_restitch(*_args: object, **_kwargs: object) -> None:
        return None

    monkeypatch.setattr("app.tasks.pipeline.re_stitch_chapter", _skip_restitch)

    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with session_factory() as session:
            await seed_starter_voices(session)
            yue_voice = (
                await session.execute(
                    select(Voice)
                    .where(Voice.is_starter.is_(True))
                    .options(selectinload(Voice.emotion_clips))
                )
            ).scalars().all()
            yue_voice = next(
                voice
                for voice in yue_voice
                if "yue" in ((voice.profile_json or {}).get("languages_detected") or [])
            )
            book = Book(
                user_id=uuid.uuid4(),
                title="Mixed Route",
                source_r2_key="uploads/u/b/source.epub",
                source_format="epub",
                mode="fiction",
                primary_lang="yue",
                cantonese_register="literary_yue",
            )
            session.add(book)
            await session.flush()
            narrator = Character(
                book_id=book.id,
                canonical_name="Narrator",
                is_narrator=True,
                assigned_voice_id=yue_voice.id,
                line_count=3,
            )
            chapter = Chapter(book_id=book.id, chapter_index=0, title="Chapter 1")
            session.add_all([narrator, chapter])
            await session.flush()

            existing_spoken = "你怎么还在这里"
            existing_style = "(广东话，书面语朗读，calm, measured, natural)"
            voice_cfg = build_voice_config(yue_voice, settings)
            legacy_hash = compute_clip_hash(
                spoken_text=existing_spoken,
                voice_id=voice_cfg.voice_id,
                lora_version=voice_cfg.lora_version,
                style_prompt=existing_style,
                model_version=voice_cfg.model_version,
            )
            existing_key = f"clips/{legacy_hash}.wav"
            storage.put_bytes(existing_key, b"RIFF-EXISTING", content_type="audio/wav")

            session.add_all(
                [
                    ScriptLine(
                        chapter_id=chapter.id,
                        line_index=0,
                        display_text=existing_spoken,
                        spoken_text=existing_spoken,
                        lang_hint="zh",
                        character_id=narrator.id,
                        style_prompt="(calm, measured, natural)",
                        clip_hash=legacy_hash,
                        clip_r2_key=existing_key,
                    ),
                    ScriptLine(
                        chapter_id=chapter.id,
                        line_index=1,
                        display_text="Stay back.",
                        spoken_text="Stay back.",
                        lang_hint="en",
                        character_id=narrator.id,
                        style_prompt="(calm, measured, natural)",
                    ),
                    ScriptLine(
                        chapter_id=chapter.id,
                        line_index=2,
                        display_text="为什么还不走",
                        spoken_text="为什么还不走",
                        lang_hint="zh",
                        character_id=narrator.id,
                        style_prompt="(calm, measured, natural)",
                    ),
                ]
            )
            await session.commit()
            chapter_id = chapter.id

        async with session_factory() as session:
            await run_chapter_render_job(
                session,
                chapter_id=chapter_id,
                storage=storage,
                tts_provider=routed,
                settings=settings,
            )
            await session.commit()
            rows = list(
                (
                    await session.execute(
                        select(ScriptLine)
                        .where(ScriptLine.chapter_id == chapter_id)
                        .order_by(ScriptLine.line_index.asc())
                    )
                ).scalars()
            )

        assert rows[0].clip_r2_key == existing_key
        assert storage.get_bytes(existing_key) == b"RIFF-EXISTING"
        assert default.calls == [("Stay back.", "en")]
        assert cantonese.calls == [("為什麼還不走", "yue")]
        assert rows[0].display_text == existing_spoken
    finally:
        await engine.dispose()
