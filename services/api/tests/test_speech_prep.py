"""Tests for Cantonese locking and Latin-as-word TTS prep."""

from app.services.tts.speech_prep import (
    lock_cantonese_style,
    prepare_line_for_tts,
    prepare_preview_text,
    resolve_tts_lang,
    speak_latin_runs_as_words,
    to_hongkong_traditional,
)


def test_literary_yue_keeps_wording_and_locks_cantonese_reading() -> None:
    spoken = "怎么怎么怎么为什么为什么为什么BLABLABLABLA……"
    text, lang, style = prepare_line_for_tts(
        spoken_text=spoken,
        style_prompt="(tense, restrained, slightly faster)",
        lang_hint="mixed",
        primary_lang="yue",
        cantonese_register="literary_yue",
    )
    assert lang == "yue"
    assert "怎麼怎麼怎麼為什麼為什麼為什麼" in text
    assert "怎么怎么怎么为什么为什么为什么" not in text
    assert "嘅" not in text
    assert "blablablabla" in text
    assert "BLABLABLABLA" not in text
    assert "广东话" in style
    assert "书面语朗读" in style


def test_adapted_yue_style_asks_for_cantonese_without_literary_tag() -> None:
    style = lock_cantonese_style(
        "(warm, intimate, gentle)",
        cantonese_register="adapted_yue",
        lang="yue",
    )
    assert style.startswith("(广东话，")
    assert "书面语朗读" not in style


def test_english_lines_are_not_forced_into_cantonese() -> None:
    text, lang, style = prepare_line_for_tts(
        spoken_text="Stay back.",
        style_prompt="(calm, measured, natural)",
        lang_hint="en",
        primary_lang="yue",
        cantonese_register="literary_yue",
    )
    assert lang == "en"
    assert text == "Stay back."
    assert style == "(calm, measured, natural)"


def test_all_caps_latin_is_spoken_as_a_word() -> None:
    assert speak_latin_runs_as_words("为什么BLABLABLABLA……") == "为什么blablablabla……"


def test_yue_book_reads_literary_chinese_as_cantonese() -> None:
    assert (
        resolve_tts_lang(
            lang_hint="zh",
            primary_lang="yue",
            spoken_text="你怎么还在这里",
        )
        == "yue"
    )


def test_cantonese_synthesis_text_converts_to_hongkong_traditional() -> None:
    assert to_hongkong_traditional("你怎么还在这里") == "你怎麼還在這裏"
    text, lang, _style = prepare_line_for_tts(
        spoken_text="你怎么还在这里",
        style_prompt="(calm, measured, natural)",
        lang_hint="zh",
        primary_lang="yue",
        cantonese_register="literary_yue",
    )
    assert lang == "yue"
    assert text == "你怎麼還在這裏"


def test_mandarin_synthesis_text_is_not_converted_to_traditional() -> None:
    text, lang, _style = prepare_line_for_tts(
        spoken_text="你怎么还在这里",
        style_prompt="(calm, measured, natural)",
        lang_hint="zh",
        primary_lang="zh",
        cantonese_register="literary_yue",
    )
    assert lang == "zh"
    assert text == "你怎么还在这里"


def test_cantonese_preview_uses_traditional_text() -> None:
    text, lang = prepare_preview_text(text="你怎么还在这里", lang="yue")
    assert lang == "yue"
    assert text == "你怎麼還在這裏"
    marker_text, marker_lang = prepare_preview_text(
        text="雨點打喺渡輪碼頭嘅玻璃上",
        lang="zh",
    )
    assert marker_lang == "yue"
    assert marker_text == "雨點打喺渡輪碼頭嘅玻璃上"
