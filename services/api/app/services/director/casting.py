"""Auto-casting engine matching Character Bios to Tab 1 Voice Profiles (T2.5)."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Any, Protocol

from pydantic import BaseModel


class CastableCharacter(Protocol):
    id: uuid.UUID
    canonical_name: str
    is_narrator: bool
    line_count: int
    vocal_traits_json: dict[str, Any]
    voice_design_prompt: str | None


class CastableVoice(Protocol):
    id: uuid.UUID
    name: str
    model_type: str
    profile_json: dict[str, Any]


class CastAssignment(BaseModel):
    """Voice assignment with human-readable match explanation."""

    character_id: uuid.UUID
    canonical_name: str
    assigned_voice_id: uuid.UUID | None = None
    voice_design_prompt: str | None = None
    match_reason: str


MINOR_LINE_THRESHOLD = 3


def extract_co_occurring_pairs(
    chapter_character_sequences: Sequence[Sequence[uuid.UUID]],
    window: int = 8,
) -> set[frozenset[uuid.UUID]]:
    """Return unordered pairs of characters appearing within `window` lines of each other."""
    pairs: set[frozenset[uuid.UUID]] = set()
    for seq in chapter_character_sequences:
        n = len(seq)
        for i in range(n):
            end = min(n, i + window)
            c1 = seq[i]
            for j in range(i + 1, end):
                c2 = seq[j]
                if c1 != c2:
                    pairs.add(frozenset((c1, c2)))
    return pairs


def _score_voice(
    character: CastableCharacter,
    voice: CastableVoice,
    *,
    primary_lang: str,
    narrator_voice_id: uuid.UUID | None,
    conflicting_voice_ids: set[uuid.UUID],
    global_usage_count: int,
) -> tuple[float, list[str]]:
    profile = voice.profile_json or {}
    traits = character.vocal_traits_json or {}
    score = 0.0
    reasons: list[str] = []

    langs = profile.get("languages_detected") or []
    if primary_lang in langs:
        score += 40.0
        reasons.append(f"native/fluent in {primary_lang}")
    elif primary_lang == "yue" and "zh" in langs:
        score += 12.0
        reasons.append("Chinese-compatible fallback")
    else:
        score -= 20.0

    desired_gender = str(traits.get("gender") or "").lower()
    voice_gender = str(profile.get("gender") or "").lower()
    if desired_gender in {"male", "female"} and desired_gender == voice_gender:
        score += 25.0
        reasons.append(f"{voice_gender} register match")
    elif desired_gender in {"male", "female"} and voice_gender in {"male", "female"}:
        score -= 20.0

    desired_age = str(traits.get("age_group") or "").lower()
    voice_age = str(profile.get("age_group") or "").lower()
    if desired_age and desired_age == voice_age:
        score += 15.0
        reasons.append(f"{voice_age} tone")

    char_tags = {str(t).lower() for t in (traits.get("timbre_tags") or [])}
    voice_tags = {str(t).lower() for t in (profile.get("timbre_tags") or [])}
    overlap = sorted(char_tags & voice_tags)
    if overlap:
        score += min(15.0, 5.0 * len(overlap))
        reasons.append(f"timbre match ({', '.join(overlap[:2])})")

    if voice.model_type == "lora_voxcpm2":
        score += 8.0
        reasons.append("LoRA-trained VoxCPM 2 quality")

    if character.is_narrator:
        delivery = str(profile.get("delivery_style") or "").lower()
        if any(tok in delivery for tok in ("narrat", "documentary", "editorial", "storyteller")):
            score += 10.0
            reasons.append("suited for narration")
    else:
        if narrator_voice_id is not None and voice.id == narrator_voice_id:
            score -= 60.0
        if voice.id in conflicting_voice_ids:
            score -= 100.0
        score -= 12.0 * global_usage_count

    return score, reasons


def _design_prompt_for(character: CastableCharacter) -> str:
    existing = getattr(character, "voice_design_prompt", None)
    if isinstance(existing, str) and existing.strip():
        return existing.strip()
    traits = character.vocal_traits_json or {}
    gender = str(traits.get("gender") or "neutral")
    age = str(traits.get("age_group") or "adult")
    tags = ", ".join(str(t) for t in (traits.get("timbre_tags") or [])[:3]) or "distinct"
    return f"({age} {gender} voice, {tags} timbre, natural cadence)"


def auto_cast_book(
    characters: Sequence[CastableCharacter],
    voices: Sequence[CastableVoice],
    *,
    primary_lang: str = "en",
    co_occurring_pairs: set[frozenset[uuid.UUID]] | None = None,
) -> list[CastAssignment]:
    """Assign Tab 1 voices, falling back to Voice Design for remaining minor characters."""
    if not characters:
        return []

    pairs = co_occurring_pairs or set()
    ordered_chars = sorted(
        characters,
        key=lambda c: (not c.is_narrator, -c.line_count, c.canonical_name),
    )

    assigned_by_char: dict[uuid.UUID, uuid.UUID] = {}
    usage_counts: dict[uuid.UUID, int] = {v.id: 0 for v in voices}
    narrator_voice_id: uuid.UUID | None = None
    assignments: list[CastAssignment] = []
    exhausted = not voices

    for char in ordered_chars:
        if exhausted:
            prompt = _design_prompt_for(char)
            assignments.append(
                CastAssignment(
                    character_id=char.id,
                    canonical_name=char.canonical_name,
                    assigned_voice_id=None,
                    voice_design_prompt=prompt,
                    match_reason="Auto Voice Design: Tab 1 voices exhausted.",
                )
            )
            continue

        conflicting_voice_ids: set[uuid.UUID] = set()
        for other_char_id, other_voice_id in assigned_by_char.items():
            if frozenset((char.id, other_char_id)) in pairs:
                conflicting_voice_ids.add(other_voice_id)

        # When all remaining voices conflict with co-occurring leads, use Voice Design
        # for low-line-count minor characters.
        unused_nonconflicting = [
            v for v in voices if usage_counts[v.id] == 0 and v.id not in conflicting_voice_ids
        ]
        if (
            not char.is_narrator
            and char.line_count <= MINOR_LINE_THRESHOLD
            and not unused_nonconflicting
            and assigned_by_char
        ):
            prompt = _design_prompt_for(char)
            assignments.append(
                CastAssignment(
                    character_id=char.id,
                    canonical_name=char.canonical_name,
                    assigned_voice_id=None,
                    voice_design_prompt=prompt,
                    match_reason="Auto Voice Design: minor character; Tab 1 voices reserved.",
                )
            )
            continue

        best_voice: CastableVoice | None = None
        best_score = float("-inf")
        best_reasons: list[str] = []

        for voice in voices:
            score, reasons = _score_voice(
                char,
                voice,
                primary_lang=primary_lang,
                narrator_voice_id=narrator_voice_id,
                conflicting_voice_ids=conflicting_voice_ids,
                global_usage_count=usage_counts[voice.id],
            )
            if score > best_score:
                best_score = score
                best_voice = voice
                best_reasons = reasons

        assert best_voice is not None
        assigned_by_char[char.id] = best_voice.id
        usage_counts[best_voice.id] += 1
        if char.is_narrator:
            narrator_voice_id = best_voice.id

        if best_reasons:
            reason_text = f"Matched {best_voice.name}: " + ", ".join(best_reasons) + "."
        else:
            reason_text = f"Best available voice in library ({best_voice.name})."

        assignments.append(
            CastAssignment(
                character_id=char.id,
                canonical_name=char.canonical_name,
                assigned_voice_id=best_voice.id,
                match_reason=reason_text,
            )
        )

        if all(count > 0 for count in usage_counts.values()) and not char.is_narrator:
            # Subsequent leftover minors fall back to Voice Design
            remaining = [
                c for c in ordered_chars if c.id not in assigned_by_char and c.id != char.id
            ]
            if remaining and min(c.line_count for c in remaining) <= MINOR_LINE_THRESHOLD:
                exhausted = True

    return assignments
