"""Tests for Cantonese locking and Latin-as-word TTS prep."""

from app.services.tts.speech_prep import (
    NONFICTION_EMPHASIS_STYLE,
    NONFICTION_NARRATOR_STYLE,
    delivery_for_book_mode,
    lock_cantonese_style,
    lock_mandarin_style,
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
    assert "普通话" not in style
    assert "广东话" not in style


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
    text, lang, style = prepare_line_for_tts(
        spoken_text="你怎么还在这里",
        style_prompt="(calm, measured, natural)",
        lang_hint="zh",
        primary_lang="zh",
        cantonese_register="literary_yue",
    )
    assert lang == "zh"
    assert text == "你怎么还在这里"
    assert style.startswith("(普通话，")
    assert "广东话" not in style
    assert "普通话" not in text


def test_mandarin_title_line_locks_reading_without_rewriting_display_text() -> None:
    title = "夜班電車"
    text, lang, style = prepare_line_for_tts(
        spoken_text=title,
        style_prompt="(read the title clearly, measured pace)",
        lang_hint="zh",
        primary_lang="zh",
        cantonese_register=None,
        book_mode="fiction",
    )
    assert lang == "zh"
    assert text == title
    assert "電車" in text
    assert style == "(普通话，read the title clearly, measured pace)"
    assert "普通话" not in text

    opening = "夜班電車 · 普通話"
    opening_text, opening_lang, opening_style = prepare_line_for_tts(
        spoken_text=opening,
        style_prompt="(calm, measured, natural)",
        lang_hint="zh",
        primary_lang="zh",
        cantonese_register=None,
    )
    assert opening_lang == "zh"
    assert opening_text == opening
    assert opening_style.startswith("(普通话，")
    assert opening_style != opening


def test_mandarin_style_lock_is_idempotent_and_skips_other_languages() -> None:
    already = lock_mandarin_style("(普通话，calm, measured, natural)", lang="zh")
    assert already == "(普通话，calm, measured, natural)"
    traditional = lock_mandarin_style("(普通話，calm)", lang="zh")
    assert traditional == "(普通話，calm)"
    assert lock_mandarin_style("(calm, measured, natural)", lang="en") == (
        "(calm, measured, natural)"
    )
    assert lock_mandarin_style("(广东话，书面语朗读, calm)", lang="yue") == (
        "(广东话，书面语朗读, calm)"
    )
    yue_style = lock_cantonese_style(
        "(warm, intimate, gentle)",
        cantonese_register="adapted_yue",
        lang="yue",
    )
    assert yue_style.startswith("(广东话，")
    assert "普通话" not in yue_style


def test_nonfiction_tts_style_stays_steady_across_varied_directions() -> None:
    wild_styles = [
        "(bright, excited, quicker cadence)",
        "(whispered, tense, low pitch)",
        "(sad, slow, intimate)",
        "(warm, theatrical, rising inflection)",
    ]
    prepared = [
        prepare_line_for_tts(
            spoken_text="The categorical imperative is a test of maxims.",
            style_prompt=style,
            lang_hint="en",
            primary_lang="en",
            cantonese_register=None,
            book_mode="nonfiction",
        )
        for style in wild_styles
    ]
    assert {style for _text, _lang, style in prepared} == {NONFICTION_NARRATOR_STYLE}

    yue_text, yue_lang, yue_style = prepare_line_for_tts(
        spoken_text="先验判断如何可能",
        style_prompt="(excited, bright, quicker cadence)",
        lang_hint="zh",
        primary_lang="yue",
        cantonese_register="literary_yue",
        book_mode="nonfiction",
    )
    assert yue_lang == "yue"
    assert "先驗判斷如何可能" in yue_text
    assert yue_style.startswith("(广东话，")
    assert "书面语朗读" in yue_style
    assert "excited" not in yue_style
    assert "calm, measured, natural" in yue_style
    assert "普通话" not in yue_style

    zh_text, zh_lang, zh_style = prepare_line_for_tts(
        spoken_text="先验判断如何可能",
        style_prompt="(excited, bright, quicker cadence)",
        lang_hint="zh",
        primary_lang="zh",
        cantonese_register=None,
        book_mode="nonfiction",
    )
    assert zh_lang == "zh"
    assert zh_text == "先验判断如何可能"
    assert zh_style.startswith("(普通话，")
    assert "calm, measured, natural" in zh_style
    assert "广东话" not in zh_style

    nf_style, nf_slot, nf_speed = delivery_for_book_mode(
        book_mode="nonfiction",
        style_prompt="(tense, restrained, slightly faster)",
        emotion_slot="tense",
        speed_factor=0.95,
    )
    assert nf_style == NONFICTION_NARRATOR_STYLE
    assert nf_slot == "neutral"
    assert nf_speed == 1.0


def test_nonfiction_tts_keeps_restrained_emphasis_without_theatrical_drift() -> None:
    _text, _lang, ordinary = prepare_line_for_tts(
        spoken_text="Historians later compared two distinct tightening cycles.",
        style_prompt="(calm, measured, natural)",
        lang_hint="en",
        primary_lang="en",
        cantonese_register=None,
        book_mode="nonfiction",
    )
    assert ordinary == NONFICTION_NARRATOR_STYLE

    _text, _lang, sentence = prepare_line_for_tts(
        spoken_text="Therefore, the core argument rests on institutional credibility.",
        style_prompt="(calm, measured, slight emphasis)",
        lang_hint="en",
        primary_lang="en",
        cantonese_register=None,
        book_mode="nonfiction",
    )
    assert sentence == NONFICTION_EMPHASIS_STYLE

    _text, _lang, word = prepare_line_for_tts(
        spoken_text="Therefore, the core argument rests on institutional credibility.",
        style_prompt="(calm, measured, slight stress on credibility)",
        lang_hint="en",
        primary_lang="en",
        cantonese_register=None,
        book_mode="nonfiction",
    )
    assert word == "(calm, measured, slight stress on credibility)"

    _text, _lang, rejected = prepare_line_for_tts(
        spoken_text="Therefore, the core argument rests on institutional credibility.",
        style_prompt="(excited, slight stress on credibility)",
        lang_hint="en",
        primary_lang="en",
        cantonese_register=None,
        book_mode="nonfiction",
    )
    assert rejected == NONFICTION_NARRATOR_STYLE


def test_fiction_tts_style_keeps_character_delivery() -> None:
    _text, _lang, style = prepare_line_for_tts(
        spoken_text="Stay near the gate.",
        style_prompt="(tense, restrained, slightly faster)",
        lang_hint="en",
        primary_lang="en",
        cantonese_register=None,
        book_mode="fiction",
    )
    assert style == "(tense, restrained, slightly faster)"

    fic_style, fic_slot, fic_speed = delivery_for_book_mode(
        book_mode="fiction",
        style_prompt="(warm, intimate, gentle)",
        emotion_slot="warm",
        speed_factor=1.0,
    )
    assert fic_style == "(warm, intimate, gentle)"
    assert fic_slot == "warm"
    assert fic_speed == 1.0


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
