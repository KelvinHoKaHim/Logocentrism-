"""Idempotent first-run demo book and starter voice asset seeder (T7.1).

Ensures fresh user accounts immediately see:
- 6 starter voices (EN/ZH/YUE) with live playable emotion WAV clips in storage
- 1 pre-synced ~60-second bilingual fiction demo chapter ("Harbor Lights / 維港燈影")
"""

from __future__ import annotations

import io
import os
import tempfile
import uuid
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf
from ebooklib import epub
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config import Settings
from app.db.models import Book, Chapter, Character, ScriptLine, Voice
from app.db.seed import seed_starter_voices
from app.services.storage import StorageBackend, upload_source_key
from app.services.tts import EmotionClipConfig, TTSProvider, VoiceConfig

DEMO_OWNER_USER_ID = uuid.UUID("00000000-0000-4000-8000-000000000001")
DEMO_BOOK_ID = uuid.UUID("00000000-0000-4000-8000-00000000d001")
DEMO_CHAPTER_ID = uuid.UUID("00000000-0000-4000-8000-00000000c001")
DEMO_CHAR_NARRATOR_ID = uuid.UUID("00000000-0000-4000-8000-00000000a001")
DEMO_CHAR_JULIAN_ID = uuid.UUID("00000000-0000-4000-8000-00000000a002")
DEMO_CHAR_MEI_ID = uuid.UUID("00000000-0000-4000-8000-00000000a003")

ARTHUR_VOICE_ID = uuid.UUID("00000000-0000-4000-8000-000000000101")
CHI_YUEN_VOICE_ID = uuid.UUID("00000000-0000-4000-8000-000000000103")
HIU_TUNG_VOICE_ID = uuid.UUID("00000000-0000-4000-8000-000000000104")

# 10 bilingual EN / Cantonese / HK code-switched lines calibrated to ~60s total mastered audio.
DEMO_SCRIPT_LINES: list[dict[str, Any]] = [
    {
        "id": uuid.UUID("00000000-0000-4000-8000-00000000e001"),
        "line_index": 0,
        "character_id": DEMO_CHAR_NARRATOR_ID,
        "emotion_slot": "neutral",
        "lang_hint": "en",
        "speed_factor": 1.0,
        "pause_after_ms": 550,
        "display_text": (
            "Rain drummed against the Tsim Sha Tsui ferry terminal glass "
            "as the midnight horn echoed."
        ),
    },
    {
        "id": uuid.UUID("00000000-0000-4000-8000-00000000e002"),
        "line_index": 1,
        "character_id": DEMO_CHAR_NARRATOR_ID,
        "emotion_slot": "neutral",
        "lang_hint": "yue",
        "speed_factor": 1.0,
        "pause_after_ms": 550,
        "display_text": "遠處維港嘅霓虹燈光倒映喺漆黑海面，隨著夜雨慢慢散開。",
    },
    {
        "id": uuid.UUID("00000000-0000-4000-8000-00000000e003"),
        "line_index": 2,
        "character_id": DEMO_CHAR_JULIAN_ID,
        "emotion_slot": "tense",
        "lang_hint": "yue",
        "speed_factor": 0.96,
        "pause_after_ms": 600,
        "display_text": "「你唔使再講，件事比我想像中更加複雜，我自己會處理。」",
    },
    {
        "id": uuid.UUID("00000000-0000-4000-8000-00000000e004"),
        "line_index": 3,
        "character_id": DEMO_CHAR_MEI_ID,
        "emotion_slot": "warm",
        "lang_hint": "mixed",
        "speed_factor": 1.0,
        "pause_after_ms": 550,
        "display_text": "「唔緊要呀，我同你一齊睇一次份 draft，實會趕得切個 deadline。」",
    },
    {
        "id": uuid.UUID("00000000-0000-4000-8000-00000000e005"),
        "line_index": 4,
        "character_id": DEMO_CHAR_NARRATOR_ID,
        "emotion_slot": "neutral",
        "lang_hint": "en",
        "speed_factor": 1.0,
        "pause_after_ms": 500,
        "display_text": (
            "Julian checked his watch and slid the sealed archive envelope "
            "across the damp wooden bench."
        ),
    },
    {
        "id": uuid.UUID("00000000-0000-4000-8000-00000000e006"),
        "line_index": 5,
        "character_id": DEMO_CHAR_JULIAN_ID,
        "emotion_slot": "sad",
        "lang_hint": "en",
        "speed_factor": 0.95,
        "pause_after_ms": 600,
        "display_text": (
            '"If the morning boat leaves without that ledger, '
            'neither of us gets a second chance."'
        ),
    },
    {
        "id": uuid.UUID("00000000-0000-4000-8000-00000000e007"),
        "line_index": 6,
        "character_id": DEMO_CHAR_MEI_ID,
        "emotion_slot": "excited",
        "lang_hint": "mixed",
        "speed_factor": 1.02,
        "pause_after_ms": 550,
        "display_text": "「等陣先！你睇下個 harbor schedule，最後一班船仲有十分鐘開。」",
    },
    {
        "id": uuid.UUID("00000000-0000-4000-8000-00000000e008"),
        "line_index": 7,
        "character_id": DEMO_CHAR_JULIAN_ID,
        "emotion_slot": "warm",
        "lang_hint": "yue",
        "speed_factor": 1.0,
        "pause_after_ms": 550,
        "display_text": "「多謝你一直陪住我，如果冇你幫手我真係唔知點算好。」",
    },
    {
        "id": uuid.UUID("00000000-0000-4000-8000-00000000e009"),
        "line_index": 8,
        "character_id": DEMO_CHAR_MEI_ID,
        "emotion_slot": "neutral",
        "lang_hint": "en",
        "speed_factor": 1.0,
        "pause_after_ms": 550,
        "display_text": (
            '"Keep your coat closed and follow me toward Pier Four '
            'before the boarding gate shuts."'
        ),
    },
    {
        "id": uuid.UUID("00000000-0000-4000-8000-00000000e010"),
        "line_index": 9,
        "character_id": DEMO_CHAR_NARRATOR_ID,
        "emotion_slot": "warm",
        "lang_hint": "en",
        "speed_factor": 0.96,
        "pause_after_ms": 600,
        "display_text": (
            "Above the pier, the harbor fog parted to reveal "
            "a steady amber beacon crossing the water."
        ),
    },
]


def is_shared_demo_book(book: Book) -> bool:
    """Return True if book is the shared first-run demo book."""
    return book.id == DEMO_BOOK_ID or bool((book.settings_json or {}).get("is_demo"))


def _pad_or_fit_wav_duration(wav_bytes: bytes, target_duration_ms: int) -> bytes:
    """Ensure starter emotion clip WAV matches its declared duration_ms cleanly."""
    from app.services.audio_master import MASTER_SAMPLE_RATE, generate_room_tone_samples

    raw, src_sr = sf.read(io.BytesIO(wav_bytes), dtype="float32", always_2d=True)
    mono = raw.mean(axis=1).astype(np.float32)
    target_sr = MASTER_SAMPLE_RATE
    if src_sr != target_sr and mono.size > 0:
        new_len = max(1, round(mono.size * target_sr / src_sr))
        x_old = np.linspace(0.0, 1.0, num=mono.size, endpoint=False)
        x_new = np.linspace(0.0, 1.0, num=new_len, endpoint=False)
        mono = np.interp(x_new, x_old, mono).astype(np.float32)

    target_samples = max(1, round(target_duration_ms * target_sr / 1000.0))
    if mono.size < target_samples:
        pad_ms = max(1, round((target_samples - mono.size) * 1000.0 / target_sr))
        room_tone = generate_room_tone_samples(pad_ms, sample_rate=target_sr, seed=target_samples)
        if room_tone.size < (target_samples - mono.size):
            extra = np.zeros(target_samples - mono.size - room_tone.size, dtype=np.float32)
            room_tone = np.concatenate([room_tone, extra])
        mono = np.concatenate([mono, room_tone[: target_samples - mono.size]])
    elif mono.size > target_samples:
        mono = mono[:target_samples]

    buf = io.BytesIO()
    sf.write(buf, mono, target_sr, format="WAV", subtype="PCM_16")
    return buf.getvalue()


def _build_demo_epub_bytes() -> bytes:
    book = epub.EpubBook()
    book.set_identifier("urn:uuid:00000000-0000-4000-8000-00000000d001")
    book.set_title("Harbor Lights / 維港燈影")
    book.set_language("yue")
    book.add_author("Mei-Ling Ho")

    paragraphs = "".join(f"<p>{item['display_text']}</p>" for item in DEMO_SCRIPT_LINES)
    ch0 = epub.EpubHtml(
        title="Chapter 1: Kowloon Pier (Demo)",
        file_name="ch0.xhtml",
        lang="en",
    )
    ch0.content = f"<html><body><h1>Chapter 1: Kowloon Pier</h1>{paragraphs}</body></html>"
    book.add_item(ch0)
    book.toc = (ch0,)
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = ["nav", ch0]

    fd, path = tempfile.mkstemp(suffix=".epub")
    os.close(fd)
    try:
        epub.write_epub(path, book)
        return Path(path).read_bytes()
    finally:
        if os.path.exists(path):
            os.unlink(path)


async def seed_starter_voice_assets(
    session: AsyncSession,
    *,
    storage: StorageBackend,
    tts_provider: TTSProvider,
    settings: Settings,
) -> list[Voice]:
    """Ensure all 6 starter voices exist in DB and have playable WAVs in storage."""
    await seed_starter_voices(session)
    stmt = (
        select(Voice)
        .where(Voice.is_starter.is_(True))
        .options(selectinload(Voice.emotion_clips))
        .order_by(Voice.id.asc())
    )
    voices = list((await session.execute(stmt)).scalars())

    for voice in voices:
        if voice.model_type == "finetuned_v2pro" and settings.tts_provider == "mock":
            if voice.gpt_ckpt_r2_key and not storage.object_exists(voice.gpt_ckpt_r2_key):
                storage.put_bytes(
                    voice.gpt_ckpt_r2_key,
                    f"starter-gpt-weights:{voice.id}".encode(),
                    content_type="application/octet-stream",
                )
            if voice.sovits_pth_r2_key and not storage.object_exists(voice.sovits_pth_r2_key):
                storage.put_bytes(
                    voice.sovits_pth_r2_key,
                    f"starter-sovits-weights:{voice.id}".encode(),
                    content_type="application/octet-stream",
                )

        voice_cfg = VoiceConfig(
            voice_id=voice.id,
            name=voice.name,
            model_type=voice.model_type,
            gpt_ckpt_r2_key=voice.gpt_ckpt_r2_key,
            sovits_pth_r2_key=voice.sovits_pth_r2_key,
            model_version=settings.tts_model_version,
        )
        for clip in voice.emotion_clips:
            if storage.object_exists(clip.r2_wav_key):
                continue
            emotion_cfg = EmotionClipConfig(
                slot=clip.slot,
                r2_wav_key=clip.r2_wav_key,
                ref_text=clip.ref_text,
                ref_lang=clip.ref_lang,
            )
            raw_wav = await tts_provider.synthesize_line(
                text=clip.ref_text,
                lang=clip.ref_lang,
                voice_config=voice_cfg,
                emotion_clip=emotion_cfg,
                speed_factor=1.0,
            )
            fitted_wav = _pad_or_fit_wav_duration(raw_wav, clip.duration_ms)
            storage.put_bytes(clip.r2_wav_key, fitted_wav, content_type="audio/wav")

    await session.flush()
    return voices


async def seed_demo_book(
    session: AsyncSession,
    *,
    storage: StorageBackend,
    tts_provider: TTSProvider,
    settings: Settings,
    owner_user_id: uuid.UUID = DEMO_OWNER_USER_ID,
) -> Book:
    """Idempotently seed starter voice assets and the ~60s bilingual demo chapter."""
    await seed_starter_voice_assets(
        session,
        storage=storage,
        tts_provider=tts_provider,
        settings=settings,
    )

    existing_book = await session.get(Book, DEMO_BOOK_ID)
    existing_chapter = await session.get(Chapter, DEMO_CHAPTER_ID)
    if (
        existing_book is not None
        and existing_book.status == "ready"
        and existing_chapter is not None
        and existing_chapter.audio_r2_key
        and existing_chapter.sync_json_r2_key
        and storage.object_exists(existing_chapter.audio_r2_key)
        and storage.object_exists(existing_chapter.sync_json_r2_key)
    ):
        return existing_book

    source_key = upload_source_key(owner_user_id, DEMO_BOOK_ID, "epub")
    if not storage.object_exists(source_key):
        storage.put_bytes(
            source_key,
            _build_demo_epub_bytes(),
            content_type="application/epub+zip",
        )

    if existing_book is None:
        book = Book(
            id=DEMO_BOOK_ID,
            user_id=owner_user_id,
            title="Harbor Lights / 維港燈影",
            author="Mei-Ling Ho",
            cover_r2_key=None,
            source_r2_key=source_key,
            source_format="epub",
            mode="fiction",
            primary_lang="yue",
            cantonese_register="colloquial_dialogue_yue",
            settings_json={"is_demo": True, "footnote_mode": "skip"},
            status="awaiting_cast_review",
            progress_json={
                "stage": "awaiting_cast_review",
                "chapters_done": 1,
                "chapters_total": 1,
            },
        )
        session.add(book)
    else:
        book = existing_book
        book.source_r2_key = source_key
        book.settings_json = {"is_demo": True, "footnote_mode": "skip"}
        book.status = "awaiting_cast_review"
    await session.flush()

    if existing_chapter is None:
        chapter = Chapter(
            id=DEMO_CHAPTER_ID,
            book_id=DEMO_BOOK_ID,
            chapter_index=0,
            title="Chapter 1: Kowloon Pier (Demo)",
            heading_path="Chapter 1: Kowloon Pier",
            rolling_summary=(
                "Julian Vance and Mei meet at Tsim Sha Tsui pier during a midnight rainstorm."
            ),
            status="directed",
        )
        session.add(chapter)
    else:
        chapter = existing_chapter
        chapter.status = "directed"
    await session.flush()

    char_specs: list[dict[str, Any]] = [
        {
            "id": DEMO_CHAR_NARRATOR_ID,
            "canonical_name": "Narrator",
            "aliases": [],
            "line_count": 4,
            "is_narrator": True,
            "bio_text": (
                "Atmospheric bilingual narrator guiding the listener through Victoria Harbour."
            ),
            "vocal_traits_json": {"delivery_style": "editorial_narrator"},
            "assigned_voice_id": ARTHUR_VOICE_ID,
            "match_reason": (
                "Matched Arthur Pendelton: fine-tuned v2Pro quality, suited for narration."
            ),
        },
        {
            "id": DEMO_CHAR_JULIAN_ID,
            "canonical_name": "Julian Vance",
            "aliases": ["the stranger"],
            "line_count": 3,
            "is_narrator": False,
            "bio_text": "Mid-40s weary harbor investigator carrying a sealed archive ledger.",
            "vocal_traits_json": {
                "gender": "male",
                "age_group": "middle_aged",
                "timbre_tags": ["deep", "warm"],
            },
            "assigned_voice_id": CHI_YUEN_VOICE_ID,
            "match_reason": (
                "Matched Chi-Yuen Chan: native/fluent in yue, male register match, "
                "deep warm timbre."
            ),
        },
        {
            "id": DEMO_CHAR_MEI_ID,
            "canonical_name": "Mei",
            "aliases": [],
            "line_count": 3,
            "is_narrator": False,
            "bio_text": (
                "Quick-witted Hong Kong reporter fluent in Cantonese-English code-switching."
            ),
            "vocal_traits_json": {
                "gender": "female",
                "age_group": "young",
                "timbre_tags": ["clear", "warm"],
            },
            "assigned_voice_id": HIU_TUNG_VOICE_ID,
            "match_reason": (
                "Matched Hiu-Tung Lam: native/fluent in yue, female register match, "
                "clear agile tone."
            ),
        },
    ]

    for spec in char_specs:
        existing_char = await session.get(Character, spec["id"])
        if existing_char is None:
            session.add(Character(book_id=DEMO_BOOK_ID, **spec))
        else:
            for key, value in spec.items():
                if key != "id":
                    setattr(existing_char, key, value)
    await session.flush()

    for line_spec in DEMO_SCRIPT_LINES:
        existing_line = await session.get(ScriptLine, line_spec["id"])
        if existing_line is None:
            session.add(
                ScriptLine(
                    id=line_spec["id"],
                    chapter_id=DEMO_CHAPTER_ID,
                    line_index=line_spec["line_index"],
                    display_text=line_spec["display_text"],
                    spoken_text=line_spec["display_text"],
                    lang_hint=line_spec["lang_hint"],
                    character_id=line_spec["character_id"],
                    emotion_slot=line_spec["emotion_slot"],
                    speed_factor=line_spec["speed_factor"],
                    pause_after_ms=line_spec["pause_after_ms"],
                )
            )
        else:
            existing_line.line_index = line_spec["line_index"]
            existing_line.display_text = line_spec["display_text"]
            existing_line.spoken_text = line_spec["display_text"]
            existing_line.lang_hint = line_spec["lang_hint"]
            existing_line.character_id = line_spec["character_id"]
            existing_line.emotion_slot = line_spec["emotion_slot"]
            existing_line.speed_factor = line_spec["speed_factor"]
            existing_line.pause_after_ms = line_spec["pause_after_ms"]
    await session.flush()

    from app.tasks.pipeline import run_book_render_job

    await run_book_render_job(
        session,
        book_id=DEMO_BOOK_ID,
        storage=storage,
        tts_provider=tts_provider,
        settings=settings,
    )
    await session.flush()
    return book
