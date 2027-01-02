"""Schema, foreign-key, index, migration, and starter-voice seed tests (T0.2)."""

import os
import uuid

import asyncpg
import pytest
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import (
    Base,
    Book,
    Chapter,
    Character,
    Job,
    PronunciationRule,
    ScriptLine,
    SoundVaultAsset,
    Voice,
    create_db_engine,
    run_postgres_migrations,
    seed_sound_vault,
    seed_starter_voices,
)

EXPECTED_TABLES = {
    "voices",
    "books",
    "chapters",
    "characters",
    "script_lines",
    "sound_vault_assets",
    "pronunciation_rules",
    "jobs",
    "listening_progress",
}

REQUIRED_INDEXES = {
    "idx_script_lines_chapter_line_index",
    "idx_chapters_book_chapter_index",
    "idx_script_lines_clip_hash",
    "idx_sound_vault_assets_type_tag",
    "idx_listening_progress_user_updated",
    "idx_listening_progress_user_book",
}

REQUIRED_PROFILE_KEYS = {
    "gender",
    "age_group",
    "languages_detected",
    "accent_dialect",
    "timbre_tags",
    "delivery_style",
    "summary",
}


def _assert_starter_voices(voices: list[Voice]) -> None:
    assert len(voices) == 6
    assert all(v.is_starter for v in voices)
    assert all(v.user_id is None for v in voices)

    languages: set[str] = set()
    for voice in voices:
        assert REQUIRED_PROFILE_KEYS.issubset(voice.profile_json.keys())
        languages.update(voice.profile_json["languages_detected"])
        assert voice.ref_wav_r2_key
        ref_key = voice.ref_wav_r2_key
        assert ref_key.endswith("/emotions/neutral.wav") or ref_key.endswith("/ref.wav")
        if voice.model_type == "lora_voxcpm2":
            assert voice.lora_r2_key == f"voices/{voice.id}/lora/v1/adapter.safetensors"
            assert voice.lora_version >= 1
        else:
            assert voice.model_type in {"zero_shot", "finetuned_v2pro"}
            assert voice.lora_r2_key is None
            assert voice.lora_version == 0

    assert {"en", "zh", "yue"}.issubset(languages)


async def test_sqlite_schema_indexes_seed_and_constraints() -> None:
    engine = create_db_engine("sqlite+aiosqlite:///:memory:")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

            def _inspect_schema(sync_conn: object) -> tuple[set[str], set[str]]:
                inspector = inspect(sync_conn)  # type: ignore[arg-type]
                tables = set(inspector.get_table_names())
                indexes: set[str] = set()
                for tbl in tables:
                    for idx in inspector.get_indexes(tbl):
                        if idx["name"] is not None:
                            indexes.add(idx["name"])
                return tables, indexes

            tables, indexes = await conn.run_sync(_inspect_schema)

        assert EXPECTED_TABLES.issubset(tables)
        assert REQUIRED_INDEXES.issubset(indexes)

        async with AsyncSession(engine, expire_on_commit=False) as session:
            async with session.begin():
                await seed_starter_voices(session)
                await seed_sound_vault(session)
            async with session.begin():
                await seed_starter_voices(session)
                await seed_sound_vault(session)

            voices = list((await session.execute(select(Voice))).scalars())
            vault = list((await session.execute(select(SoundVaultAsset))).scalars())
            assert len(vault) >= 17
            _assert_starter_voices(voices)

            arthur = next(
                v
                for v in voices
                if v.id == uuid.UUID("00000000-0000-4000-8000-000000000101")
            )
            arthur.model_type = "finetuned_v2pro"
            await session.commit()
            async with session.begin():
                await seed_starter_voices(session)
            await session.refresh(arthur)
            assert arthur.model_type == "finetuned_v2pro"

            # Relational graph: Book -> Chapter + Character + ScriptLine + Rule + Job
            user_id = uuid.uuid4()
            custom_voice = Voice(
                user_id=user_id,
                name="Custom Narrator",
                is_starter=False,
                model_type="zero_shot",
                training_status="ready",
                profile_json={"gender": "male"},
            )
            book = Book(
                user_id=user_id,
                title="Kowloon Night Ferry",
                author="Test Author",
                source_r2_key=f"uploads/{user_id}/book/source.epub",
                source_format="epub",
                mode="fiction",
                primary_lang="yue",
                soundscape_mode="audio_drama",
                tts_engine="voxcpm2",
                cantonese_register="adapted_yue",
            )
            session.add_all([custom_voice, book])
            await session.flush()

            chapter = Chapter(
                book_id=book.id,
                chapter_index=1,
                title="Chapter 1",
                status="directed",
            )
            character = Character(
                book_id=book.id,
                canonical_name="Julian Vance",
                aliases=["the stranger", "Mr. Vance"],
                line_count=1,
                is_narrator=False,
                assigned_voice_id=custom_voice.id,
            )
            rule = PronunciationRule(
                book_id=book.id,
                source_term="行",
                replacement_text="haang4",
                lang="yue",
            )
            job = Job(
                user_id=user_id,
                job_type="book_direct",
                target_id=book.id,
                status="queued",
            )
            session.add_all([chapter, character, rule, job])
            await session.flush()

            line = ScriptLine(
                chapter_id=chapter.id,
                line_index=0,
                display_text="Rain drummed against the ferry terminal.",
                spoken_text="Rain drummed against the ferry terminal.",
                lang_hint="en",
                character_id=character.id,
                style_prompt="(calm, atmospheric, measured pace)",
                pause_after_ms=450,
                scene_bgm_mood="noir_tension",
                scene_ambience="rain_on_window",
                clip_hash="abc123",
                start_ms=0,
                end_ms=3420,
            )
            session.add(line)
            await session.commit()

            # Deleting custom voice sets assigned_voice_id to NULL
            await session.delete(custom_voice)
            await session.commit()
            await session.refresh(character)
            assert character.assigned_voice_id is None

            # Deleting book cascades to chapter, character, script_line, and rule
            await session.delete(book)
            await session.commit()
            assert (await session.execute(select(Chapter))).scalars().all() == []
            assert (await session.execute(select(Character))).scalars().all() == []
            assert (await session.execute(select(ScriptLine))).scalars().all() == []
            assert (await session.execute(select(PronunciationRule))).scalars().all() == []

        # Foreign key violation check
        async with AsyncSession(engine, expire_on_commit=False) as session:
            session.add(
                Chapter(
                    book_id=uuid.uuid4(),
                    chapter_index=0,
                    title="Orphan Chapter",
                )
            )
            with pytest.raises(IntegrityError):
                await session.commit()
            await session.rollback()

        # Unique index check on (chapter_id, line_index)
        async with AsyncSession(engine, expire_on_commit=False) as session:
            b2 = Book(
                user_id=uuid.uuid4(),
                title="Unique Index Test",
                source_r2_key="uploads/u/b/source.pdf",
                source_format="pdf",
                mode="nonfiction",
                primary_lang="en",
            )
            session.add(b2)
            await session.flush()
            c2 = Chapter(book_id=b2.id, chapter_index=0, title="Intro")
            session.add(c2)
            await session.flush()
            session.add_all(
                [
                    ScriptLine(
                        chapter_id=c2.id,
                        line_index=0,
                        display_text="First",
                        spoken_text="First",
                    ),
                    ScriptLine(
                        chapter_id=c2.id,
                        line_index=0,
                        display_text="Duplicate",
                        spoken_text="Duplicate",
                    ),
                ]
            )
            with pytest.raises(IntegrityError):
                await session.commit()
            await session.rollback()
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_postgres_raw_sql_migrations_and_orm_compatibility() -> None:
    test_pg_url = os.environ.get("TEST_POSTGRES_URL")
    if not test_pg_url:
        pytest.skip("TEST_POSTGRES_URL not set; skipping live PostgreSQL migration test.")

    raw_dsn = test_pg_url.replace("postgresql+asyncpg://", "postgresql://", 1)
    admin_conn = await asyncpg.connect(raw_dsn)
    try:
        await admin_conn.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
    finally:
        await admin_conn.close()

    applied = await run_postgres_migrations(test_pg_url)
    assert applied == [
        "001_initial_schema.sql",
        "002_seed_starter_voices.sql",
        "003_voxcpm2_audio_drama.sql",
        "004_expand_sound_vault.sql",
        "005_book_description.sql",
        "006_listening_progress.sql",
    ]

    human_transcript = "HUMAN STARTER TRANSCRIPT KEEP"
    arthur_neutral_clip = uuid.UUID("00000000-0000-4000-8000-000000001101")
    admin_conn = await asyncpg.connect(raw_dsn)
    try:
        await admin_conn.execute(
            "UPDATE voice_emotion_clips SET ref_text = $1 WHERE id = $2",
            human_transcript,
            arthur_neutral_clip,
        )
        await run_postgres_migrations(test_pg_url)
        kept = await admin_conn.fetchval(
            "SELECT ref_text FROM voice_emotion_clips WHERE id = $1",
            arthur_neutral_clip,
        )
        assert kept == human_transcript
    finally:
        await admin_conn.close()

    # Inspect schema, FKs, and indexes directly in PostgreSQL
    engine = create_db_engine(test_pg_url)
    try:
        async with engine.connect() as conn:
            tbl_rows = await conn.execute(
                text(
                    "SELECT table_name FROM information_schema.tables "
                    "WHERE table_schema = 'public'"
                )
            )
            tables = {row[0] for row in tbl_rows}
            assert EXPECTED_TABLES.issubset(tables)

            fk_rows = await conn.execute(
                text(
                    "SELECT constraint_name FROM information_schema.table_constraints "
                    "WHERE table_schema = 'public' AND constraint_type = 'FOREIGN KEY'"
                )
            )
            fk_names = [row[0] for row in fk_rows]
            assert len(fk_names) == 9

            idx_rows = await conn.execute(
                text("SELECT indexname FROM pg_indexes WHERE schemaname = 'public'")
            )
            indexes = {row[0] for row in idx_rows}
            assert REQUIRED_INDEXES.issubset(indexes)

        async with AsyncSession(engine, expire_on_commit=False) as session:
            voices = list((await session.execute(select(Voice))).scalars())
            _assert_starter_voices(voices)
            await session.commit()

            async with session.begin():
                await seed_starter_voices(session)
                await seed_sound_vault(session)

            voices_after = list((await session.execute(select(Voice))).scalars())
            _assert_starter_voices(voices_after)
            arthur = next(
                v
                for v in voices_after
                if v.id == uuid.UUID("00000000-0000-4000-8000-000000000101")
            )
            assert arthur.model_type == "finetuned_v2pro"

            # Verify TEXT[] and JSONB round-trip through SQLAlchemy ORM
            user_id = uuid.uuid4()
            book = Book(
                user_id=user_id,
                title="Postgres Roundtrip",
                source_r2_key=f"uploads/{user_id}/book/source.epub",
                source_format="epub",
                mode="fiction",
                primary_lang="yue",
            )
            session.add(book)
            await session.flush()

            character = Character(
                book_id=book.id,
                canonical_name="Julian Vance",
                aliases=["the stranger", "Julian"],
                vocal_traits_json={"pitch": "low", "pace": "measured"},
                assigned_voice_id=voices_after[0].id,
            )
            session.add(character)
            await session.commit()

            fetched = await session.get(Character, character.id)
            assert fetched is not None
            assert fetched.aliases == ["the stranger", "Julian"]
            assert fetched.vocal_traits_json == {"pitch": "low", "pace": "measured"}

            # Verify jobs updated_at trigger works
            job = Job(user_id=user_id, job_type="book_direct", target_id=book.id)
            session.add(job)
            await session.commit()
            initial_updated_at = job.updated_at

            await session.execute(
                text("UPDATE jobs SET status = 'running' WHERE id = :job_id"),
                {"job_id": job.id},
            )
            await session.commit()
            await session.refresh(job)
            assert job.status == "running"
            assert job.updated_at >= initial_updated_at

            # Cleanup test records
            await session.delete(book)
            await session.delete(job)
            await session.commit()
    finally:
        await engine.dispose()
