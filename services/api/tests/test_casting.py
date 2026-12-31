"""Tests for Auto-Casting Engine and scene-partner anti-duplication (T2.5)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from app.db.seed import STARTER_VOICES
from app.services.director.casting import auto_cast_book, extract_co_occurring_pairs


@dataclass
class _MockVoice:
    id: uuid.UUID
    name: str
    model_type: str
    profile_json: dict[str, Any]
    emotion_clips: list[Any] = field(default_factory=list)


@dataclass
class _MockCharacter:
    id: uuid.UUID
    canonical_name: str
    is_narrator: bool
    line_count: int
    vocal_traits_json: dict[str, Any]
    voice_design_prompt: str | None = None


def _starter_mock_voices() -> list[_MockVoice]:
    return [
        _MockVoice(
            id=entry["id"],
            name=entry["name"],
            model_type=entry["model_type"],
            profile_json=entry["profile_json"],
            emotion_clips=[],
        )
        for entry in STARTER_VOICES
    ]


def test_auto_cast_gives_distinct_voices_to_narrator_and_co_occurring_leads() -> None:
    voices = _starter_mock_voices()
    narrator = _MockCharacter(
        id=uuid.uuid4(),
        canonical_name="Narrator",
        is_narrator=True,
        line_count=40,
        vocal_traits_json={"delivery_style": "editorial"},
    )
    julian = _MockCharacter(
        id=uuid.uuid4(),
        canonical_name="Julian Vance",
        is_narrator=False,
        line_count=25,
        vocal_traits_json={
            "gender": "male",
            "age_group": "middle_aged",
            "timbre_tags": ["deep", "warm"],
        },
    )
    mei = _MockCharacter(
        id=uuid.uuid4(),
        canonical_name="Mei",
        is_narrator=False,
        line_count=20,
        vocal_traits_json={
            "gender": "female",
            "age_group": "young",
            "timbre_tags": ["clear", "warm"],
        },
    )

    pairs = extract_co_occurring_pairs([[narrator.id, julian.id, mei.id, julian.id]])
    assert frozenset((julian.id, mei.id)) in pairs

    assignments = auto_cast_book(
        [mei, julian, narrator],
        voices,
        primary_lang="yue",
        co_occurring_pairs=pairs,
    )
    by_name = {a.canonical_name: a for a in assignments}

    # Narrator, Julian, and Mei MUST receive 3 distinct voices
    chosen = {
        by_name["Narrator"].assigned_voice_id,
        by_name["Julian Vance"].assigned_voice_id,
        by_name["Mei"].assigned_voice_id,
    }
    assert len(chosen) == 3

    # Verify match reasons are non-empty and descriptive
    for assignment in assignments:
        assert assignment.match_reason.startswith("Matched ")
        assert len(assignment.match_reason) > 15

    # Verify language-appropriate gender selection for Mei (young HK female)
    mei_voice = next(v for v in voices if v.id == by_name["Mei"].assigned_voice_id)
    assert mei_voice.profile_json["gender"] == "female"
    assert "yue" in mei_voice.profile_json["languages_detected"]


def test_auto_cast_falls_back_to_voice_design_for_minors_when_tab1_exhausted() -> None:
    voices = _starter_mock_voices()
    extras = [
        _MockCharacter(
            id=uuid.uuid4(),
            canonical_name=f"Walk-on {i}",
            is_narrator=False,
            line_count=1,
            vocal_traits_json={"gender": "male" if i % 2 else "female", "age_group": "young"},
            voice_design_prompt="(young street vendor, bright nasal timbre)",
        )
        for i in range(8)
    ]
    narrator = _MockCharacter(
        id=uuid.uuid4(),
        canonical_name="Narrator",
        is_narrator=True,
        line_count=40,
        vocal_traits_json={"delivery_style": "editorial"},
    )
    assignments = auto_cast_book([narrator, *extras], voices[:2], primary_lang="en")
    designed = [a for a in assignments if a.assigned_voice_id is None]
    assert designed
    assert all(a.voice_design_prompt for a in designed)
    assert any("Voice Design" in a.match_reason for a in designed)
