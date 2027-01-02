"""SQLAlchemy 2.0 ORM models matching docs/APP_SPEC.md Section 6.1."""

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, JSONBCompat, StringArray


def _utcnow() -> datetime:
    return datetime.now(UTC)


class Voice(Base):
    """Starter or user-created voice profile."""

    __tablename__ = "voices"
    __table_args__ = (
        CheckConstraint(
            "model_type IN ("
            "'zero_shot', 'lora_voxcpm2', 'voice_design', 'doubao_preset', 'finetuned_v2pro'"
            ")",
            name="ck_voices_model_type",
        ),
        CheckConstraint(
            "training_status IN ('ready', 'queued', 'training', 'failed')",
            name="ck_voices_training_status",
        ),
        Index("idx_voices_user_starter", "user_id", "is_starter"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    is_starter: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    model_type: Mapped[str] = mapped_column(Text, nullable=False)
    training_status: Mapped[str] = mapped_column(Text, nullable=False, default="ready")
    ref_wav_r2_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    lora_r2_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    lora_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    voice_design_prompt: Mapped[str | None] = mapped_column(Text, nullable=True)
    gpt_ckpt_r2_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    sovits_pth_r2_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    profile_json: Mapped[dict[str, Any]] = mapped_column(JSONBCompat, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )

    emotion_clips: Mapped[list["VoiceEmotionClip"]] = relationship(
        back_populates="voice",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    assigned_characters: Mapped[list["Character"]] = relationship(
        back_populates="assigned_voice",
        passive_deletes=True,
    )


class VoiceEmotionClip(Base):
    """Reference WAV clip belonging to a voice's 5-slot emotion bank (live GPT-SoVITS)."""

    __tablename__ = "voice_emotion_clips"
    __table_args__ = (
        UniqueConstraint("voice_id", "slot", name="uq_voice_emotion_clips_voice_slot"),
        CheckConstraint(
            "slot IN ('neutral', 'warm', 'tense', 'sad', 'excited')",
            name="ck_voice_emotion_clips_slot",
        ),
        CheckConstraint(
            "ref_lang IN ('en', 'zh', 'yue')",
            name="ck_voice_emotion_clips_ref_lang",
        ),
        CheckConstraint("duration_ms > 0", name="ck_voice_emotion_clips_duration_ms"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    voice_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("voices.id", ondelete="CASCADE"), nullable=False
    )
    slot: Mapped[str] = mapped_column(Text, nullable=False)
    r2_wav_key: Mapped[str] = mapped_column(Text, nullable=False)
    ref_text: Mapped[str] = mapped_column(Text, nullable=False)
    ref_lang: Mapped[str] = mapped_column(Text, nullable=False)
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False)

    voice: Mapped["Voice"] = relationship(back_populates="emotion_clips")


class Book(Base):
    """Imported PDF or EPUB audiobook project."""

    __tablename__ = "books"
    __table_args__ = (
        CheckConstraint("source_format IN ('pdf', 'epub')", name="ck_books_source_format"),
        CheckConstraint("mode IN ('fiction', 'nonfiction')", name="ck_books_mode"),
        CheckConstraint(
            "soundscape_mode IN ('clean', 'audio_drama')",
            name="ck_books_soundscape_mode",
        ),
        CheckConstraint("tts_engine IN ('voxcpm2', 'doubao_pro')", name="ck_books_tts_engine"),
        CheckConstraint("primary_lang IN ('en', 'zh', 'yue')", name="ck_books_primary_lang"),
        CheckConstraint(
            "cantonese_register IS NULL OR "
            "cantonese_register IN ('adapted_yue', 'literary_yue')",
            name="ck_books_cantonese_register",
        ),
        CheckConstraint(
            "status IN ("
            "'uploaded', 'parsing', 'directing', 'awaiting_cast_review', "
            "'rendering', 'ready', 'failed'"
            ")",
            name="ck_books_status",
        ),
        Index("idx_books_user_created", "user_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    author: Mapped[str | None] = mapped_column(Text, nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    description_source: Mapped[str | None] = mapped_column(Text, nullable=True)
    cover_r2_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_r2_key: Mapped[str] = mapped_column(Text, nullable=False)
    source_format: Mapped[str] = mapped_column(Text, nullable=False)
    mode: Mapped[str] = mapped_column(Text, nullable=False)
    soundscape_mode: Mapped[str] = mapped_column(Text, nullable=False, default="clean")
    tts_engine: Mapped[str] = mapped_column(Text, nullable=False, default="voxcpm2")
    primary_lang: Mapped[str] = mapped_column(Text, nullable=False)
    cantonese_register: Mapped[str | None] = mapped_column(
        Text, nullable=True, default="literary_yue"
    )
    settings_json: Mapped[dict[str, Any]] = mapped_column(JSONBCompat, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="uploaded")
    progress_json: Mapped[dict[str, Any]] = mapped_column(JSONBCompat, nullable=False, default=dict)
    m4b_r2_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )

    chapters: Mapped[list["Chapter"]] = relationship(
        back_populates="book",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    listening_progress: Mapped[list["ListeningProgress"]] = relationship(
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    characters: Mapped[list["Character"]] = relationship(
        back_populates="book",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    pronunciation_rules: Mapped[list["PronunciationRule"]] = relationship(
        back_populates="book",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class Chapter(Base):
    """Single ordered chapter belonging to a book."""

    __tablename__ = "chapters"
    __table_args__ = (
        CheckConstraint("chapter_index >= 0", name="ck_chapters_chapter_index"),
        CheckConstraint(
            "status IN ('pending', 'directed', 'rendering', 'ready', 'failed')",
            name="ck_chapters_status",
        ),
        CheckConstraint(
            "duration_ms IS NULL OR duration_ms >= 0",
            name="ck_chapters_duration_ms",
        ),
        Index("idx_chapters_book_chapter_index", "book_id", "chapter_index", unique=True),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    book_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("books.id", ondelete="CASCADE"), nullable=False
    )
    chapter_index: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    heading_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    rolling_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="pending")
    audio_r2_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    bgm_stem_r2_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    sync_json_r2_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)

    book: Mapped["Book"] = relationship(back_populates="chapters")
    script_lines: Mapped[list["ScriptLine"]] = relationship(
        back_populates="chapter",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    listening_progress: Mapped[list["ListeningProgress"]] = relationship(
        back_populates="chapter",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class ListeningProgress(Base):
    """Per-user last listening position and furthest read point for one chapter."""

    __tablename__ = "listening_progress"
    __table_args__ = (
        UniqueConstraint("user_id", "chapter_id", name="uq_listening_progress_user_chapter"),
        CheckConstraint("chapter_index >= 0", name="ck_listening_progress_chapter_index"),
        CheckConstraint("position_ms >= 0", name="ck_listening_progress_position_ms"),
        CheckConstraint("furthest_ms >= 0", name="ck_listening_progress_furthest_ms"),
        CheckConstraint("duration_ms >= 0", name="ck_listening_progress_duration_ms"),
        Index("idx_listening_progress_user_updated", "user_id", "updated_at"),
        Index("idx_listening_progress_user_book", "user_id", "book_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    book_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("books.id", ondelete="CASCADE"), nullable=False
    )
    chapter_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("chapters.id", ondelete="CASCADE"), nullable=False
    )
    chapter_index: Mapped[int] = mapped_column(Integer, nullable=False)
    position_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    furthest_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    completed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    chapter: Mapped["Chapter"] = relationship(back_populates="listening_progress")


class Character(Base):
    """Canonical character entry in a book's Character Bible."""

    __tablename__ = "characters"
    __table_args__ = (
        UniqueConstraint("book_id", "canonical_name", name="uq_characters_book_canonical_name"),
        CheckConstraint("line_count >= 0", name="ck_characters_line_count"),
        Index("idx_characters_book_id", "book_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    book_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("books.id", ondelete="CASCADE"), nullable=False
    )
    canonical_name: Mapped[str] = mapped_column(Text, nullable=False)
    aliases: Mapped[list[str]] = mapped_column(StringArray, nullable=False, default=list)
    line_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_narrator: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    bio_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    voice_design_prompt: Mapped[str | None] = mapped_column(Text, nullable=True)
    vocal_traits_json: Mapped[dict[str, Any]] = mapped_column(
        JSONBCompat, nullable=False, default=dict
    )
    assigned_voice_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("voices.id", ondelete="SET NULL"), nullable=True
    )
    match_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    book: Mapped["Book"] = relationship(back_populates="characters")
    assigned_voice: Mapped["Voice | None"] = relationship(back_populates="assigned_characters")
    script_lines: Mapped[list["ScriptLine"]] = relationship(
        back_populates="character",
        passive_deletes=True,
    )


class ScriptLine(Base):
    """Atomic pre-split sentence with directing metadata and sync timestamps."""

    __tablename__ = "script_lines"
    __table_args__ = (
        CheckConstraint("line_index >= 0", name="ck_script_lines_line_index"),
        CheckConstraint(
            "lang_hint IN ('en', 'zh', 'yue', 'mixed')",
            name="ck_script_lines_lang_hint",
        ),
        CheckConstraint(
            "emotion_slot IN ('neutral', 'warm', 'tense', 'sad', 'excited')",
            name="ck_script_lines_emotion_slot",
        ),
        CheckConstraint("speed_factor > 0", name="ck_script_lines_speed_factor"),
        CheckConstraint("pause_after_ms >= 0", name="ck_script_lines_pause_after_ms"),
        CheckConstraint("start_ms IS NULL OR start_ms >= 0", name="ck_script_lines_start_ms"),
        CheckConstraint(
            "end_ms IS NULL OR (start_ms IS NOT NULL AND end_ms >= start_ms)",
            name="ck_script_lines_end_ms",
        ),
        Index("idx_script_lines_chapter_line_index", "chapter_id", "line_index", unique=True),
        Index("idx_script_lines_clip_hash", "clip_hash"),
        Index("idx_script_lines_character_id", "character_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    chapter_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("chapters.id", ondelete="CASCADE"), nullable=False
    )
    line_index: Mapped[int] = mapped_column(Integer, nullable=False)
    display_text: Mapped[str] = mapped_column(Text, nullable=False)
    spoken_text: Mapped[str] = mapped_column(Text, nullable=False)
    lang_hint: Mapped[str] = mapped_column(Text, nullable=False, default="en")
    character_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("characters.id", ondelete="SET NULL"), nullable=True
    )
    style_prompt: Mapped[str] = mapped_column(
        Text, nullable=False, default="(calm, measured, natural)"
    )
    emotion_slot: Mapped[str] = mapped_column(Text, nullable=False, default="neutral")
    speed_factor: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    pause_after_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=400)
    scene_bgm_mood: Mapped[str | None] = mapped_column(Text, nullable=True)
    scene_ambience: Mapped[str | None] = mapped_column(Text, nullable=True)
    sfx_cue_json: Mapped[dict[str, Any] | None] = mapped_column(JSONBCompat, nullable=True)
    pronunciation_override: Mapped[str | None] = mapped_column(Text, nullable=True)
    clip_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    clip_r2_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    start_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    end_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)

    chapter: Mapped["Chapter"] = relationship(back_populates="script_lines")
    character: Mapped["Character | None"] = relationship(back_populates="script_lines")


class SoundVaultAsset(Base):
    """Curated BGM, ambience, or spot SFX clip in the Sound Vault."""

    __tablename__ = "sound_vault_assets"
    __table_args__ = (
        CheckConstraint(
            "asset_type IN ('bgm', 'ambience', 'sfx')",
            name="ck_sound_vault_assets_asset_type",
        ),
        UniqueConstraint("asset_type", "canonical_tag", name="uq_sound_vault_type_tag"),
        Index("idx_sound_vault_assets_type_tag", "asset_type", "canonical_tag"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    asset_type: Mapped[str] = mapped_column(Text, nullable=False)
    canonical_tag: Mapped[str] = mapped_column(Text, nullable=False)
    mood_or_category: Mapped[str] = mapped_column(Text, nullable=False)
    r2_wav_key: Mapped[str] = mapped_column(Text, nullable=False)
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=1000)
    is_generated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    tags: Mapped[list[str]] = mapped_column(StringArray, nullable=False, default=list)


class PronunciationRule(Base):
    """Per-book pronunciation override for polyphones and proper nouns."""

    __tablename__ = "pronunciation_rules"
    __table_args__ = (
        UniqueConstraint(
            "book_id",
            "source_term",
            "lang",
            name="uq_pronunciation_rules_book_term_lang",
        ),
        CheckConstraint(
            "lang IN ('en', 'zh', 'yue', 'mixed')",
            name="ck_pronunciation_rules_lang",
        ),
        Index("idx_pronunciation_rules_book_id", "book_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    book_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("books.id", ondelete="CASCADE"), nullable=False
    )
    source_term: Mapped[str] = mapped_column(Text, nullable=False)
    replacement_text: Mapped[str] = mapped_column(Text, nullable=False)
    lang: Mapped[str] = mapped_column(Text, nullable=False)

    book: Mapped["Book"] = relationship(back_populates="pronunciation_rules")


class Job(Base):
    """Tracked asynchronous pipeline job."""

    __tablename__ = "jobs"
    __table_args__ = (
        CheckConstraint(
            "job_type IN ("
            "'voice_tag', 'voice_lora_train', 'book_direct', "
            "'chapter_render', 'line_regen', 'm4b_export'"
            ")",
            name="ck_jobs_job_type",
        ),
        CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')",
            name="ck_jobs_status",
        ),
        Index("idx_jobs_target_type", "target_id", "job_type"),
        Index("idx_jobs_user_status", "user_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    job_type: Mapped[str] = mapped_column(Text, nullable=False)
    target_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="queued")
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )
