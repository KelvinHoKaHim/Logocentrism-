"""Fiction Director: 3-layer sliding window + whole-book alias reconciliation (T2.4)."""

from __future__ import annotations

import json
import logging
import re
from collections import Counter
from collections.abc import Awaitable, Callable, Collection, Sequence
from typing import Any, Literal

from app.services.director.schemas import (
    FictionBookDirectResult,
    FictionChunkOutput,
    FictionDirectedLine,
    NewCharacterEntry,
    ReconciledCharacterSpec,
    SceneState,
    SfxCue,
    WholeBookReconciliationOutput,
    enforce_sfx_budget,
)
from app.services.director.soundscape import (
    apply_line_soundscapes,
    catalog_prompt_block,
    infer_scene_soundscape,
    smooth_chapter_soundscapes,
)
from app.services.qwen_client import QwenClient, QwenStructuredOutputError
from app.services.splitter import PreSplitLine
from app.services.tts.speech_prep import lock_style_for_lang

logger = logging.getLogger(__name__)
_MISSING_LINE_RETRIES = 2

_FICTION_SYSTEM_PREFIX = """You are an expert audiobook director for multi-voice fiction.
Direct each numbered sentence using ONLY its line_index.
Rules:
1. NEVER echo full book prose in JSON.
2. Assign exact speaker names (use "Narrator" for prose/narration).
3. Maintain speaker alternation on unattributed dialogue using the read-only trailing overlap.
4. Emit natural-language style_prompt in parentheses for VoxCPM 2 (never emotion slots).
5. Budget sfx_cue: at most 4 cues per 50 lines. Use null when no SFX is needed.
6. Include scene_state.bgm_mood and scene_state.ambience for Audio Drama mixing.
   Also emit scene_bgm_mood and scene_ambience on every directed line.
   Choose tags from the Sound Vault catalog that match the current scene.
   Prefer ambient underscore moods (drones, pads, textures). Avoid RPG battle cues.
   Use rain_on_window only when rain is present. Leave ambience null when no bed fits.
   Keep the previous line's music while the scene continues, including across chunk
   boundaries. Change per-line tags when the dramatic situation changes, even if that
   change happens inside this chunk and even if the line has no stock confrontation
   keywords such as 对峙. Do not flip the bed for a brief mood word or one reflective
   sentence and then flip back. After a dramatic scene ends, change the bed for the
   following scene. A later dramatic beat may take its own bed. Keep each music bed
   long enough to underscore a scene. Do not change the bed for only two to four lines.
7. Set spoken_text_override to null unless cantonese_register == "adapted_yue".
   When adapted_yue, lightly adapt Mandarin function words into natural Cantonese
   (嘅/咗/喺/佢/冇/乜嘢) while preserving display_text off-screen.
   When literary_yue, keep spoken text identical to the original written wording
   and put 广东话，书面语朗读 in every style_prompt so the line is read in Cantonese.
8. When PRIMARY LANGUAGE is yue, every style_prompt must include 广东话.
   When PRIMARY LANGUAGE is zh, every Mandarin style_prompt must include 普通话
   so shared Chinese/Japanese characters are read in Mandarin.
9. Output one directive per target line_index and record newly introduced characters/aliases
   with voice_design_prompt for minor characters.
   Use the exact TARGET line_index values. Do not renumber from zero.
   Do not emit directives for the read-only trailing overlap."""

_RECONCILE_SYSTEM_PREFIX = """You are reconciling a full-book Character Bible across chapters.
Identify any temporary descriptors/aliases (e.g. "the stranger") that refer to a canonical named
character (e.g. "Julian Vance"), return alias_to_canonical mapping, and produce polished
character bios and vocal_traits_json ({gender, age_group, timbre_tags, delivery_style})."""

_QUOTE_LINE_RE = re.compile(r'^[“"「『].+[”"」』]$|^[“"「『].+')
_ATTR_AFTER_RE = re.compile(
    r'["”」』]\s*([A-Z][a-z]+(?:\s+[A-Z][a-z]+)?|the stranger)\s+'
    r"(?:said|whispered|replied|asked|murmured|answered|shouted)",
    re.IGNORECASE,
)
_ATTR_BEFORE_RE = re.compile(
    r"^([A-Z][a-z]+(?:\s+[A-Z][a-z]+)?|The stranger)\s+"
    r"(?:said|whispered|replied|asked|murmured|answered|shouted|spoke)",
    re.IGNORECASE,
)
_ALIAS_REVEAL_RE = re.compile(
    r"(?:the stranger|the man|the woman)\s+(?:was|turned out to be|named|really)\s+"
    r"([A-Z][a-z]+(?:\s+[A-Z][a-z]+)?)",
    re.IGNORECASE,
)
_ZH_TO_COLLOQUIAL_YUE: tuple[tuple[str, str], ...] = (
    ("不要再说", "唔使再講"),
    ("不要", "唔好"),
    ("没有", "冇"),
    ("沒有", "冇"),
    ("我们", "我哋"),
    ("我們", "我哋"),
    ("你们", "你哋"),
    ("你們", "你哋"),
    ("他们", "佢哋"),
    ("他們", "佢哋"),
    ("什么", "咩"),
    ("什麼", "咩"),
    ("这里", "呢度"),
    ("這裏", "呢度"),
    ("的是", "嘅係"),
    ("的", "嘅"),
    ("在", "喺"),
    ("是", "係"),
    ("不", "唔"),
    ("他", "佢"),
    ("她", "佢"),
    ("说", "講"),
    ("說", "講"),
)


def _adapt_colloquial_yue(text: str) -> str:
    adapted = text.strip('「」『』“”"')
    for src, dst in _ZH_TO_COLLOQUIAL_YUE:
        adapted = adapted.replace(src, dst)
    return adapted


def _guess_style_prompt(text: str) -> str:
    lowered = text.lower()
    if any(k in lowered for k in ("!", "！", "hurry", "run", "shouted", "deadline")):
        return "(excited, bright, quicker cadence)"
    if any(k in lowered for k in ("whisper", "danger", "locked", "careful", "gun", "pier", "dark")):
        return "(tense, restrained, slightly faster)"
    if any(k in lowered for k in ("tear", "cry", "missed", "goodbye", "lonely", "sorry")):
        return "(sad, low, measured)"
    if any(k in lowered for k in ("smile", "warm", "welcome", "tea", "thank", "laugh")):
        return "(warm, intimate, gentle)"
    return "(calm, atmospheric, measured pace)"


def _normalize_speaker_name(raw_name: str) -> str:
    stripped = raw_name.strip()
    if stripped.lower() == "the stranger":
        return "the stranger"
    if stripped.lower() == "narrator":
        return "Narrator"
    return stripped


def _build_fiction_prefix(
    character_bible: list[NewCharacterEntry],
    *,
    available_ambience: Collection[str] | None = None,
) -> str:
    bible_json = json.dumps([c.model_dump() for c in character_bible], ensure_ascii=False)
    catalog = catalog_prompt_block(available_ambience=available_ambience)
    return f"{_FICTION_SYSTEM_PREFIX}\n\n{catalog}\n\nCHARACTER BIBLE:\n{bible_json}"


def _build_fiction_user_prompt(
    chunk: Sequence[PreSplitLine],
    *,
    chapter_index: int,
    chapter_title: str,
    overlap: Sequence[tuple[int, str, str, str]],
    scene_state: SceneState,
    rolling_summary: str,
    cantonese_register: Literal["literary_yue", "adapted_yue"],
    primary_lang: Literal["en", "zh", "yue"] = "en",
    omitted_indices: Sequence[int] | None = None,
) -> str:
    overlap_lines = "\n".join(
        f"  [{idx}] [{speaker} | {style}] {text}" for idx, speaker, style, text in overlap
    )
    target_lines = "\n".join(f"[{ln.line_index}] {ln.display_text}" for ln in chunk)
    prompt = (
        f"CHAPTER {chapter_index}: {chapter_title}\n"
        f"PRIMARY LANGUAGE: {primary_lang}\n"
        f"CANTONESE REGISTER: {cantonese_register}\n"
        f"LAYER 1 — ANNOTATED TRAILING OVERLAP (read-only, last {len(overlap)} lines):\n"
        f"{overlap_lines or '  (start of chapter)'}\n\n"
        f"LAYER 2 — ACTIVE SCENE STATE:\n{scene_state.model_dump_json()}\n\n"
        f"LAYER 3 — ROLLING PLOT SUMMARY:\n{rolling_summary or 'Opening scene.'}\n\n"
        f"TARGET LINES (output one directive per line_index, including "
        f"scene_bgm_mood and scene_ambience; keep the original numbering):\n{target_lines}"
    )
    if omitted_indices:
        omitted = ", ".join(str(idx) for idx in omitted_indices)
        prompt = (
            f"{prompt}\n\n"
            "PREVIOUS RESPONSE OMITTED THESE TARGET line_index VALUES: "
            f"{omitted}. Direct every omitted line_index exactly once."
        )
    return prompt


def _merge_known_characters(
    known_characters: dict[str, NewCharacterEntry],
    new_characters: Sequence[NewCharacterEntry],
) -> None:
    for char_entry in new_characters:
        if char_entry.canonical_name not in known_characters:
            known_characters[char_entry.canonical_name] = char_entry
            continue
        existing = known_characters[char_entry.canonical_name]
        merged = sorted(set(existing.aliases) | set(char_entry.aliases))
        known_characters[char_entry.canonical_name] = existing.model_copy(
            update={"aliases": merged}
        )


def _directed_by_expected_index(
    output_lines: Sequence[FictionDirectedLine],
    expected_indices: Sequence[int],
) -> dict[int, FictionDirectedLine]:
    expected = set(expected_indices)
    by_index: dict[int, FictionDirectedLine] = {}
    for directive in output_lines:
        if directive.line_index in expected:
            by_index[directive.line_index] = directive
    return by_index


def _missing_indices(
    expected_indices: Sequence[int],
    by_index: dict[int, FictionDirectedLine],
) -> list[int]:
    return [idx for idx in expected_indices if idx not in by_index]


def _mock_direct_fiction_chunk(
    chunk: Sequence[PreSplitLine],
    *,
    overlap: Sequence[tuple[int, str, str, str]],
    scene_state: SceneState,
    known_characters: dict[str, NewCharacterEntry],
    cantonese_register: Literal["literary_yue", "adapted_yue"],
) -> FictionChunkOutput:
    new_chars: list[NewCharacterEntry] = []
    present = list(scene_state.characters_present)
    last_dialogue_speaker: str | None = None
    for _idx, spk, _emo, _txt in reversed(overlap):
        if spk != "Narrator":
            last_dialogue_speaker = spk
            if spk not in present:
                present.append(spk)
            break

    directed: list[FictionDirectedLine] = []
    last_bgm = scene_state.bgm_mood
    last_amb = scene_state.ambience
    last_location = None if scene_state.location == "Unknown" else scene_state.location
    for line in chunk:
        text = line.display_text.strip()
        style_prompt = _guess_style_prompt(text)

        reveal_match = _ALIAS_REVEAL_RE.search(text)
        if reveal_match:
            canonical = reveal_match.group(1).strip()
            alias_match = re.search(r"(the stranger|the man|the woman)", text, re.IGNORECASE)
            alias = alias_match.group(1).lower() if alias_match else "the stranger"
            entry = NewCharacterEntry(
                canonical_name=canonical,
                aliases=[alias],
                traits_observed="Revealed identity across chapters",
            )
            if canonical not in known_characters:
                new_chars.append(entry)
                known_characters[canonical] = entry
            if canonical not in present:
                present.append(canonical)

        is_quote = bool(_QUOTE_LINE_RE.match(text))
        speaker = "Narrator"

        attr_after = _ATTR_AFTER_RE.search(text)
        attr_before = _ATTR_BEFORE_RE.search(text)
        if is_quote and attr_after:
            speaker = _normalize_speaker_name(attr_after.group(1))
        elif is_quote:
            # Alternate cleanly between active non-narrator characters using trailing overlap
            dialogue_cast = [c for c in present if c != "Narrator"]
            if len(dialogue_cast) >= 2:
                if last_dialogue_speaker == dialogue_cast[0]:
                    speaker = dialogue_cast[1]
                else:
                    speaker = dialogue_cast[0]
            elif len(dialogue_cast) == 1:
                speaker = dialogue_cast[0]
            else:
                speaker = "the stranger"
        elif attr_before:
            # Narration line naming a speaker entering the scene
            candidate = _normalize_speaker_name(attr_before.group(1))
            if candidate not in present:
                present.append(candidate)
            if candidate not in known_characters:
                entry = NewCharacterEntry(
                    canonical_name=candidate,
                    aliases=[],
                    traits_observed="Observed in scene dialogue",
                )
                new_chars.append(entry)
                known_characters[candidate] = entry
            speaker = "Narrator"

        if speaker != "Narrator":
            last_dialogue_speaker = speaker
            if speaker not in present:
                present.append(speaker)
            if speaker not in known_characters:
                entry = NewCharacterEntry(
                    canonical_name=speaker,
                    aliases=[],
                    traits_observed="Dialogue speaker",
                )
                new_chars.append(entry)
                known_characters[speaker] = entry

        override: str | None = None
        if (
            cantonese_register == "adapted_yue"
            and speaker != "Narrator"
            and line.lang_hint in {"zh", "yue", "mixed"}
        ):
            override = _adapt_colloquial_yue(text)

        sfx: SfxCue | None = None
        lowered_text = text.lower()
        if "door" in lowered_text or "門" in text or "门" in text:
            sfx = SfxCue(sound="heavy wooden door creaking open", timing="after")
        elif "rain" in lowered_text or "雨" in text:
            sfx = SfxCue(sound="footsteps on wet pavement", timing="under")

        inferred_line = infer_scene_soundscape(
            text,
            prior_bgm=last_bgm,
            prior_ambience=last_amb,
            prior_location=last_location,
        )
        last_bgm = inferred_line.bgm_mood
        last_amb = inferred_line.ambience
        if inferred_line.location:
            last_location = inferred_line.location

        directed.append(
            FictionDirectedLine(
                line_index=line.line_index,
                speaker=speaker,
                style_prompt=style_prompt,
                pause_after_ms=650 if "tense" in style_prompt else 450,
                sfx_cue=sfx,
                spoken_text_override=override,
                scene_bgm_mood=inferred_line.bgm_mood,
                scene_ambience=inferred_line.ambience,
            )
        )

    tension: Literal["low", "medium", "high"] = (
        "high" if any("tense" in d.style_prompt for d in directed) else "low"
    )
    updated_state = SceneState(
        location=last_location or scene_state.location or "Unknown",
        pov_character=present[0] if present else "Narrator",
        characters_present=present,
        scene_tension=tension,
        bgm_mood=last_bgm or scene_state.bgm_mood,
        ambience=last_amb,
    )
    return FictionChunkOutput(
        scene_state=updated_state,
        new_characters=new_chars,
        lines=directed,
    )


def _mock_reconcile(
    known_characters: dict[str, NewCharacterEntry],
    chapter_lines: dict[int, list[FictionDirectedLine]],
) -> WholeBookReconciliationOutput:
    alias_map: dict[str, str] = {}
    canonical_entries: dict[str, ReconciledCharacterSpec] = {}

    for entry in known_characters.values():
        canonical = entry.canonical_name
        for alias in entry.aliases:
            if alias.lower() != canonical.lower():
                alias_map[alias] = canonical
                alias_map[alias.lower()] = canonical

    for name, entry in known_characters.items():
        if name.lower() in alias_map or name in alias_map:
            continue
        merged_aliases = sorted(
            {a for a in entry.aliases if a.lower() != name.lower()}
            | {
                a
                for a, target in alias_map.items()
                if target == name and a != a.lower() or a in known_characters
            }
        )
        # Keep readable unique alias forms
        clean_aliases: list[str] = []
        seen_lower: set[str] = {name.lower()}
        for candidate in list(entry.aliases) + merged_aliases:
            if candidate.lower() not in seen_lower:
                clean_aliases.append(candidate)
                seen_lower.add(candidate.lower())

        canonical_entries[name] = ReconciledCharacterSpec(
            canonical_name=name,
            aliases=clean_aliases,
            is_narrator=(name == "Narrator"),
            bio_text=entry.traits_observed or f"Recurring character: {name}.",
            voice_design_prompt=entry.voice_design_prompt
            or f"{name}, distinctive character voice, natural cadence",
            vocal_traits_json={"gender": "neutral", "age_group": "middle_aged"},
        )

    # Ensure Narrator exists
    if "Narrator" not in canonical_entries:
        canonical_entries["Narrator"] = ReconciledCharacterSpec(
            canonical_name="Narrator",
            aliases=[],
            is_narrator=True,
            bio_text="Primary story narrator.",
            vocal_traits_json={"delivery_style": "narrative"},
        )

    # Ensure any line speaker not yet registered is preserved
    for lines in chapter_lines.values():
        for line in lines:
            resolved = alias_map.get(
                line.speaker,
                alias_map.get(line.speaker.lower(), line.speaker),
            )
            if resolved not in canonical_entries:
                canonical_entries[resolved] = ReconciledCharacterSpec(
                    canonical_name=resolved,
                    aliases=[],
                    is_narrator=(resolved == "Narrator"),
                    bio_text=f"Story character: {resolved}.",
                    vocal_traits_json={"gender": "neutral"},
                )

    return WholeBookReconciliationOutput(
        characters=list(canonical_entries.values()),
        alias_to_canonical=alias_map,
    )


async def _complete_fiction_chunk(
    qwen_client: QwenClient,
    *,
    chunk: Sequence[PreSplitLine],
    chapter_index: int,
    chapter_title: str,
    overlap: Sequence[tuple[int, str, str, str]],
    scene_state: SceneState,
    rolling_summary: str,
    cantonese_register: Literal["literary_yue", "adapted_yue"],
    primary_lang: Literal["en", "zh", "yue"],
    known_characters: dict[str, NewCharacterEntry],
    available_ambience: Collection[str] | None,
    omitted_indices: Sequence[int] | None = None,
) -> FictionChunkOutput:
    static_prefix = _build_fiction_prefix(
        list(known_characters.values()),
        available_ambience=available_ambience,
    )
    user_prompt = _build_fiction_user_prompt(
        chunk,
        chapter_index=chapter_index,
        chapter_title=chapter_title,
        overlap=overlap,
        scene_state=scene_state,
        rolling_summary=rolling_summary,
        cantonese_register=cantonese_register,
        primary_lang=primary_lang,
        omitted_indices=omitted_indices,
    )
    return await qwen_client.complete_json(
        FictionChunkOutput,
        static_system_prefix=static_prefix,
        dynamic_user_prompt=user_prompt,
        enable_thinking=False,
    )


async def _direct_qwen_chunk_with_coverage(
    qwen_client: QwenClient,
    *,
    chunk: Sequence[PreSplitLine],
    expected_indices: Sequence[int],
    chapter_index: int,
    chapter_title: str,
    overlap: Sequence[tuple[int, str, str, str]],
    scene_state: SceneState,
    rolling_summary: str,
    cantonese_register: Literal["literary_yue", "adapted_yue"],
    primary_lang: Literal["en", "zh", "yue"],
    known_characters: dict[str, NewCharacterEntry],
    available_ambience: Collection[str] | None,
) -> tuple[FictionChunkOutput, dict[int, FictionDirectedLine]]:
    """Direct a chunk and recover any omitted source lines without dropping them."""
    try:
        output = await _complete_fiction_chunk(
            qwen_client,
            chunk=chunk,
            chapter_index=chapter_index,
            chapter_title=chapter_title,
            overlap=overlap,
            scene_state=scene_state,
            rolling_summary=rolling_summary,
            cantonese_register=cantonese_register,
            primary_lang=primary_lang,
            known_characters=known_characters,
            available_ambience=available_ambience,
        )
    except QwenStructuredOutputError:
        logger.warning(
            "Fiction director returned invalid JSON for chapter %s lines %s; retrying coverage",
            chapter_index,
            list(expected_indices),
        )
        output = FictionChunkOutput(scene_state=scene_state)

    _merge_known_characters(known_characters, output.new_characters)
    by_index = _directed_by_expected_index(output.lines, expected_indices)
    missing = _missing_indices(expected_indices, by_index)
    line_by_idx = {ln.line_index: ln for ln in chunk}

    for _attempt in range(_MISSING_LINE_RETRIES):
        if not missing:
            break
        retry_chunk = [line_by_idx[idx] for idx in missing]
        logger.warning(
            "Fiction director omitted line indices in chapter %s: %s; retrying those lines",
            chapter_index,
            missing,
        )
        try:
            retry_output = await _complete_fiction_chunk(
                qwen_client,
                chunk=retry_chunk,
                chapter_index=chapter_index,
                chapter_title=chapter_title,
                overlap=overlap,
                scene_state=output.scene_state or scene_state,
                rolling_summary=rolling_summary,
                cantonese_register=cantonese_register,
                primary_lang=primary_lang,
                known_characters=known_characters,
                available_ambience=available_ambience,
                omitted_indices=missing,
            )
        except QwenStructuredOutputError:
            continue
        _merge_known_characters(known_characters, retry_output.new_characters)
        by_index.update(_directed_by_expected_index(retry_output.lines, missing))
        if retry_output.lines:
            output = output.model_copy(
                update={
                    "scene_state": retry_output.scene_state,
                    "new_characters": [
                        *output.new_characters,
                        *retry_output.new_characters,
                    ],
                    "lines": list(by_index.values()),
                }
            )
        missing = _missing_indices(expected_indices, by_index)

    if missing:
        logger.warning(
            "Fiction director still omitted line indices in chapter %s after retries: %s; "
            "directing remaining source lines locally",
            chapter_index,
            missing,
        )
        fallback = _mock_direct_fiction_chunk(
            [line_by_idx[idx] for idx in missing],
            overlap=overlap,
            scene_state=output.scene_state or scene_state,
            known_characters=known_characters,
            cantonese_register=cantonese_register,
        )
        by_index.update(_directed_by_expected_index(fallback.lines, missing))
        missing = _missing_indices(expected_indices, by_index)

    if missing:
        raise ValueError(
            f"Fiction director omitted line indices in chapter {chapter_index}: {missing}"
        )

    output = output.model_copy(update={"lines": [by_index[idx] for idx in expected_indices]})
    return output, by_index


async def direct_fiction_book(
    chapters_lines: Sequence[tuple[int, str, Sequence[PreSplitLine]]],
    *,
    primary_lang: Literal["en", "zh", "yue"] = "en",
    cantonese_register: Literal["literary_yue", "adapted_yue"] = "literary_yue",
    qwen_client: QwenClient | None = None,
    llm_mode: Literal["mock", "qwen", "openrouter"] = "mock",
    chunk_size: int = 25,
    overlap_size: int = 12,
    available_ambience: Collection[str] | None = None,
    on_progress: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
) -> FictionBookDirectResult:
    """Run whole-book Fiction directing pass with sliding windows and alias reconciliation."""
    chapter_outputs: dict[int, list[FictionDirectedLine]] = {}
    chapter_summaries: dict[int, str] = {}
    known_characters: dict[str, NewCharacterEntry] = {}
    chapters_total = len(chapters_lines)
    book_lines_total = sum(len(lines) for _, _, lines in chapters_lines)
    book_lines_done = 0
    chapters_done = 0

    async def _emit_progress(
        *,
        chapter_index: int | None,
        chapter_title: str | None,
        phase: str,
        current_line_index: int | None = None,
        chapter_lines_done: int | None = None,
        chapter_lines_total: int | None = None,
    ) -> None:
        if on_progress is None:
            return
        payload: dict[str, Any] = {
            "chapters_done": chapters_done,
            "chapters_total": chapters_total,
            "book_lines_done": book_lines_done,
            "book_lines_total": book_lines_total,
            "phase": phase,
            "characters_done": 0,
            "characters_total": len(known_characters),
        }
        if chapter_index is not None:
            payload["current_chapter_index"] = chapter_index
        if chapter_title is not None:
            payload["current_chapter_title"] = chapter_title
        if current_line_index is not None:
            payload["current_line_index"] = current_line_index
        if chapter_lines_done is not None:
            payload["lines_done"] = chapter_lines_done
        if chapter_lines_total is not None:
            payload["lines_total"] = chapter_lines_total
        await on_progress(payload)

    for chapter_index, chapter_title, lines in chapters_lines:
        if not lines:
            chapter_outputs[chapter_index] = []
            chapter_summaries[chapter_index] = ""
            chapters_done += 1
            await _emit_progress(
                chapter_index=chapter_index,
                chapter_title=chapter_title,
                phase="directing",
                chapter_lines_done=0,
                chapter_lines_total=0,
            )
            continue

        directed_for_chapter: list[FictionDirectedLine] = []
        overlap: list[tuple[int, str, str, str]] = []
        scene_state = SceneState()
        rolling_summary = f"Chapter {chapter_index}: {chapter_title}."
        chapter_lang: Literal["en", "zh", "yue"] = primary_lang

        for start in range(0, len(lines), chunk_size):
            chunk = lines[start : start + chunk_size]
            expected_indices = [ln.line_index for ln in chunk]
            await _emit_progress(
                chapter_index=chapter_index,
                chapter_title=chapter_title,
                phase="directing",
                current_line_index=chunk[0].line_index,
                chapter_lines_done=start,
                chapter_lines_total=len(lines),
            )

            if llm_mode == "mock" or qwen_client is None:
                output = _mock_direct_fiction_chunk(
                    chunk,
                    overlap=overlap,
                    scene_state=scene_state,
                    known_characters=known_characters,
                    cantonese_register=cantonese_register,
                )
                by_index = _directed_by_expected_index(output.lines, expected_indices)
                missing = _missing_indices(expected_indices, by_index)
                if missing:
                    raise ValueError(
                        "Fiction director omitted line indices in chapter "
                        f"{chapter_index}: {missing}"
                    )
            else:
                output, by_index = await _direct_qwen_chunk_with_coverage(
                    qwen_client,
                    chunk=chunk,
                    expected_indices=expected_indices,
                    chapter_index=chapter_index,
                    chapter_title=chapter_title,
                    overlap=overlap,
                    scene_state=scene_state,
                    rolling_summary=rolling_summary,
                    cantonese_register=cantonese_register,
                    primary_lang=chapter_lang,
                    known_characters=known_characters,
                    available_ambience=available_ambience,
                )

            line_text_by_idx = {ln.line_index: ln.display_text for ln in chunk}
            line_lang_by_idx = {ln.line_index: ln.lang_hint for ln in chunk}
            chunk_directed: list[FictionDirectedLine] = []
            for idx in expected_indices:
                directive = by_index[idx]
                updates: dict[str, object] = {}
                if directive.speaker == "Narrator" or cantonese_register != "adapted_yue":
                    updates["spoken_text_override"] = None
                line_lang = line_lang_by_idx[idx]
                tts_lang = (
                    "yue"
                    if primary_lang == "yue" and line_lang != "en"
                    else ("en" if line_lang == "en" else primary_lang)
                )
                updates["style_prompt"] = lock_style_for_lang(
                    directive.style_prompt,
                    lang=tts_lang,
                    cantonese_register=cantonese_register,
                )
                chunk_directed.append(directive.model_copy(update=updates))
            chunk_directed, scene_state = apply_line_soundscapes(
                line_texts=[line_text_by_idx[idx] for idx in expected_indices],
                directed=chunk_directed,
                scene_state=output.scene_state,
                prior_state=scene_state,
                available_ambience=available_ambience,
            )
            for idx, directive in zip(expected_indices, chunk_directed, strict=True):
                directed_for_chapter.append(directive)
                overlap.append(
                    (idx, directive.speaker, directive.style_prompt, line_text_by_idx[idx])
                )
            overlap = overlap[-overlap_size:]
            book_lines_done += len(chunk)
            await _emit_progress(
                chapter_index=chapter_index,
                chapter_title=chapter_title,
                phase="directing",
                current_line_index=chunk[-1].line_index,
                chapter_lines_done=min(len(lines), start + len(chunk)),
                chapter_lines_total=len(lines),
            )
            present_str = ", ".join(scene_state.characters_present) or "Narrator"
            rolling_summary = (
                f"Chapter {chapter_index} ({chapter_title}): active cast {present_str}, "
                f"tension={scene_state.scene_tension}."
            )

        chapter_outputs[chapter_index] = enforce_sfx_budget(
            smooth_chapter_soundscapes(directed_for_chapter)
        )
        chapter_summaries[chapter_index] = rolling_summary
        chapters_done += 1
        await _emit_progress(
            chapter_index=chapter_index,
            chapter_title=chapter_title,
            phase="directing",
            current_line_index=lines[-1].line_index,
            chapter_lines_done=len(lines),
            chapter_lines_total=len(lines),
        )

    # Whole-book alias reconciliation pass (enable_thinking=True when calling Qwen)
    await _emit_progress(
        chapter_index=None,
        chapter_title=None,
        phase="reconciling",
    )
    if llm_mode == "mock" or qwen_client is None:
        reconciliation = _mock_reconcile(known_characters, chapter_outputs)
    else:
        char_summary = json.dumps(
            [c.model_dump() for c in known_characters.values()],
            ensure_ascii=False,
        )
        chapters_summary = json.dumps(chapter_summaries, ensure_ascii=False)
        reconciliation = await qwen_client.complete_json(
            WholeBookReconciliationOutput,
            static_system_prefix=_RECONCILE_SYSTEM_PREFIX,
            dynamic_user_prompt=(
                f"OBSERVED CHARACTERS:\n{char_summary}\n\n"
                f"CHAPTER SUMMARIES:\n{chapters_summary}\n\n"
                "Reconcile aliases into canonical names and generate final bios."
            ),
            enable_thinking=True,
        )

    lookup_map = {k.lower(): v for k, v in reconciliation.alias_to_canonical.items()}
    line_counts: Counter[str] = Counter()
    for ch_idx, directed_list in chapter_outputs.items():
        rewritten: list[FictionDirectedLine] = []
        for item in directed_list:
            canonical = lookup_map.get(item.speaker.lower(), item.speaker)
            rewritten.append(item.model_copy(update={"speaker": canonical}))
            line_counts[canonical] += 1
        chapter_outputs[ch_idx] = rewritten

    spec_by_name: dict[str, ReconciledCharacterSpec] = {}
    for spec in reconciliation.characters:
        spec_by_name[spec.canonical_name] = spec.model_copy(
            update={"line_count": line_counts.get(spec.canonical_name, 0)}
        )

    if "Narrator" not in spec_by_name:
        spec_by_name["Narrator"] = ReconciledCharacterSpec(
            canonical_name="Narrator",
            aliases=[],
            is_narrator=True,
            bio_text="Primary story narrator.",
            vocal_traits_json={"delivery_style": "narrative"},
            line_count=line_counts.get("Narrator", 0),
        )

    for speaker_name, count in line_counts.items():
        if speaker_name not in spec_by_name:
            spec_by_name[speaker_name] = ReconciledCharacterSpec(
                canonical_name=speaker_name,
                aliases=[],
                is_narrator=(speaker_name == "Narrator"),
                bio_text=f"Story character: {speaker_name}.",
                vocal_traits_json={},
                line_count=count,
            )

    sorted_chars = sorted(
        spec_by_name.values(),
        key=lambda c: (not c.is_narrator, -c.line_count, c.canonical_name),
    )

    return FictionBookDirectResult(
        chapter_lines=chapter_outputs,
        chapter_summaries=chapter_summaries,
        characters=sorted_chars,
    )
