"""Prepare spoken text, language, and VoxCPM style before synthesis."""

from __future__ import annotations

import re
from typing import Any

import zhconv

_CJK_RE = re.compile(r"[\u3400-\u9FFF]")
_ALL_CAPS_LATIN_RE = re.compile(r"[A-Z]{2,}")
_CANTONESE_MARKER_RE = re.compile(r"[喺嘅唔佢咗咩嚟哋咁冇係畀諗睇聽講]")
_YUE_LOCK_MARKERS = ("广东话", "廣東話", "粤语", "粵語", "cantonese")
_ZH_LOCK_MARKERS = ("普通话", "普通話", "国语", "國語", "mandarin")
_LITERARY_MARKERS = ("书面语", "書面語", "literary")

# Steady narrator delivery for ordinary non-fiction lines. Per-line theatrical
# VoxCPM prefixes otherwise drift pitch and apparent speaker identity.
NONFICTION_NARRATOR_STYLE = "(calm, measured, natural)"
NONFICTION_EMPHASIS_STYLE = "(calm, measured, slight emphasis)"
NONFICTION_EMPHASIS_MAX_PER_50 = 3
NONFICTION_EMPHASIS_MIN_LINE_GAP = 3
_NONFICTION_STRESS_PREFIX = "(calm, measured, slight stress on "
_NONFICTION_THEATRICAL_RE = re.compile(
    r"\b(?:excited|whisper(?:ed|ing)?|tense|sad|bright|theatrical|shout(?:ed|ing)?|"
    r"pitch|faster|quicker|intimate|rising|angry|happy|dramatic|urgent|low)\b|"
    r"激動|激动|興奮|兴奋|緊張|紧张|耳語|耳语|大聲|大声",
    re.IGNORECASE,
)
_NONFICTION_EMPHASIS_RE = re.compile(
    r"slight(?:ly)?\s+(?:emphasis|stress)|key concept|emphas[ie]s|stress on|"
    r"強調|强调|著重|着重|略加重",
    re.IGNORECASE,
)
_NONFICTION_STRESS_TERM_RE = re.compile(
    r"(?:slight(?:ly)?\s+)?(?:stress|emphasis)\s+on\s+[\"“']?([^\"”')]+)[\"”']?",
    re.IGNORECASE,
)


def to_hongkong_traditional(text: str) -> str:
    """Convert Cantonese synthesis text to Hong Kong traditional characters.

    Display text is never rewritten; this only affects the string sent to TTS.
    """
    return zhconv.convert(text, "zh-hk")


def resolve_preview_lang(*, text: str, lang: str) -> str:
    """Choose the preview synthesis language from the request and the sentence."""
    normalized = (lang or "").strip().lower()
    if normalized == "yue" or _CANTONESE_MARKER_RE.search(text or ""):
        return "yue"
    if normalized in {"en", "zh", "yue"}:
        return normalized
    return "en"


def prepare_preview_text(*, text: str, lang: str) -> tuple[str, str]:
    """Return (tts_text, tts_lang) for a voice preview."""
    preview_lang = resolve_preview_lang(text=text, lang=lang)
    spoken = text.strip()
    if preview_lang == "yue":
        spoken = to_hongkong_traditional(spoken)
    return spoken, preview_lang


def speak_latin_runs_as_words(text: str) -> str:
    """Keep original letters but stop TTS from spelling ALL-CAPS Latin tokens.

    Display text stays unchanged; this only affects the spoken string sent to TTS.
    """

    def _lower(match: re.Match[str]) -> str:
        return match.group(0).lower()

    return _ALL_CAPS_LATIN_RE.sub(_lower, text)


def resolve_tts_lang(
    *,
    lang_hint: str,
    primary_lang: str,
    spoken_text: str,
) -> str:
    """Choose the synthesis language for a directed line."""
    hint = (lang_hint or "").strip().lower()
    primary = (primary_lang or "").strip().lower()
    if hint == "en" and not _CJK_RE.search(spoken_text):
        return "en"
    if primary == "yue" and (_CJK_RE.search(spoken_text) or hint in {"yue", "zh", "mixed"}):
        return "yue"
    if hint in {"en", "zh", "yue"}:
        return hint
    if hint == "mixed":
        return "yue" if primary == "yue" else "zh"
    return primary if primary in {"en", "zh", "yue"} else "en"


def lock_cantonese_style(
    style_prompt: str,
    *,
    cantonese_register: str | None,
    lang: str,
) -> str:
    """Ensure VoxCPM style asks for Cantonese without rewriting the book text."""
    if lang != "yue":
        return style_prompt
    raw = (style_prompt or "").strip() or "(calm, measured, natural)"
    inner = raw[1:-1].strip() if raw.startswith("(") and raw.endswith(")") else raw
    lowered = inner.lower()
    literary = (cantonese_register or "literary_yue") == "literary_yue"
    has_yue = any(marker in inner or marker in lowered for marker in _YUE_LOCK_MARKERS)
    has_literary = any(marker in inner or marker in lowered for marker in _LITERARY_MARKERS)
    prefix_parts: list[str] = []
    if not has_yue:
        prefix_parts.append("广东话")
    if literary and not has_literary:
        prefix_parts.append("书面语朗读")
    if not prefix_parts:
        locked = inner
    elif inner:
        locked = "，".join(prefix_parts) + "，" + inner
    else:
        locked = "，".join(prefix_parts)
    return f"({locked})"


def lock_mandarin_style(style_prompt: str, *, lang: str) -> str:
    """Ensure VoxCPM style asks for Mandarin without rewriting the book text."""
    if lang != "zh":
        return style_prompt
    raw = (style_prompt or "").strip() or "(calm, measured, natural)"
    inner = raw[1:-1].strip() if raw.startswith("(") and raw.endswith(")") else raw
    lowered = inner.lower()
    has_zh = any(marker in inner or marker in lowered for marker in _ZH_LOCK_MARKERS)
    if has_zh:
        locked = inner
    elif inner:
        locked = "普通话，" + inner
    else:
        locked = "普通话"
    return f"({locked})"


def lock_style_for_lang(
    style_prompt: str,
    *,
    lang: str,
    cantonese_register: str | None = None,
) -> str:
    """Lock VoxCPM delivery to Cantonese or Mandarin; leave English unchanged."""
    locked = lock_cantonese_style(
        style_prompt,
        cantonese_register=cantonese_register,
        lang=lang,
    )
    return lock_mandarin_style(locked, lang=lang)


def voice_supports_yue(profile_json: dict[str, Any] | None) -> bool:
    langs = (profile_json or {}).get("languages_detected") or []
    return "yue" in {str(item).lower() for item in langs}


def cantonese_voice_design_prompt(
    *,
    existing: str | None,
    gender: str | None = None,
    age_group: str | None = None,
) -> str:
    """Voice Design prompt that keeps a Cantonese delivery without a Mandarin clone."""
    base = (existing or "").strip()
    if base.startswith("(") and base.endswith(")"):
        base = base[1:-1].strip()
    bits = ["广东话"]
    if age_group:
        bits.append(str(age_group).replace("_", " "))
    if gender and gender not in {"neutral", ""}:
        bits.append(str(gender))
    if base and "广东话" not in base and "廣東話" not in base:
        bits.append(base)
    elif base:
        return f"({base})" if not base.startswith("(") else base
    else:
        bits.append("natural dramatic cadence")
    return f"({', '.join(bits)})"


def _nonfiction_stress_term(style_prompt: str, source_text: str) -> str | None:
    """Return a short source term the director asked to stress, if it is safe."""
    match = _NONFICTION_STRESS_TERM_RE.search(style_prompt or "")
    if match is None:
        return None
    term = re.sub(r"\s+", " ", match.group(1)).strip(" .,;:!?")
    if not term or term.lower() in {"key concept", "the key concept", "important sentence"}:
        return None
    words = term.split()
    if len(words) > 4 or len(term) > 40:
        return None
    source = source_text or ""
    found = re.search(re.escape(term), source, flags=re.IGNORECASE)
    if found is None:
        return None
    return found.group(0)


def is_nonfiction_emphasis_style(style_prompt: str) -> bool:
    """True when a clamped non-fiction style asks for restrained stress."""
    lowered = (style_prompt or "").strip().lower()
    emphasized = lowered == NONFICTION_EMPHASIS_STYLE
    return emphasized or lowered.startswith(_NONFICTION_STRESS_PREFIX)


def stabilize_nonfiction_style(style_prompt: str = "", *, source_text: str = "") -> str:
    """Keep one narrator identity, allowing only restrained stress on important lines."""
    raw = (style_prompt or "").strip()
    if not raw or _NONFICTION_THEATRICAL_RE.search(raw):
        return NONFICTION_NARRATOR_STYLE
    if not _NONFICTION_EMPHASIS_RE.search(raw):
        return NONFICTION_NARRATOR_STYLE
    term = _nonfiction_stress_term(raw, source_text)
    if term:
        return f"{_NONFICTION_STRESS_PREFIX}{term})"
    return NONFICTION_EMPHASIS_STYLE


def limit_nonfiction_emphasis(
    style_prompts: list[str],
    *,
    max_per_50: int = NONFICTION_EMPHASIS_MAX_PER_50,
    min_line_gap: int = NONFICTION_EMPHASIS_MIN_LINE_GAP,
) -> list[str]:
    """Keep non-fiction stress rare: no alternating pattern, and only a few hits."""
    kept: list[str] = []
    last_emphasis_index = -min_line_gap
    for index, style in enumerate(style_prompts):
        if not is_nonfiction_emphasis_style(style):
            kept.append(style or NONFICTION_NARRATOR_STYLE)
            continue
        window_start = max(0, index - 49)
        prior = sum(1 for item in kept[window_start:] if is_nonfiction_emphasis_style(item))
        too_close = index - last_emphasis_index < min_line_gap
        if prior >= max_per_50 or too_close:
            kept.append(NONFICTION_NARRATOR_STYLE)
            continue
        kept.append(style)
        last_emphasis_index = index
    return kept


def delivery_for_book_mode(
    *,
    book_mode: str | None,
    style_prompt: str,
    emotion_slot: str | None = None,
    speed_factor: float = 1.0,
    source_text: str = "",
) -> tuple[str, str | None, float]:
    """Keep non-fiction delivery steady; leave fiction style, slot, and speed unchanged."""
    if (book_mode or "").strip().lower() == "nonfiction":
        return (
            stabilize_nonfiction_style(style_prompt, source_text=source_text),
            "neutral",
            1.0,
        )
    return style_prompt, emotion_slot, speed_factor


def prepare_line_for_tts(
    *,
    spoken_text: str,
    style_prompt: str,
    lang_hint: str,
    primary_lang: str,
    cantonese_register: str | None,
    book_mode: str | None = None,
) -> tuple[str, str, str]:
    """Return (tts_text, tts_lang, tts_style) for one directed line."""
    text = speak_latin_runs_as_words(spoken_text.strip())
    lang = resolve_tts_lang(
        lang_hint=lang_hint,
        primary_lang=primary_lang,
        spoken_text=spoken_text,
    )
    if lang == "yue":
        text = to_hongkong_traditional(text)
    directed_style, _slot, _speed = delivery_for_book_mode(
        book_mode=book_mode,
        style_prompt=style_prompt,
        source_text=spoken_text,
    )
    style = lock_style_for_lang(
        directed_style,
        lang=lang,
        cantonese_register=cantonese_register,
    )
    return text, lang, style
