"""Tests for Non-Fiction Director pipeline (T2.3)."""

from __future__ import annotations

import json
from typing import Any

import httpx

from app.services.director.nonfiction import direct_nonfiction_chapter
from app.services.qwen_client import QwenClient
from app.services.splitter import split_chapter_into_lines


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
    # Heading gets slower pace and longer pause; footnote flagged
    assert directed[0].pause_after_ms >= 800
    assert "measured" in directed[0].style_prompt
    assert "key concept" in directed[2].style_prompt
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
                        "style_prompt": "(calm, measured, natural)",
                        "pause_after_ms": 600,
                        "skip_footnote": False,
                        "spoken_text_override": None,
                    },
                    {
                        "line_index": 1,
                        "speaker": "Narrator",
                        "style_prompt": "(calm, measured, anecdote pace)",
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
                        "style_prompt": "(calm, measured, slight emphasis on key concept)",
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
    second_prompt = captured_requests[1]["messages"][1]["content"]
    assert "Ch. 2: Markets > Energy" in second_prompt
    assert "Energy markets react sharply to supply bottlenecks." in second_prompt
    assert [d.line_index for d in directed] == [0, 1, 2]
    assert all(d.spoken_text_override is None for d in directed)
