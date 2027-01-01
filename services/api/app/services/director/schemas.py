"""Shared Pydantic schemas for Non-Fiction and Fiction Director pipelines (Section 7.2)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator
from pydantic.json_schema import SkipJsonSchema

SfxTiming = Literal["before", "after", "under"]
SFX_MAX_PER_50_LINES = 4


class SfxCue(BaseModel):
    """Budgeted spot SFX cue attached to a fiction line."""

    sound: str
    timing: SfxTiming = "after"
    intensity: Literal["subtle", "medium", "strong"] = "subtle"


class NonFictionDirectedLine(BaseModel):
    """Index-only directing directive for a non-fiction sentence (zero echoed prose)."""

    line_index: int = Field(ge=0)
    speaker: Literal["Narrator"] = "Narrator"
    style_prompt: str = "(calm, measured, slight emphasis on key concept)"
    pause_after_ms: int = Field(default=450, ge=200, le=1500)
    skip_footnote: bool = False
    spoken_text_override: str | None = None
    sfx_cue: None = None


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
    bgm_mood: str | None = None
    ambience: str | None = None


class NewCharacterEntry(BaseModel):
    """Newly observed character discovered in a Fiction chunk."""

    canonical_name: str
    aliases: list[str] = Field(default_factory=list)
    traits_observed: str = ""
    voice_design_prompt: str = ""


class FictionDirectedLine(BaseModel):
    """Index-only Fiction directing directive matching docs/APP_SPEC.md Section 7.2."""

    line_index: int = Field(ge=0)
    speaker: str
    style_prompt: str = "(calm, atmospheric, measured pace)"
    pause_after_ms: int = Field(default=450, ge=200, le=1500)
    sfx_cue: SfxCue | None = None
    spoken_text_override: str | None = None
    # Copied from chunk scene_state after directing; omitted from the LLM JSON schema.
    scene_bgm_mood: SkipJsonSchema[str | None] = None
    scene_ambience: SkipJsonSchema[str | None] = None

    @field_validator("style_prompt")
    @classmethod
    def _ensure_parenthetical(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped.startswith("("):
            stripped = f"({stripped})"
        return stripped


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
    voice_design_prompt: str = ""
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


def enforce_sfx_budget(
    lines: list[FictionDirectedLine],
    *,
    max_per_50: int = SFX_MAX_PER_50_LINES,
) -> list[FictionDirectedLine]:
    """Hard-cap Spot SFX cues at 2–4 per 50 lines (keeps earliest cues in each window)."""
    if not lines:
        return lines
    window = 50
    kept: list[FictionDirectedLine] = []
    for i, line in enumerate(lines):
        if line.sfx_cue is None:
            kept.append(line)
            continue
        window_start = max(0, i - window + 1)
        prior_cues = sum(1 for item in kept[window_start:] if item.sfx_cue is not None)
        if prior_cues >= max_per_50:
            kept.append(line.model_copy(update={"sfx_cue": None}))
        else:
            kept.append(line)
    return kept
