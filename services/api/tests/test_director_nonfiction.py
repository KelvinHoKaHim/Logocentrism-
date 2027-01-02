"""Tests for Non-Fiction Director pipeline (T2.3)."""

from __future__ import annotations

import json
from typing import Any

import httpx

from app.services.director.nonfiction import direct_nonfiction_chapter
from app.services.qwen_client import QwenClient
from app.services.splitter import split_chapter_into_lines
from app.services.tts.speech_prep import (
    NONFICTION_EMPHASIS_STYLE,
    NONFICTION_NARRATOR_STYLE,
)


async def test_nonfiction_director_mock_mode_full_coverage_and_no_echo() -> None:
    prose = "\n".join(
        [
            "Ch. 4: Monetary Policy",
            "In the early seventies, central banks faced simultaneous inflation and stagnation.",
            "Therefore, the core argument rests on institutional credibility.",
            "[1] See Friedman (1968) for archival tables.",
            "Historians later compared two distinct tightening cycles.",
        ]
    )
    lines = split_chapter_into_lines(prose, primary_lang="en")
    directed = await direct_nonfiction_chapter(
        lines,
        heading_breadcrumb="Ch. 4: Monetary Policy > 1970s Stagflation",
        footnote_mode="skip",
        llm_mode="mock",
        chunk_size=2,
    )

    assert [d.line_index for d in directed] == [ln.line_index for ln in lines]
    assert all(d.speaker == "Narrator" for d in directed)
    assert all(d.spoken_text_override is None for d in directed)
    # Heading and core claims keep longer pauses. Ordinary lines stay steady;
    # the core claim may take restrained emphasis.
    assert directed[0].pause_after_ms >= 800
    assert directed[2].pause_after_ms > directed[4].pause_after_ms
    assert directed[0].style_prompt == NONFICTION_NARRATOR_STYLE
    assert directed[1].style_prompt == NONFICTION_NARRATOR_STYLE
    assert directed[2].style_prompt == NONFICTION_EMPHASIS_STYLE
    assert directed[4].style_prompt == NONFICTION_NARRATOR_STYLE
    assert directed[3].skip_footnote is True
    assert all(d.sfx_cue is None for d in directed)


async def test_nonfiction_director_qwen_chunks_use_thinking_false_and_two_layer_anchor() -> None:
    lines = split_chapter_into_lines(
        [
            "First claim about energy markets.",
            "Second detail covering supply curves.",
            "Third point concluding the chapter.",
        ],
        primary_lang="en",
    )
    captured_requests: list[dict[str, Any]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        captured_requests.append(body)
        if len(captured_requests) == 1:
            payload = {
                "section_thesis": "Energy markets react sharply to supply bottlenecks.",
                "lines": [
                    {
                        "line_index": 0,
                        "speaker": "Narrator",
                        "style_prompt": "(bright, excited, quicker cadence)",
                        "pause_after_ms": 600,
                        "skip_footnote": False,
                        "spoken_text_override": None,
                    },
                    {
                        "line_index": 1,
                        "speaker": "Narrator",
                        "style_prompt": "(whispered, tense, low pitch)",
                        "pause_after_ms": 400,
                        "skip_footnote": False,
                        "spoken_text_override": None,
                    },
                ],
            }
        else:
            payload = {
                "section_thesis": "Credible storage buffers dampen shocks.",
                "lines": [
                    {
                        "line_index": 2,
                        "speaker": "Narrator",
                        "style_prompt": "(sad, slow, intimate)",
                        "pause_after_ms": 750,
                        "skip_footnote": False,
                        "spoken_text_override": None,
                    }
                ],
            }
        return httpx.Response(
            200,
            json={
                "id": f"nf-{len(captured_requests)}",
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
        directed = await direct_nonfiction_chapter(
            lines,
            heading_breadcrumb="Ch. 2: Markets > Energy",
            qwen_client=client,
            llm_mode="qwen",
            chunk_size=2,
        )

    assert len(captured_requests) == 2
    assert all(req["enable_thinking"] is False for req in captured_requests)
    system_prompt = captured_requests[0]["messages"][0]["content"][0]["text"]
    assert "Keep one narrator identity" in system_prompt
    assert "slight emphasis" in system_prompt
    assert "every other sentence" in system_prompt
    assert "truly matter a lot" in system_prompt
    assert "Vary style_prompt" not in system_prompt
    second_prompt = captured_requests[1]["messages"][1]["content"]
    assert "Ch. 2: Markets > Energy" in second_prompt
    assert "Energy markets react sharply to supply bottlenecks." in second_prompt
    assert [d.line_index for d in directed] == [0, 1, 2]
    assert all(d.spoken_text_override is None for d in directed)
    assert {d.style_prompt for d in directed} == {NONFICTION_NARRATOR_STYLE}
    assert [d.pause_after_ms for d in directed] == [600, 400, 750]


async def test_nonfiction_director_keeps_restrained_emphasis_and_caps_overuse() -> None:
    lines = split_chapter_into_lines(
        [
            "Markets absorb routine inventory news without much fuss.",
            "Therefore, the core argument rests on storage credibility.",
            "Warehouses then logged the usual weekly arrivals.",
            "Clerks copied the same tally into a second ledger.",
            "The categorical imperative remains the test of a maxim.",
            "Later tables compare two ordinary shipping seasons.",
        ],
        primary_lang="en",
    )
    captured_requests: list[dict[str, Any]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        captured_requests.append(body)
        payload = {
            "section_thesis": "Credibility and the categorical imperative carry the chapter.",
            "lines": [
                {
                    "line_index": 0,
                    "speaker": "Narrator",
                    "style_prompt": "(calm, measured, natural)",
                    "pause_after_ms": 420,
                    "skip_footnote": False,
                    "spoken_text_override": None,
                },
                {
                    "line_index": 1,
                    "speaker": "Narrator",
                    "style_prompt": "(calm, measured, slight stress on credibility)",
                    "pause_after_ms": 700,
                    "skip_footnote": False,
                    "spoken_text_override": None,
                },
                {
                    "line_index": 2,
                    "speaker": "Narrator",
                    "style_prompt": "(calm, measured, natural)",
                    "pause_after_ms": 420,
                    "skip_footnote": False,
                    "spoken_text_override": None,
                },
                {
                    "line_index": 3,
                    "speaker": "Narrator",
                    "style_prompt": "(calm, measured, natural)",
                    "pause_after_ms": 420,
                    "skip_footnote": False,
                    "spoken_text_override": None,
                },
                {
                    "line_index": 4,
                    "speaker": "Narrator",
                    "style_prompt": "(calm, measured, slight emphasis)",
                    "pause_after_ms": 700,
                    "skip_footnote": False,
                    "spoken_text_override": None,
                },
                {
                    "line_index": 5,
                    "speaker": "Narrator",
                    "style_prompt": "(bright, excited, quicker cadence)",
                    "pause_after_ms": 420,
                    "skip_footnote": False,
                    "spoken_text_override": None,
                },
            ],
        }
        return httpx.Response(
            200,
            json={
                "id": "nf-emphasis",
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
        directed = await direct_nonfiction_chapter(
            lines,
            heading_breadcrumb="Ch. 1: Claims",
            qwen_client=client,
            llm_mode="qwen",
            chunk_size=10,
        )

    assert directed[0].style_prompt == NONFICTION_NARRATOR_STYLE
    assert directed[1].style_prompt == "(calm, measured, slight stress on credibility)"
    assert directed[2].style_prompt == NONFICTION_NARRATOR_STYLE
    assert directed[3].style_prompt == NONFICTION_NARRATOR_STYLE
    assert directed[4].style_prompt == NONFICTION_EMPHASIS_STYLE
    assert directed[5].style_prompt == NONFICTION_NARRATOR_STYLE
    assert "excited" not in directed[5].style_prompt


async def test_nonfiction_ordinary_lines_stay_unstressed_and_emphasis_is_not_alternating() -> None:
    prose = [
        "Markets absorb routine inventory news without much fuss.",
        "Warehouses then logged the usual weekly arrivals.",
        "Clerks copied the same tally into a second ledger.",
        "Drivers waited through an ordinary afternoon delay.",
        "The printed schedule listed the next three sailings.",
        "A footnote later named the archive shelf.",
        "Inspectors compared two quiet shipping seasons.",
        "The appendix repeats the same harbor totals.",
    ]
    lines = split_chapter_into_lines(prose, primary_lang="en")
    mock_directed = await direct_nonfiction_chapter(
        lines,
        heading_breadcrumb="Ch. 3: Routine Logistics",
        llm_mode="mock",
    )
    assert all(item.style_prompt == NONFICTION_NARRATOR_STYLE for item in mock_directed)

    def _handler(request: httpx.Request) -> httpx.Response:
        payload = {
            "section_thesis": "Routine logistics continue without a turning claim.",
            "lines": [
                {
                    "line_index": i,
                    "speaker": "Narrator",
                    "style_prompt": (
                        "(calm, measured, slight emphasis)"
                        if i % 2 == 0
                        else "(calm, measured, natural)"
                    ),
                    "pause_after_ms": 420,
                    "skip_footnote": False,
                    "spoken_text_override": None,
                }
                for i in range(len(lines))
            ],
        }
        return httpx.Response(
            200,
            json={
                "id": "nf-alternate",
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
        directed = await direct_nonfiction_chapter(
            lines,
            heading_breadcrumb="Ch. 3: Routine Logistics",
            qwen_client=client,
            llm_mode="qwen",
            chunk_size=20,
        )

    styles = [item.style_prompt for item in directed]
    emphasized = [style != NONFICTION_NARRATOR_STYLE for style in styles]
    assert emphasized[0] is True
    assert sum(emphasized) <= 3
    assert not all(emphasized[i] != emphasized[i + 1] for i in range(len(emphasized) - 1))
    assert all(
        styles[i] == NONFICTION_NARRATOR_STYLE
        for i in range(1, len(styles))
        if emphasized[i - 1]
    )
    ordinary_styles = [
        style
        for style, stressed in zip(styles, emphasized, strict=True)
        if not stressed
    ]
    assert ordinary_styles
    assert set(ordinary_styles) == {NONFICTION_NARRATOR_STYLE}


async def test_nonfiction_emphasis_budget_demotes_surplus_stress() -> None:
    from app.services.tts.speech_prep import limit_nonfiction_emphasis

    styles = [NONFICTION_EMPHASIS_STYLE] * 8 + [NONFICTION_NARRATOR_STYLE] * 2
    limited = limit_nonfiction_emphasis(styles, max_per_50=3, min_line_gap=3)
    assert limited[0] == NONFICTION_EMPHASIS_STYLE
    assert limited[1:3] == [NONFICTION_NARRATOR_STYLE] * 2
    assert limited.count(NONFICTION_EMPHASIS_STYLE) <= 3
    alternating = [
        NONFICTION_EMPHASIS_STYLE if i % 2 == 0 else NONFICTION_NARRATOR_STYLE
        for i in range(8)
    ]
    limited_alt = limit_nonfiction_emphasis(alternating)
    assert limited_alt[0] == NONFICTION_EMPHASIS_STYLE
    assert limited_alt[2] == NONFICTION_NARRATOR_STYLE
    assert limited_alt[1] == NONFICTION_NARRATOR_STYLE
