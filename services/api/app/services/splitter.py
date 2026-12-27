"""Multilingual sentence pre-splitter and Cantonese/EN spoken-text normalizer (T1.3)."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Literal

from pydantic import BaseModel, Field

LangHint = Literal["en", "zh", "yue", "mixed"]
PrimaryLang = Literal["en", "zh", "yue"]

_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
_LATIN_WORD_RE = re.compile(r"[A-Za-z]{2,}")
_WHITESPACE_RE = re.compile(r"\s+")

_CANTONESE_MARKERS = frozenset(
    {
        "嘅",
        "喺",
        "係",
        "唔",
        "冇",
        "咗",
        "嚟",
        "畀",
        "俾",
        "佢",
        "哋",
        "咩",
        "嘢",
        "咁",
        "啲",
        "喇",
        "㗎",
        "囉",
        "喎",
        "睇",
        "諗",
        "講",
        "搵",
        "聽",
    }
)

_ABBREVIATIONS = (
    "Mr.",
    "Mrs.",
    "Ms.",
    "Dr.",
    "Prof.",
    "St.",
    "vs.",
    "etc.",
    "e.g.",
    "i.e.",
    "U.S.",
    "U.K.",
    "H.K.",
    "Fig.",
    "No.",
    "Ch.",
    "Sec.",
    "Jan.",
    "Feb.",
    "Mar.",
    "Apr.",
    "Aug.",
    "Sept.",
    "Oct.",
    "Nov.",
    "Dec.",
)

_TITLE_EXPANSIONS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bDr\.\s*"), "Doctor "),
    (re.compile(r"\bMr\.\s*"), "Mister "),
    (re.compile(r"\bMrs\.\s*"), "Missus "),
    (re.compile(r"\bProf\.\s*"), "Professor "),
    (re.compile(r"\bSt\.\s+(?=[A-Z])"), "Saint "),
)

_CLOSING_QUOTES = frozenset({'"', "'", "”", "’", "」", "』", "）", ")", "]"})
_OPEN_TO_CLOSE = {"「": "」", "『": "』", "“": "”"}
_CJK_TERMINATORS = frozenset({"。", "！", "？"})
_LATIN_TERMINATORS = frozenset({".", "!", "?"})
_SUB_SPLIT_CHARS = frozenset({"；", ";", "—", "，", ","})

_DOT_SENTINEL = "\u0007"
_MAX_LATIN_CHARS = 240
_MAX_CJK_CHARS = 110


class PronunciationRuleItem(BaseModel):
    """Per-book pronunciation override rule."""

    source_term: str
    replacement_text: str
    lang: LangHint = "yue"


class PreSplitLine(BaseModel):
    """Atomic numbered sentence prepared for LLM directing and single-line TTS."""

    line_index: int = Field(ge=0)
    display_text: str
    spoken_text: str
    lang_hint: LangHint


def _protect_periods(text: str) -> str:
    """Replace non-terminal periods in abbreviations, initials, and decimals with sentinel."""
    protected = text
    for abbr in _ABBREVIATIONS:
        protected = re.sub(
            rf"(?<![A-Za-z]){re.escape(abbr)}",
            abbr.replace(".", _DOT_SENTINEL),
            protected,
            flags=re.IGNORECASE,
        )
    # Decimals / currency amounts (3.14, $19.99)
    protected = re.sub(r"(\d)\.(\d)", rf"\1{_DOT_SENTINEL}\2", protected)
    # Single-letter initials like "J. Vance" or "J. R. R. Tolkien"
    protected = re.sub(r"\b([A-Z])\.(?=\s+[A-Z])", rf"\1{_DOT_SENTINEL}", protected)
    return protected


def _restore_periods(text: str) -> str:
    return text.replace(_DOT_SENTINEL, ".")


def detect_lang_hint(line: str, primary_lang: PrimaryLang = "en") -> LangHint:
    """Classify a single line as en, zh, yue, or mixed (HK code-switching 中英夾雜)."""
    has_cjk = bool(_CJK_RE.search(line))
    has_latin = bool(_LATIN_WORD_RE.search(line))

    if has_cjk and has_latin:
        return "mixed"
    if not has_cjk:
        return "en"
    if any(ch in _CANTONESE_MARKERS for ch in line) or primary_lang == "yue":
        return "yue"
    return "zh"


def apply_pronunciation_rules(
    text: str,
    rules: Sequence[PronunciationRuleItem],
    *,
    lang_hint: LangHint | None = None,
) -> str:
    """Apply pronunciation overrides longest-term-first (e.g. 銀行 before 行)."""
    if not rules:
        return text
    sorted_rules = sorted(
        rules,
        key=lambda r: len(r.source_term),
        reverse=True,
    )
    updated = text
    for rule in sorted_rules:
        if not rule.source_term:
            continue
        if (
            lang_hint is not None
            and rule.lang != "mixed"
            and lang_hint != "mixed"
            and rule.lang != lang_hint
        ):
            continue
        updated = updated.replace(rule.source_term, rule.replacement_text)
    return updated


def normalize_spoken_text(
    display_text: str,
    *,
    lang_hint: LangHint,
    pronunciation_rules: Sequence[PronunciationRuleItem] = (),
) -> str:
    """Normalize abbreviations and apply pronunciation rules without altering loanwords."""
    spoken = display_text.strip()
    if lang_hint in {"en", "mixed"}:
        for pattern, replacement in _TITLE_EXPANSIONS:
            spoken = pattern.sub(replacement, spoken)
    spoken = apply_pronunciation_rules(spoken, pronunciation_rules, lang_hint=lang_hint)
    return _WHITESPACE_RE.sub(" ", spoken).strip()


def _split_long_clause(sentence: str) -> list[str]:
    """Sub-split overly long single sentences cleanly on clause boundaries."""
    has_cjk = bool(_CJK_RE.search(sentence))
    max_len = _MAX_CJK_CHARS if has_cjk else _MAX_LATIN_CHARS
    if len(sentence) <= max_len:
        return [sentence]

    chunks: list[str] = []
    remaining = sentence.strip()
    while len(remaining) > max_len:
        window = remaining[:max_len]
        split_at = -1
        for sep in ("；", ";", "—", "，", ","):
            pos = window.rfind(sep)
            if pos >= max_len // 3:
                split_at = pos + len(sep)
                break
        if split_at == -1 and not has_cjk:
            space_pos = window.rfind(" ")
            split_at = space_pos + 1 if space_pos >= max_len // 3 else max_len
        elif split_at == -1:
            split_at = max_len
        piece = remaining[:split_at].strip()
        if piece:
            chunks.append(piece)
        remaining = remaining[split_at:].strip()

    if remaining:
        chunks.append(remaining)
    return chunks


def _split_paragraph_raw(paragraph: str) -> list[str]:
    protected = _protect_periods(paragraph.strip())
    if not protected:
        return []

    sentences: list[str] = []
    buf: list[str] = []
    quote_stack: list[str] = []
    ascii_double_open = False
    n = len(protected)
    i = 0

    while i < n:
        ch = protected[i]
        buf.append(ch)

        if ch in _OPEN_TO_CLOSE:
            quote_stack.append(_OPEN_TO_CLOSE[ch])
            i += 1
            continue
        if quote_stack and ch == quote_stack[-1]:
            quote_stack.pop()
            # If the quote closed right after sentence punctuation (e.g. 「好！」他問。)
            if len(buf) >= 2 and buf[-2] in (_CJK_TERMINATORS | _LATIN_TERMINATORS | {"…"}):
                if not quote_stack:
                    # Peek ahead: keep lowercase English speech tags attached
                    j = i + 1
                    while j < n and protected[j].isspace():
                        j += 1
                    if j < n and protected[j].isascii() and protected[j].islower():
                        i += 1
                        continue
                    piece = _restore_periods("".join(buf)).strip()
                    if piece:
                        sentences.append(piece)
                    buf.clear()
            i += 1
            continue
        if ch == '"':
            ascii_double_open = not ascii_double_open
            if not ascii_double_open and len(buf) >= 2 and buf[-2] in (
                _CJK_TERMINATORS | _LATIN_TERMINATORS | {"…"}
            ):
                j = i + 1
                while j < n and protected[j].isspace():
                    j += 1
                if j < n and protected[j].isascii() and protected[j].islower():
                    i += 1
                    continue
                piece = _restore_periods("".join(buf)).strip()
                if piece:
                    sentences.append(piece)
                buf.clear()
            i += 1
            continue

        is_cjk_end = ch in _CJK_TERMINATORS
        is_ellipsis = ch == "…" and (i + 1 >= n or protected[i + 1] != "…")
        is_latin_end = ch in _LATIN_TERMINATORS

        if (
            (is_cjk_end or is_ellipsis or is_latin_end)
            and not quote_stack
            and not ascii_double_open
        ):
            # Consume repeated terminators like "!!" or "?!"
            while i + 1 < n and protected[i + 1] in (_CJK_TERMINATORS | _LATIN_TERMINATORS | {"…"}):
                i += 1
                buf.append(protected[i])
            # Consume closing quotes/brackets attached to this sentence
            while i + 1 < n and protected[i + 1] in _CLOSING_QUOTES:
                i += 1
                buf.append(protected[i])

            # Avoid splitting on Latin periods immediately followed by lowercase letter
            j = i + 1
            while j < n and protected[j].isspace():
                j += 1
            if is_latin_end and j < n and protected[j].isascii() and protected[j].islower():
                i += 1
                continue

            # If a Latin sentence ended right before whitespace or end-of-paragraph,
            # or a CJK terminator appeared anywhere outside open quotes, flush.
            if is_cjk_end or is_ellipsis or j >= n or (i + 1 < n and protected[i + 1].isspace()):
                piece = _restore_periods("".join(buf)).strip()
                if piece:
                    sentences.append(piece)
                buf.clear()
            elif (
                is_latin_end
                and j < n
                and not protected[j].isspace()
                and _CJK_RE.search(protected[j])
            ):
                piece = _restore_periods("".join(buf)).strip()
                if piece:
                    sentences.append(piece)
                buf.clear()

        i += 1

    tail = _restore_periods("".join(buf)).strip()
    if tail:
        sentences.append(tail)

    result: list[str] = []
    for sent in sentences:
        result.extend(_split_long_clause(sent))
    return result


def split_chapter_into_lines(
    text_or_paragraphs: str | Sequence[str],
    *,
    primary_lang: PrimaryLang = "en",
    pronunciation_rules: Sequence[PronunciationRuleItem] = (),
) -> list[PreSplitLine]:
    """Split chapter prose into numbered atomic lines (line_index 0..N)."""
    if isinstance(text_or_paragraphs, str):
        paragraphs = [p.strip() for p in re.split(r"\n+", text_or_paragraphs) if p.strip()]
    else:
        paragraphs = [p.strip() for p in text_or_paragraphs if p.strip()]

    lines: list[PreSplitLine] = []
    for para in paragraphs:
        for sentence in _split_paragraph_raw(para):
            cleaned_display = _WHITESPACE_RE.sub(" ", sentence).strip()
            if not cleaned_display:
                continue
            lang_hint = detect_lang_hint(cleaned_display, primary_lang=primary_lang)
            spoken_text = normalize_spoken_text(
                cleaned_display,
                lang_hint=lang_hint,
                pronunciation_rules=pronunciation_rules,
            )
            lines.append(
                PreSplitLine(
                    line_index=len(lines),
                    display_text=cleaned_display,
                    spoken_text=spoken_text,
                    lang_hint=lang_hint,
                )
            )
    return lines
