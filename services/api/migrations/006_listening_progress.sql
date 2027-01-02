-- Per-user listening position for each chapter, plus the last place the user left off.
CREATE TABLE IF NOT EXISTS listening_progress (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL,
    book_id UUID NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    chapter_id UUID NOT NULL REFERENCES chapters(id) ON DELETE CASCADE,
    chapter_index INTEGER NOT NULL CHECK (chapter_index >= 0),
    position_ms INTEGER NOT NULL DEFAULT 0 CHECK (position_ms >= 0),
    furthest_ms INTEGER NOT NULL DEFAULT 0 CHECK (furthest_ms >= 0),
    duration_ms INTEGER NOT NULL DEFAULT 0 CHECK (duration_ms >= 0),
    completed BOOLEAN NOT NULL DEFAULT FALSE,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_listening_progress_user_chapter UNIQUE (user_id, chapter_id)
);

CREATE INDEX IF NOT EXISTS idx_listening_progress_user_updated
    ON listening_progress (user_id, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_listening_progress_user_book
    ON listening_progress (user_id, book_id);
