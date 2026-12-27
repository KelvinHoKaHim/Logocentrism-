-- Audiobook Studio — Initial PostgreSQL / Supabase Schema (T0.2)
-- Source of truth: docs/APP_SPEC.md Section 6.1

CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- 1. Voices (starter voices have user_id = NULL and is_starter = TRUE)
CREATE TABLE IF NOT EXISTS voices (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NULL,
    name TEXT NOT NULL,
    is_starter BOOLEAN NOT NULL DEFAULT FALSE,
    model_type TEXT NOT NULL CHECK (model_type IN ('zero_shot', 'finetuned_v2pro')),
    training_status TEXT NOT NULL DEFAULT 'ready'
        CHECK (training_status IN ('ready', 'queued', 'training', 'failed')),
    gpt_ckpt_r2_key TEXT NULL,
    sovits_pth_r2_key TEXT NULL,
    profile_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 2. Voice Emotion Reference Clips (5-slot bank per voice)
CREATE TABLE IF NOT EXISTS voice_emotion_clips (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    voice_id UUID NOT NULL REFERENCES voices(id) ON DELETE CASCADE,
    slot TEXT NOT NULL CHECK (slot IN ('neutral', 'warm', 'tense', 'sad', 'excited')),
    r2_wav_key TEXT NOT NULL,
    ref_text TEXT NOT NULL,
    ref_lang TEXT NOT NULL CHECK (ref_lang IN ('en', 'zh', 'yue')),
    duration_ms INTEGER NOT NULL CHECK (duration_ms > 0),
    CONSTRAINT uq_voice_emotion_clips_voice_slot UNIQUE (voice_id, slot)
);

-- 3. Books
CREATE TABLE IF NOT EXISTS books (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL,
    title TEXT NOT NULL,
    author TEXT NULL,
    cover_r2_key TEXT NULL,
    source_r2_key TEXT NOT NULL,
    source_format TEXT NOT NULL CHECK (source_format IN ('pdf', 'epub')),
    mode TEXT NOT NULL CHECK (mode IN ('fiction', 'nonfiction')),
    primary_lang TEXT NOT NULL CHECK (primary_lang IN ('en', 'zh', 'yue')),
    cantonese_register TEXT NULL DEFAULT 'literary_yue'
        CHECK (
            cantonese_register IS NULL
            OR cantonese_register IN ('literary_yue', 'colloquial_dialogue_yue')
        ),
    settings_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    status TEXT NOT NULL DEFAULT 'uploaded'
        CHECK (
            status IN (
                'uploaded',
                'parsing',
                'directing',
                'awaiting_cast_review',
                'rendering',
                'ready',
                'failed'
            )
        ),
    progress_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    m4b_r2_key TEXT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 4. Chapters
CREATE TABLE IF NOT EXISTS chapters (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    book_id UUID NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    chapter_index INTEGER NOT NULL CHECK (chapter_index >= 0),
    title TEXT NOT NULL,
    heading_path TEXT NULL,
    rolling_summary TEXT NULL,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'directed', 'rendering', 'ready', 'failed')),
    audio_r2_key TEXT NULL,
    sync_json_r2_key TEXT NULL,
    duration_ms INTEGER NULL CHECK (duration_ms IS NULL OR duration_ms >= 0)
);

-- 5. Characters (Character Bible per book)
CREATE TABLE IF NOT EXISTS characters (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    book_id UUID NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    canonical_name TEXT NOT NULL,
    aliases TEXT[] NOT NULL DEFAULT '{}'::text[],
    line_count INTEGER NOT NULL DEFAULT 0 CHECK (line_count >= 0),
    is_narrator BOOLEAN NOT NULL DEFAULT FALSE,
    bio_text TEXT NULL,
    vocal_traits_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    assigned_voice_id UUID NULL REFERENCES voices(id) ON DELETE SET NULL,
    match_reason TEXT NULL,
    CONSTRAINT uq_characters_book_canonical_name UNIQUE (book_id, canonical_name)
);

-- 6. Script Lines (atomic directed sentences + exact sync timestamps)
CREATE TABLE IF NOT EXISTS script_lines (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    chapter_id UUID NOT NULL REFERENCES chapters(id) ON DELETE CASCADE,
    line_index INTEGER NOT NULL CHECK (line_index >= 0),
    display_text TEXT NOT NULL,
    spoken_text TEXT NOT NULL,
    lang_hint TEXT NOT NULL DEFAULT 'en'
        CHECK (lang_hint IN ('en', 'zh', 'yue', 'mixed')),
    character_id UUID NULL REFERENCES characters(id) ON DELETE SET NULL,
    emotion_slot TEXT NOT NULL DEFAULT 'neutral'
        CHECK (emotion_slot IN ('neutral', 'warm', 'tense', 'sad', 'excited')),
    speed_factor DOUBLE PRECISION NOT NULL DEFAULT 1.0 CHECK (speed_factor > 0),
    pause_after_ms INTEGER NOT NULL DEFAULT 400 CHECK (pause_after_ms >= 0),
    pronunciation_override TEXT NULL,
    clip_hash TEXT NULL,
    clip_r2_key TEXT NULL,
    start_ms INTEGER NULL CHECK (start_ms IS NULL OR start_ms >= 0),
    end_ms INTEGER NULL
        CHECK (end_ms IS NULL OR (start_ms IS NOT NULL AND end_ms >= start_ms))
);

-- 7. Per-Book Pronunciation Dictionary
CREATE TABLE IF NOT EXISTS pronunciation_rules (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    book_id UUID NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    source_term TEXT NOT NULL,
    replacement_text TEXT NOT NULL,
    lang TEXT NOT NULL CHECK (lang IN ('en', 'zh', 'yue', 'mixed')),
    CONSTRAINT uq_pronunciation_rules_book_term_lang UNIQUE (book_id, source_term, lang)
);

-- 8. Async Background Jobs
CREATE TABLE IF NOT EXISTS jobs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL,
    job_type TEXT NOT NULL
        CHECK (
            job_type IN (
                'voice_tag',
                'voice_train',
                'book_direct',
                'chapter_render',
                'line_regen',
                'm4b_export'
            )
        ),
    target_id UUID NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued'
        CHECK (status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')),
    error_message TEXT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Required indexes (T0.2)
CREATE UNIQUE INDEX IF NOT EXISTS idx_script_lines_chapter_line_index
    ON script_lines (chapter_id, line_index);

CREATE UNIQUE INDEX IF NOT EXISTS idx_chapters_book_chapter_index
    ON chapters (book_id, chapter_index);

CREATE INDEX IF NOT EXISTS idx_script_lines_clip_hash
    ON script_lines (clip_hash);

-- Supporting query and FK indexes
CREATE INDEX IF NOT EXISTS idx_voices_user_starter
    ON voices (user_id, is_starter);

CREATE INDEX IF NOT EXISTS idx_books_user_created
    ON books (user_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_characters_book_id
    ON characters (book_id);

CREATE INDEX IF NOT EXISTS idx_script_lines_character_id
    ON script_lines (character_id);

CREATE INDEX IF NOT EXISTS idx_pronunciation_rules_book_id
    ON pronunciation_rules (book_id);

CREATE INDEX IF NOT EXISTS idx_jobs_target_type
    ON jobs (target_id, job_type);

CREATE INDEX IF NOT EXISTS idx_jobs_user_status
    ON jobs (user_id, status);

-- Updated-at trigger for jobs
CREATE OR REPLACE FUNCTION set_jobs_updated_at()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
BEGIN
    NEW.updated_at = NOW();
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_jobs_updated_at ON jobs;
CREATE TRIGGER trg_jobs_updated_at
    BEFORE UPDATE ON jobs
    FOR EACH ROW
    EXECUTE FUNCTION set_jobs_updated_at();

-- Supabase-only: attach auth.users FKs when running on Supabase Postgres
DO $$
BEGIN
    IF EXISTS (
        SELECT 1
        FROM information_schema.tables
        WHERE table_schema = 'auth' AND table_name = 'users'
    ) THEN
        IF NOT EXISTS (
            SELECT 1 FROM pg_constraint WHERE conname = 'fk_voices_user_id'
        ) THEN
            ALTER TABLE voices
                ADD CONSTRAINT fk_voices_user_id
                FOREIGN KEY (user_id) REFERENCES auth.users(id) ON DELETE CASCADE;
        END IF;

        IF NOT EXISTS (
            SELECT 1 FROM pg_constraint WHERE conname = 'fk_books_user_id'
        ) THEN
            ALTER TABLE books
                ADD CONSTRAINT fk_books_user_id
                FOREIGN KEY (user_id) REFERENCES auth.users(id) ON DELETE CASCADE;
        END IF;

        IF NOT EXISTS (
            SELECT 1 FROM pg_constraint WHERE conname = 'fk_jobs_user_id'
        ) THEN
            ALTER TABLE jobs
                ADD CONSTRAINT fk_jobs_user_id
                FOREIGN KEY (user_id) REFERENCES auth.users(id) ON DELETE CASCADE;
        END IF;
    END IF;
END;
$$;

-- Supabase-only: publish live progress tables to supabase_realtime
DO $$
DECLARE
    tbl TEXT;
BEGIN
    IF EXISTS (
        SELECT 1 FROM pg_publication WHERE pubname = 'supabase_realtime'
    ) THEN
        FOREACH tbl IN ARRAY ARRAY['books', 'chapters', 'voices'] LOOP
            BEGIN
                EXECUTE format('ALTER PUBLICATION supabase_realtime ADD TABLE %I', tbl);
            EXCEPTION
                WHEN duplicate_object THEN
                    NULL;
            END;
        END LOOP;
    END IF;
END;
$$;
