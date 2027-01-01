"""Tests for Cantonese locking and Latin-as-word TTS prep."""

from app.services.tts.speech_prep import (
    lock_cantonese_style,
    prepare_line_for_tts,
    resolve_tts_lang,
    speak_latin_runs_as_words,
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
    assert "怎么怎么怎么为什么为什么为什么" in text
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
