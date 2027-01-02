"""Tests for Fiction Director sliding window, alias merge, and Cantonese register (T2.4)."""

from __future__ import annotations

import json
import re
from typing import Any

import httpx

from app.services.director.fiction import direct_fiction_book
from app.services.qwen_client import QwenClient
from app.services.splitter import PreSplitLine, split_chapter_into_lines


async def test_fiction_director_qwen_overlap_thinking_flags_and_alias_merge() -> None:
    # 14 lines in chapter 0 -> splits across chunk_size=12 with overlap across boundary
    ch0_lines = [
        PreSplitLine(
            line_index=i,
            display_text=f'"Turn {i}!"' if i % 2 == 1 else f"Narration beat {i}.",
            spoken_text=f'"Turn {i}!"' if i % 2 == 1 else f"Narration beat {i}.",
            lang_hint="en",
        )
        for i in range(14)
    ]
    ch1_lines = [
        PreSplitLine(
            line_index=0,
            display_text="Julian Vance stepped into the harbor light.",
            spoken_text="Julian Vance stepped into the harbor light.",
            lang_hint="en",
        ),
        PreSplitLine(
            line_index=1,
            display_text='"I am ready now."',
            spoken_text='"I am ready now."',
            lang_hint="en",
        ),
    ]

    captured_calls: list[dict[str, Any]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        captured_calls.append(body)
        idx = len(captured_calls)

        if idx == 1:
            payload = {
                "scene_state": {
                    "location": "Kowloon Pier",
                    "pov_character": "Mei",
                    "characters_present": ["the stranger", "Mei"],
                    "scene_tension": "high",
                    "bgm_mood": "noir_tension",
                    "ambience": "rain_on_window",
                },
                "new_characters": [
                    {
                        "canonical_name": "the stranger",
                        "aliases": [],
                        "traits_observed": "Guarded, low voice",
                    },
                    {
                        "canonical_name": "Mei",
                        "aliases": [],
                        "traits_observed": "Sharp, observant",
                    },
                ],
                "lines": [
                    {
                        "line_index": i,
                        "speaker": (
                            "Narrator"
                            if i % 2 == 0
                            else ("the stranger" if ((i // 2) % 2 == 0) else "Mei")
                        ),
                        "style_prompt": (
                            "(tense, restrained)" if i % 2 == 1 else "(calm, atmospheric)"
                        ),
                        "sfx_cue": None,
                        "pause_after_ms": 500,
                        "spoken_text_override": None,
                    }
                    for i in range(12)
                ],
            }
        elif idx == 2:
            payload = {
                "scene_state": {
                    "location": "Kowloon Pier",
                    "pov_character": "Mei",
                    "characters_present": ["the stranger", "Mei"],
                    "scene_tension": "high",
                    "bgm_mood": "noir_tension",
                    "ambience": "rain_on_window",
                },
                "new_characters": [],
                "lines": [
                    {
                        "line_index": 12,
                        "speaker": "Narrator",
                        "style_prompt": "(calm, atmospheric, measured pace)",
                        "sfx_cue": None,
                        "pause_after_ms": 400,
                        "spoken_text_override": None,
                    },
                    {
                        "line_index": 13,
                        "speaker": "the stranger",
                        "style_prompt": "(tense, restrained, slightly faster)",
                        "sfx_cue": {
                            "sound": "heavy wooden door creaking open",
                            "timing": "after",
                            "intensity": "subtle",
                        },
                        "pause_after_ms": 600,
                        "spoken_text_override": None,
                    },
                ],
            }
        elif idx == 3:
            payload = {
                "scene_state": {
                    "location": "Harbor",
                    "pov_character": "Julian Vance",
                    "characters_present": ["Julian Vance", "Mei"],
                    "scene_tension": "medium",
                    "bgm_mood": "calm_reflection",
                    "ambience": "harbor_night",
                },
                "new_characters": [
                    {
                        "canonical_name": "Julian Vance",
                        "aliases": ["the stranger"],
                        "traits_observed": "Mid-40s, weary, guarded",
                    }
                ],
                "lines": [
                    {
                        "line_index": 0,
                        "speaker": "Narrator",
                        "style_prompt": "(calm, atmospheric, measured pace)",
                        "sfx_cue": None,
                        "pause_after_ms": 450,
                        "spoken_text_override": None,
                    },
                    {
                        "line_index": 1,
                        "speaker": "Julian Vance",
                        "style_prompt": "(warm, intimate, gentle)",
                        "sfx_cue": None,
                        "pause_after_ms": 600,
                        "spoken_text_override": None,
                    },
                ],
            }
        else:
            # Whole-book alias reconciliation pass (enable_thinking=True)
            payload = {
                "characters": [
                    {
                        "canonical_name": "Narrator",
                        "aliases": [],
                        "is_narrator": True,
                        "bio_text": "Omniscient narrator.",
                        "vocal_traits_json": {"delivery_style": "measured"},
                    },
                    {
                        "canonical_name": "Julian Vance",
                        "aliases": ["the stranger"],
                        "is_narrator": False,
                        "bio_text": "Mid-40s weary harbor investigator.",
                        "vocal_traits_json": {"gender": "male", "age_group": "middle_aged"},
                    },
                    {
                        "canonical_name": "Mei",
                        "aliases": [],
                        "is_narrator": False,
                        "bio_text": "Alert local journalist.",
                        "vocal_traits_json": {"gender": "female", "age_group": "young"},
                    },
                ],
                "alias_to_canonical": {"the stranger": "Julian Vance"},
            }

        return httpx.Response(
            200,
            json={
                "id": f"fic-{idx}",
                "object": "chat.completion",
                "created": 1735000000,
                "model": "qwen4-max",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": json.dumps(payload)},
                        "finish_reason": "stop",
                    }
                ],
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http_client:
        client = QwenClient(api_key="test-key", http_client=http_client)
        result = await direct_fiction_book(
            [
                (0, "Chapter 1", ch0_lines),
                (1, "Chapter 2", ch1_lines),
            ],
            qwen_client=client,
            llm_mode="qwen",
            chunk_size=12,
            overlap_size=12,
        )

    # First 3 calls (chunks) MUST disable thinking; final reconciliation MUST enable thinking
    assert [bool(c["enable_thinking"]) for c in captured_calls] == [False, False, False, True]
    chunk_prefix = captured_calls[0]["messages"][0]["content"][0]["text"]
    assert "SOUND VAULT BGM CATALOG" in chunk_prefix
    assert "winter_quiet" in chunk_prefix
    assert "rain_on_window" in chunk_prefix

    # Chunk 2 prompt must carry all 12 annotated overlap lines from chunk 1
    chunk2_prompt = captured_calls[1]["messages"][1]["content"]
    assert "last 12 lines" in chunk2_prompt
    assert "[11] [Mei |" in chunk2_prompt
    assert "tense" in chunk2_prompt

    # Every earlier "the stranger" line in chapter 0 must now be "Julian Vance"
    ch0_speakers = [ln.speaker for ln in result.chapter_lines[0]]
    assert "the stranger" not in ch0_speakers
    assert ch0_speakers[1] == "Julian Vance"
    assert ch0_speakers[3] == "Mei"
    assert ch0_speakers[13] == "Julian Vance"

    by_name = {c.canonical_name: c for c in result.characters}
    assert by_name["Julian Vance"].aliases == ["the stranger"]
    assert by_name["Julian Vance"].line_count == 5  # idx 1, 5, 9, 13 (ch0) + idx 1 (ch1)
    assert by_name["Mei"].line_count == 3  # idx 3, 7, 11 (ch0)


async def test_fiction_mock_director_keeps_expressive_line_styles() -> None:
    lines = split_chapter_into_lines(
        "\n".join(
            [
                "Rain drummed against the ferry terminal glass.",
                '"Hurry, run to the gate!" Julian Vance shouted.',
                "She missed him after the lonely goodbye.",
                '"Thank you for the warm tea," Mei smiled.',
            ]
        ),
        primary_lang="en",
    )
    result = await direct_fiction_book(
        [(0, "Chapter 1", lines)],
        llm_mode="mock",
    )
    styles = [line.style_prompt for line in result.chapter_lines[0]]
    assert len(set(styles)) > 1
    assert any("excited" in style or "tense" in style for style in styles)
    assert any("sad" in style or "warm" in style for style in styles)


async def test_fiction_colloquial_dialogue_yue_overrides_dialogue_only() -> None:
    lines = split_chapter_into_lines(
        '雨点打在玻璃上。「你不要再说，我们没有时间了。」他说。',
        primary_lang="yue",
    )
    result = await direct_fiction_book(
        [(0, "第一章", lines)],
        primary_lang="yue",
        cantonese_register="adapted_yue",
        llm_mode="mock",
    )
    directed = result.chapter_lines[0]
    assert directed[0].speaker == "Narrator"
    assert directed[0].spoken_text_override is None
    assert directed[1].speaker != "Narrator"
    assert directed[1].spoken_text_override is not None
    assert "唔使再講" in directed[1].spoken_text_override
    assert "我哋" in directed[1].spoken_text_override
    assert directed[2].speaker == "Narrator"
    assert directed[2].spoken_text_override is None
    assert "广东话" in directed[1].style_prompt


async def test_fiction_literary_yue_keeps_written_wording_and_locks_reading() -> None:
    source = "怎么怎么怎么为什么为什么为什么BLABLABLABLA……"
    lines = split_chapter_into_lines(source, primary_lang="yue")
    result = await direct_fiction_book(
        [(0, "第一章", lines)],
        primary_lang="yue",
        cantonese_register="literary_yue",
        llm_mode="mock",
    )
    directed = result.chapter_lines[0]
    assert directed[0].spoken_text_override is None
    assert "广东话" in directed[0].style_prompt
    assert "书面语朗读" in directed[0].style_prompt
    assert directed[0].scene_bgm_mood in {
        "noir_tension",
        "calm_reflection",
        "melancholy",
        "warm_intimate",
        "winter_quiet",
        "court_intrigue",
    }
    assert directed[0].scene_ambience != "rain_on_window"


async def test_fiction_mandarin_title_locks_普通话_without_rewriting_text() -> None:
    lines = split_chapter_into_lines("夜班電車", primary_lang="zh")
    result = await direct_fiction_book(
        [(0, "夜班電車", lines)],
        primary_lang="zh",
        llm_mode="mock",
    )
    directed = result.chapter_lines[0]
    assert directed[0].spoken_text_override is None
    assert "普通话" in directed[0].style_prompt
    assert "广东话" not in directed[0].style_prompt
    assert lines[0].display_text == "夜班電車"


def _synthetic_fiction_lines(count: int) -> list[PreSplitLine]:
    return [
        PreSplitLine(
            line_index=i,
            display_text=f"Synthetic narration beat {i}.",
            spoken_text=f"Synthetic narration beat {i}.",
            lang_hint="zh",
        )
        for i in range(count)
    ]


def _fiction_line_payload(indices: list[int]) -> list[dict[str, Any]]:
    return [
        {
            "line_index": idx,
            "speaker": "Narrator",
            "style_prompt": "(calm, atmospheric, measured pace)",
            "sfx_cue": None,
            "pause_after_ms": 450,
            "spoken_text_override": None,
            "scene_bgm_mood": "calm_reflection",
            "scene_ambience": None,
        }
        for idx in indices
    ]


def _chunk_output_payload(indices: list[int]) -> dict[str, Any]:
    return {
        "scene_state": {
            "location": "Study",
            "pov_character": "Narrator",
            "characters_present": ["Narrator"],
            "scene_tension": "low",
            "bgm_mood": "calm_reflection",
            "ambience": None,
        },
        "new_characters": [],
        "lines": _fiction_line_payload(indices),
    }


def _target_indices_from_prompt(prompt: str) -> list[int]:
    target_block = prompt.split("TARGET LINES", 1)[1]
    return [int(match) for match in re.findall(r"^\[(\d+)\]", target_block, flags=re.MULTILINE)]


def _chat_response(payload: dict[str, Any], call_id: str) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "id": call_id,
            "object": "chat.completion",
            "created": 1735000000,
            "model": "qwen4-max",
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": json.dumps(payload)},
                    "finish_reason": "stop",
                }
            ],
        },
    )


def _user_prompt_text(body: dict[str, Any]) -> str:
    content = body["messages"][1]["content"]
    if isinstance(content, list):
        return str(content[0]["text"])
    return str(content)


def _reconciliation_payload() -> dict[str, Any]:
    return {
        "characters": [
            {
                "canonical_name": "Narrator",
                "aliases": [],
                "is_narrator": True,
                "bio_text": "Primary story narrator.",
                "vocal_traits_json": {},
            }
        ],
        "alias_to_canonical": {},
    }


async def test_fiction_director_retries_when_model_omits_whole_chunk() -> None:
    lines = _synthetic_fiction_lines(80)
    omitted_chunk = list(range(50, 75))
    captured_prompts: list[str] = []
    omitted_once = False

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal omitted_once
        body = json.loads(request.content.decode("utf-8"))
        prompt = _user_prompt_text(body)
        captured_prompts.append(prompt)
        if body.get("enable_thinking") is True:
            return _chat_response(_reconciliation_payload(), f"rec-{len(captured_prompts)}")

        target_indices = _target_indices_from_prompt(prompt)
        if target_indices == omitted_chunk and not omitted_once:
            omitted_once = True
            return _chat_response(_chunk_output_payload([]), f"omit-{len(captured_prompts)}")
        return _chat_response(
            _chunk_output_payload(target_indices),
            f"ok-{len(captured_prompts)}",
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http_client:
        client = QwenClient(api_key="test-key", http_client=http_client)
        result = await direct_fiction_book(
            [(5, "第五節", lines)],
            primary_lang="zh",
            qwen_client=client,
            llm_mode="qwen",
            chunk_size=25,
        )

    directed = result.chapter_lines[5]
    assert [line.line_index for line in directed] == list(range(80))
    assert omitted_once is True
    retry_prompts = [prompt for prompt in captured_prompts if "PREVIOUS RESPONSE OMITTED" in prompt]
    assert retry_prompts
    assert "50, 51, 52" in retry_prompts[0]
    assert "[50] Synthetic narration beat 50." in retry_prompts[0]
    assert "[74] Synthetic narration beat 74." in retry_prompts[0]


async def test_fiction_director_directs_every_line_when_chunk_stays_omitted() -> None:
    lines = _synthetic_fiction_lines(80)
    omitted_chunk = set(range(50, 75))

    def _handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        prompt = _user_prompt_text(body)
        if body.get("enable_thinking") is True:
            return _chat_response(_reconciliation_payload(), "rec")
        target_indices = _target_indices_from_prompt(prompt)
        if set(target_indices) <= omitted_chunk:
            return _chat_response(_chunk_output_payload([]), "omit")
        return _chat_response(_chunk_output_payload(target_indices), "ok")

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http_client:
        client = QwenClient(api_key="test-key", http_client=http_client)
        result = await direct_fiction_book(
            [(5, "第五節", lines)],
            primary_lang="zh",
            qwen_client=client,
            llm_mode="qwen",
            chunk_size=25,
        )

    directed = result.chapter_lines[5]
    assert [line.line_index for line in directed] == list(range(80))
    assert all(line.speaker for line in directed)
    assert directed[50].style_prompt.startswith("(")
    assert directed[74].style_prompt.startswith("(")


async def test_fiction_sfx_budget_caps_cues_per_50_lines() -> None:
    from app.services.director.schemas import FictionDirectedLine, SfxCue, enforce_sfx_budget

    lines = [
        FictionDirectedLine(
            line_index=i,
            speaker="Narrator",
            style_prompt="(calm, atmospheric, measured pace)",
            sfx_cue=SfxCue(sound=f"cue-{i}", timing="after"),
        )
        for i in range(50)
    ]
    capped = enforce_sfx_budget(lines)
    assert sum(1 for ln in capped if ln.sfx_cue is not None) == 4
    assert capped[0].sfx_cue is not None
    assert capped[4].sfx_cue is None
