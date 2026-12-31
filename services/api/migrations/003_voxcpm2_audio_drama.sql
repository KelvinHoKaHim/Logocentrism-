-- Audiobook Studio v2 — VoxCPM 2 + Audio Drama schema (additive; does not delete R2 assets)
-- Safe to apply on a database created by 001_initial_schema.sql + 002_seed_starter_voices.sql.
-- Postgres auto-names inline CHECKs (e.g. voices_model_type_check); drop those as well as ck_*.

-- Voices: LoRA / Voice Design columns (keep historical gpt/sovits keys unused)
ALTER TABLE voices ADD COLUMN IF NOT EXISTS ref_wav_r2_key TEXT NULL;
ALTER TABLE voices ADD COLUMN IF NOT EXISTS lora_r2_key TEXT NULL;
ALTER TABLE voices ADD COLUMN IF NOT EXISTS lora_version INTEGER NOT NULL DEFAULT 0;
ALTER TABLE voices ADD COLUMN IF NOT EXISTS voice_design_prompt TEXT NULL;

DO $$
DECLARE
    rec RECORD;
BEGIN
    FOR rec IN
        SELECT c.conname
        FROM pg_constraint c
        JOIN pg_class t ON t.oid = c.conrelid
        JOIN pg_namespace n ON n.oid = t.relnamespace
        WHERE n.nspname = 'public'
          AND t.relname = 'voices'
          AND c.contype = 'c'
          AND (
              c.conname IN ('ck_voices_model_type', 'voices_model_type_check')
              OR pg_get_constraintdef(c.oid) ILIKE '%model_type%'
          )
    LOOP
        EXECUTE format('ALTER TABLE voices DROP CONSTRAINT IF EXISTS %I', rec.conname);
    END LOOP;
END $$;

ALTER TABLE voices ADD CONSTRAINT ck_voices_model_type
    CHECK (model_type IN (
        'zero_shot',
        'lora_voxcpm2',
        'voice_design',
        'doubao_preset',
        'finetuned_v2pro'
    ));

-- Point starters at live emotion WAVs for clone/reference. Do not invent missing LoRA adapters.
UPDATE voices
SET
    ref_wav_r2_key = COALESCE(
        ref_wav_r2_key,
        'voices/' || id::text || '/emotions/neutral.wav'
    )
WHERE is_starter IS TRUE;

-- Books: soundscape + engine + Cantonese register rename
ALTER TABLE books ADD COLUMN IF NOT EXISTS soundscape_mode TEXT NOT NULL DEFAULT 'clean';
ALTER TABLE books ADD COLUMN IF NOT EXISTS tts_engine TEXT NOT NULL DEFAULT 'voxcpm2';

ALTER TABLE books DROP CONSTRAINT IF EXISTS ck_books_soundscape_mode;
ALTER TABLE books ADD CONSTRAINT ck_books_soundscape_mode
    CHECK (soundscape_mode IN ('clean', 'audio_drama'));

ALTER TABLE books DROP CONSTRAINT IF EXISTS ck_books_tts_engine;
ALTER TABLE books ADD CONSTRAINT ck_books_tts_engine
    CHECK (tts_engine IN ('voxcpm2', 'doubao_pro'));

DO $$
DECLARE
    rec RECORD;
BEGIN
    FOR rec IN
        SELECT c.conname
        FROM pg_constraint c
        JOIN pg_class t ON t.oid = c.conrelid
        JOIN pg_namespace n ON n.oid = t.relnamespace
        WHERE n.nspname = 'public'
          AND t.relname = 'books'
          AND c.contype = 'c'
          AND (
              c.conname IN ('ck_books_cantonese_register', 'books_cantonese_register_check')
              OR pg_get_constraintdef(c.oid) ILIKE '%cantonese_register%'
          )
    LOOP
        EXECUTE format('ALTER TABLE books DROP CONSTRAINT IF EXISTS %I', rec.conname);
    END LOOP;
END $$;

UPDATE books
SET cantonese_register = 'adapted_yue'
WHERE cantonese_register = 'colloquial_dialogue_yue';

ALTER TABLE books ADD CONSTRAINT ck_books_cantonese_register
    CHECK (
        cantonese_register IS NULL
        OR cantonese_register IN ('adapted_yue', 'literary_yue')
    );

-- Chapters: optional BGM stem
ALTER TABLE chapters ADD COLUMN IF NOT EXISTS bgm_stem_r2_key TEXT NULL;

-- Characters: Voice Design prompt
ALTER TABLE characters ADD COLUMN IF NOT EXISTS voice_design_prompt TEXT NULL;

-- Script lines: style_prompt + soundscape (keep emotion_slot/speed_factor if present)
ALTER TABLE script_lines ADD COLUMN IF NOT EXISTS style_prompt TEXT NOT NULL DEFAULT '(calm, measured, natural)';
ALTER TABLE script_lines ADD COLUMN IF NOT EXISTS scene_bgm_mood TEXT NULL;
ALTER TABLE script_lines ADD COLUMN IF NOT EXISTS scene_ambience TEXT NULL;
ALTER TABLE script_lines ADD COLUMN IF NOT EXISTS sfx_cue_json JSONB NULL;

DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'public'
          AND table_name = 'script_lines'
          AND column_name = 'emotion_slot'
    ) THEN
        UPDATE script_lines
        SET style_prompt = CASE
            WHEN emotion_slot = 'warm' THEN '(warm, intimate, gentle)'
            WHEN emotion_slot = 'tense' THEN '(tense, restrained, slightly faster)'
            WHEN emotion_slot = 'sad' THEN '(sad, low, measured)'
            WHEN emotion_slot = 'excited' THEN '(excited, bright, quicker cadence)'
            ELSE '(calm, measured, natural)'
        END
        WHERE style_prompt = '(calm, measured, natural)';
    END IF;
END $$;

-- Jobs: LoRA training type (keep legacy voice_train rows valid)
DO $$
DECLARE
    rec RECORD;
BEGIN
    FOR rec IN
        SELECT c.conname
        FROM pg_constraint c
        JOIN pg_class t ON t.oid = c.conrelid
        JOIN pg_namespace n ON n.oid = t.relnamespace
        WHERE n.nspname = 'public'
          AND t.relname = 'jobs'
          AND c.contype = 'c'
          AND (
              c.conname IN ('ck_jobs_job_type', 'jobs_job_type_check')
              OR pg_get_constraintdef(c.oid) ILIKE '%job_type%'
          )
    LOOP
        EXECUTE format('ALTER TABLE jobs DROP CONSTRAINT IF EXISTS %I', rec.conname);
    END LOOP;
END $$;

ALTER TABLE jobs ADD CONSTRAINT ck_jobs_job_type
    CHECK (
        job_type IN (
            'voice_tag',
            'voice_lora_train',
            'voice_train',
            'book_direct',
            'chapter_render',
            'line_regen',
            'm4b_export'
        )
    );

-- Sound Vault catalog
CREATE TABLE IF NOT EXISTS sound_vault_assets (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    asset_type TEXT NOT NULL CHECK (asset_type IN ('bgm', 'ambience', 'sfx')),
    canonical_tag TEXT NOT NULL,
    mood_or_category TEXT NOT NULL,
    r2_wav_key TEXT NOT NULL,
    duration_ms INTEGER NOT NULL DEFAULT 1000 CHECK (duration_ms > 0),
    is_generated BOOLEAN NOT NULL DEFAULT FALSE,
    tags TEXT[] NOT NULL DEFAULT '{}'::text[],
    CONSTRAINT uq_sound_vault_type_tag UNIQUE (asset_type, canonical_tag)
);

CREATE INDEX IF NOT EXISTS idx_sound_vault_assets_type_tag
    ON sound_vault_assets (asset_type, canonical_tag);

INSERT INTO sound_vault_assets (
    id, asset_type, canonical_tag, mood_or_category, r2_wav_key, duration_ms, is_generated, tags
)
VALUES
    ('00000000-0000-4000-8000-00000000b001', 'bgm', 'noir_tension', 'tension',
     'sound_vault/bgm/noir_tension.wav', 32000, FALSE, ARRAY['noir', 'drama']),
    ('00000000-0000-4000-8000-00000000b002', 'bgm', 'calm_reflection', 'calm',
     'sound_vault/bgm/calm_reflection.wav', 32000, FALSE, ARRAY['calm', 'narration']),
    ('00000000-0000-4000-8000-00000000b003', 'bgm', 'warm_intimate', 'warm',
     'sound_vault/bgm/warm_intimate.wav', 28000, FALSE, ARRAY['warm', 'romance']),
    ('00000000-0000-4000-8000-00000000a001', 'ambience', 'rain_on_window', 'rain',
     'sound_vault/ambience/rain_on_window.wav', 30000, FALSE, ARRAY['rain', 'interior']),
    ('00000000-0000-4000-8000-00000000a002', 'ambience', 'harbor_night', 'waterfront',
     'sound_vault/ambience/harbor_night.wav', 30000, FALSE, ARRAY['harbor', 'night']),
    ('00000000-0000-4000-8000-00000000a003', 'ambience', 'cafe_interior', 'urban',
     'sound_vault/ambience/cafe_interior.wav', 30000, FALSE, ARRAY['cafe', 'crowd']),
    ('00000000-0000-4000-8000-00000000f001', 'sfx', 'heavy wooden door creaking open', 'foley',
     'sound_vault/sfx/heavy_wooden_door_creaking_open.wav', 1800, FALSE, ARRAY['door', 'creak']),
    ('00000000-0000-4000-8000-00000000f002', 'sfx', 'footsteps on wet pavement', 'foley',
     'sound_vault/sfx/footsteps_on_wet_pavement.wav', 1400, FALSE, ARRAY['footsteps', 'rain']),
    ('00000000-0000-4000-8000-00000000f003', 'sfx', 'distant thunder', 'weather',
     'sound_vault/sfx/distant_thunder.wav', 2200, FALSE, ARRAY['thunder', 'weather'])
ON CONFLICT (asset_type, canonical_tag) DO NOTHING;
