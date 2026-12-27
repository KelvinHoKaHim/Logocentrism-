"""Shared Pydantic schemas for Non-Fiction and Fiction Director pipelines (Section 7.2)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

EmotionSlot = Literal["neutral", "warm", "tense", "sad", "excited"]


class NonFictionDirectedLine(BaseModel):
    """Index-only directing directive for a non-fiction sentence (zero echoed prose)."""

    line_index: int = Field(ge=0)
    speaker: Literal["Narrator"] = "Narrator"
    emotion_slot: EmotionSlot = "neutral"
    speed_factor: float = Field(default=1.0, ge=0.85, le=1.15)
    pause_after_ms: int = Field(default=450, ge=200, le=1500)
    skip_footnote: bool = False
    spoken_text_override: None = None


class NonFictionChunkOutput(BaseModel):
    """Structured Qwen 4 Max response for a single non-fiction chunk."""

    section_thesis: str
    lines: list[NonFictionDirectedLine]


class SceneState(BaseModel):
    """Active scene state tracked across Fiction sliding windows."""

    location: str = "Unknown"
    pov_character: str = "Narrator"
    characters_present: list[str] = Field(default_factory=list)
    scene_tension: Literal["low", "medium", "high"] = "low"


class NewCharacterEntry(BaseModel):
    """Newly observed character discovered in a Fiction chunk."""

    canonical_name: str
    aliases: list[str] = Field(default_factory=list)
    traits_observed: str = ""


class FictionDirectedLine(BaseModel):
    """Index-only Fiction directing directive matching docs/APP_SPEC.md Section 7.2."""

    line_index: int = Field(ge=0)
    speaker: str
    emotion_slot: EmotionSlot = "neutral"
    speed_factor: float = Field(default=1.0, ge=0.85, le=1.15)
    pause_after_ms: int = Field(default=450, ge=200, le=1500)
    spoken_text_override: str | None = None


class FictionChunkOutput(BaseModel):
    """Structured Qwen 4 Max response per Fiction chunk (Section 7.2)."""

    scene_state: SceneState = Field(default_factory=SceneState)
    new_characters: list[NewCharacterEntry] = Field(default_factory=list)
    lines: list[FictionDirectedLine] = Field(default_factory=list)


class ReconciledCharacterSpec(BaseModel):
    """Canonical character produced by whole-book alias reconciliation."""

    canonical_name: str
    aliases: list[str] = Field(default_factory=list)
    is_narrator: bool = False
    bio_text: str = ""
    vocal_traits_json: dict[str, Any] = Field(default_factory=dict)
    line_count: int = 0


class WholeBookReconciliationOutput(BaseModel):
    """Whole-book alias reconciliation output (enable_thinking=True)."""

    characters: list[ReconciledCharacterSpec] = Field(default_factory=list)
    alias_to_canonical: dict[str, str] = Field(default_factory=dict)


class FictionBookDirectResult(BaseModel):
    """Complete Fiction directing output across all chapters."""

    chapter_lines: dict[int, list[FictionDirectedLine]]
    chapter_summaries: dict[int, str]
    characters: list[ReconciledCharacterSpec]
