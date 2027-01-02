"""Non-Fiction Director pipeline using 2-layer anchor and index-only JSON output (T2.3)."""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Sequence
from typing import Any, Literal

from app.services.director.schemas import NonFictionChunkOutput, NonFictionDirectedLine
from app.services.qwen_client import QwenClient
from app.services.splitter import PreSplitLine
from app.services.tts.speech_prep import (
    NONFICTION_EMPHASIS_STYLE,
    NONFICTION_NARRATOR_STYLE,
    limit_nonfiction_emphasis,
    stabilize_nonfiction_style,
)

_NONFICTION_SYSTEM_PREFIX = (
    "You are an audiobook director specializing in structured non-fiction.\n"
    f"""Direct each numbered sentence using ONLY its line_index.
Rules:
1. NEVER echo or repeat source book text in your JSON output.
2. spoken_text_override MAY be used only for adapted_yue Cantonese locking; otherwise null.
3. Use speaker="Narrator" for every line.
4. Keep one narrator identity. Ordinary lines use {NONFICTION_NARRATOR_STYLE}.
   You decide which sentences or words truly matter a lot: the central claim,
   a definition the argument depends on, or a thesis the section turns on.
   Mark only those rare lines with {NONFICTION_EMPHASIS_STYLE}, or
   (calm, measured, slight stress on TERM) where TERM is copied from that line.
   Most sentences stay unstressed. Do not emphasize supporting detail, anecdotes,
   transitions, or examples. Do not emphasize every other sentence, and do not
   follow a regular alternating pattern of stressed and unstressed lines.
   Never use excited, whisper, tense, sad, bright, pitch, faster, theatrical, or
   any direction that would change tone, pitch, or apparent speaker identity.
   Express pacing through pause_after_ms (200..1500): longer pauses after headings,
   definitions, and core thesis claims; slightly shorter pauses on supporting detail.
5. Set skip_footnote=true on standalone footnote/citation lines when footnote_mode is "skip".
6. NEVER emit BGM mood, ambience, or sfx_cue. sfx_cue MUST always be null.
7. Output an entry for EVERY line_index in the target chunk exactly once."""
)

_FOOTNOTE_RE = re.compile(r"^\s*(?:\[\d+\]|\*\s|\b(?:See|Cf\.|Ibid\.|Note\s+\d+:))", re.IGNORECASE)
_CORE_CLAIM_RE = re.compile(
    r"\b(?:therefore|in conclusion|the central|core argument|crucially|"
    r"key insight|fundamental)\b|關鍵|核心|因此|總結|結論",
    re.IGNORECASE,
)
_HEADING_LIKE_RE = re.compile(r"^(?:Chapter|Ch\.|Section|\d+\.)\s+", re.IGNORECASE)


def _mock_direct_chunk(
    chunk: Sequence[PreSplitLine],
    *,
    heading_breadcrumb: str,
    previous_thesis: str,
    footnote_mode: Literal["skip", "inline"],
) -> NonFictionChunkOutput:
    directed: list[NonFictionDirectedLine] = []
    for line in chunk:
        text = line.display_text.strip()
        is_fn = footnote_mode == "skip" and bool(_FOOTNOTE_RE.match(text))
        if _HEADING_LIKE_RE.match(text) or (
            len(text) <= 45 and not text.endswith((".", "。", "?"))
        ):
            directed.append(
                NonFictionDirectedLine(
                    line_index=line.line_index,
                    style_prompt=NONFICTION_NARRATOR_STYLE,
                    pause_after_ms=950,
                    skip_footnote=is_fn,
                )
            )
        elif _CORE_CLAIM_RE.search(text):
            directed.append(
                NonFictionDirectedLine(
                    line_index=line.line_index,
                    style_prompt=NONFICTION_EMPHASIS_STYLE,
                    pause_after_ms=700,
                    skip_footnote=is_fn,
                )
            )
        else:
            directed.append(
                NonFictionDirectedLine(
                    line_index=line.line_index,
                    style_prompt=NONFICTION_NARRATOR_STYLE,
                    pause_after_ms=420,
                    skip_footnote=is_fn,
                )
            )

    thesis = previous_thesis or f"Key ideas in {heading_breadcrumb}."
    if chunk:
        thesis = f"{heading_breadcrumb}: emphasizes structured argument ({len(chunk)} lines)."
    return NonFictionChunkOutput(section_thesis=thesis, lines=directed)


def _build_user_prompt(
    chunk: Sequence[PreSplitLine],
    *,
    heading_breadcrumb: str,
    section_thesis: str,
    trailing_lines: Sequence[PreSplitLine],
    footnote_mode: Literal["skip", "inline"],
) -> str:
    overlap_block = "\n".join(f"  [{ln.line_index}] {ln.display_text}" for ln in trailing_lines)
    target_block = "\n".join(f"[{ln.line_index}] {ln.display_text}" for ln in chunk)
    trailing_text = overlap_block or "  (start of chapter)"
    return (
        f"LAYER 1 — HEADING BREADCRUMB: {heading_breadcrumb}\n"
        f"LAYER 2 — SECTION THESIS: {section_thesis or 'Opening section.'}\n"
        f"FOOTNOTE MODE: {footnote_mode}\n"
        f"TRAILING CONTEXT (read-only, do NOT output):\n{trailing_text}\n\n"
        f"TARGET LINES (output one directive per line_index):\n{target_block}"
    )


async def direct_nonfiction_chapter(
    lines: Sequence[PreSplitLine],
    *,
    heading_breadcrumb: str,
    footnote_mode: Literal["skip", "inline"] = "skip",
    qwen_client: QwenClient | None = None,
    llm_mode: Literal["mock", "qwen", "openrouter"] = "mock",
    chunk_size: int = 30,
    on_progress: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
) -> list[NonFictionDirectedLine]:
    """Direct a non-fiction chapter returning index-only directives with 100% coverage."""
    if not lines:
        return []
    if chunk_size <= 0:
        raise ValueError("chunk_size must be positive.")

    all_directed: list[NonFictionDirectedLine] = []
    section_thesis = ""
    trailing_lines: list[PreSplitLine] = []

    for start in range(0, len(lines), chunk_size):
        chunk = lines[start : start + chunk_size]
        expected_indices = [ln.line_index for ln in chunk]

        if llm_mode == "mock" or qwen_client is None:
            chunk_output = _mock_direct_chunk(
                chunk,
                heading_breadcrumb=heading_breadcrumb,
                previous_thesis=section_thesis,
                footnote_mode=footnote_mode,
            )
        else:
            user_prompt = _build_user_prompt(
                chunk,
                heading_breadcrumb=heading_breadcrumb,
                section_thesis=section_thesis,
                trailing_lines=trailing_lines,
                footnote_mode=footnote_mode,
            )
            chunk_output = await qwen_client.complete_json(
                NonFictionChunkOutput,
                static_system_prefix=_NONFICTION_SYSTEM_PREFIX,
                dynamic_user_prompt=user_prompt,
                enable_thinking=False,
            )

        by_index = {item.line_index: item for item in chunk_output.lines}
        missing = [idx for idx in expected_indices if idx not in by_index]
        if missing:
            raise ValueError(f"Non-fiction director omitted line indices: {missing}")

        source_by_index = {ln.line_index: ln.display_text for ln in chunk}
        for idx in expected_indices:
            directive = by_index[idx]
            all_directed.append(
                directive.model_copy(
                    update={
                        "spoken_text_override": None,
                        "style_prompt": stabilize_nonfiction_style(
                            directive.style_prompt,
                            source_text=source_by_index.get(idx, ""),
                        ),
                    }
                )
            )

        section_thesis = chunk_output.section_thesis
        trailing_lines = list(chunk[-3:])
        if on_progress is not None:
            await on_progress(
                {
                    "phase": "directing",
                    "current_line_index": chunk[-1].line_index,
                    "lines_done": min(len(lines), start + len(chunk)),
                    "lines_total": len(lines),
                }
            )

    limited = limit_nonfiction_emphasis([item.style_prompt for item in all_directed])
    return [
        item.model_copy(update={"style_prompt": style})
        for item, style in zip(all_directed, limited, strict=True)
    ]
