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
        # Mandarin clones pull VoxCPM toward Mandarin even with a Cantonese style lock.
        score -= 35.0
        reasons.append("Mandarin voice rejected for Cantonese book")
    else:
        score -= 40.0
        if primary_lang == "yue":
            reasons.append("non-Cantonese voice rejected")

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


def _voice_speaks_yue(voice: CastableVoice) -> bool:
    langs = (voice.profile_json or {}).get("languages_detected") or []
    return "yue" in {str(item).lower() for item in langs}


def _design_prompt_for(character: CastableCharacter, *, primary_lang: str = "en") -> str:
    existing = getattr(character, "voice_design_prompt", None)
    if isinstance(existing, str) and existing.strip():
        prompt = existing.strip()
        if primary_lang == "yue" and "广东话" not in prompt and "廣東話" not in prompt:
            inner = prompt[1:-1] if prompt.startswith("(") and prompt.endswith(")") else prompt
            return f"(广东话, {inner})"
        return prompt
    traits = character.vocal_traits_json or {}
    gender = str(traits.get("gender") or "neutral")
    age = str(traits.get("age_group") or "adult")
    tags = ", ".join(str(t) for t in (traits.get("timbre_tags") or [])[:3]) or "distinct"
    dialect = "广东话, " if primary_lang == "yue" else ""
    return f"({dialect}{age} {gender} voice, {tags} timbre, natural cadence)"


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
            prompt = _design_prompt_for(char, primary_lang=primary_lang)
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
        pool = [v for v in voices if primary_lang != "yue" or _voice_speaks_yue(v)]
        unused_nonconflicting = [
            v for v in pool if usage_counts[v.id] == 0 and v.id not in conflicting_voice_ids
        ]
        yue_pool_exhausted = (
            primary_lang == "yue" and not unused_nonconflicting and bool(assigned_by_char)
        )
        minor_reserved = (
            not char.is_narrator
            and char.line_count <= MINOR_LINE_THRESHOLD
            and not unused_nonconflicting
            and assigned_by_char
        )
        if yue_pool_exhausted or minor_reserved:
            prompt = _design_prompt_for(char, primary_lang=primary_lang)
            reason = (
                "Auto Voice Design: no unused Cantonese Tab 1 voice left for this scene."
                if yue_pool_exhausted
                else "Auto Voice Design: minor character; Tab 1 voices reserved."
            )
            assignments.append(
                CastAssignment(
                    character_id=char.id,
                    canonical_name=char.canonical_name,
                    assigned_voice_id=None,
                    voice_design_prompt=prompt,
                    match_reason=reason,
                )
            )
            continue

        best_voice: CastableVoice | None = None
        best_score = float("-inf")
        best_reasons: list[str] = []

        candidate_voices = list(voices)
        if primary_lang == "yue":
            yue_voices = [v for v in voices if _voice_speaks_yue(v)]
            if yue_voices:
                candidate_voices = yue_voices

        for voice in candidate_voices:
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

        if best_voice is None or (
            primary_lang == "yue"
            and "yue"
            not in {
                str(x).lower()
                for x in (best_voice.profile_json or {}).get("languages_detected") or []
            }
        ):
            prompt = _design_prompt_for(char, primary_lang=primary_lang)
            assignments.append(
                CastAssignment(
                    character_id=char.id,
                    canonical_name=char.canonical_name,
                    assigned_voice_id=None,
                    voice_design_prompt=prompt,
                    match_reason="Auto Voice Design: no Cantonese Tab 1 voice available.",
                )
            )
            continue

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

        counted_ids = [v.id for v in voices if primary_lang != "yue" or _voice_speaks_yue(v)]
        if (
            counted_ids
            and all(usage_counts[vid] > 0 for vid in counted_ids)
            and not char.is_narrator
        ):
            # Subsequent leftover minors fall back to Voice Design
            remaining = [
                c for c in ordered_chars if c.id not in assigned_by_char and c.id != char.id
            ]
            if remaining and min(c.line_count for c in remaining) <= MINOR_LINE_THRESHOLD:
                exhausted = True

    return assignments
