"""Tests for multilingual sentence pre-splitter and Cantonese normalizer (T1.3)."""

from __future__ import annotations

from app.services.splitter import PronunciationRuleItem, split_chapter_into_lines


def test_english_prose_protects_abbreviations_and_decimals() -> None:
    text = (
        'Dr. Vance paid $19.99 at St. Mary\'s pier. "Wait!" she shouted. '
        "He paused near J. R. Collins and checked U.S. shipping rates."
    )
    lines = split_chapter_into_lines(text, primary_lang="en")

    assert [ln.line_index for ln in lines] == [0, 1, 2]
    assert lines[0].display_text == "Dr. Vance paid $19.99 at St. Mary's pier."
    assert lines[0].spoken_text.startswith("Doctor Vance paid $19.99")
    assert lines[1].display_text == '"Wait!" she shouted.'
    assert lines[2].display_text == "He paused near J. R. Collins and checked U.S. shipping rates."
    assert all(ln.lang_hint == "en" for ln in lines)


def test_mandarin_quoted_dialogue_boundaries() -> None:
    text = "窗外雨声渐密。「你确定要现在出发吗？」他轻声问。她点了点头。"
    lines = split_chapter_into_lines(text, primary_lang="zh")

    assert [ln.display_text for ln in lines] == [
        "窗外雨声渐密。",
        "「你确定要现在出发吗？」",
        "他轻声问。",
        "她点了点头。",
    ]
    assert all(ln.lang_hint == "zh" for ln in lines)


def test_hk_code_switching_and_literary_yue_inheritance() -> None:
    paragraphs = [
        "我聽日要 present 份 proposal 畀 client 睇。你要準時覆 email 喎！",
        "夜幕低垂，維港兩岸燈火通明。",
    ]
    lines = split_chapter_into_lines(paragraphs, primary_lang="yue")

    assert len(lines) == 3
    assert lines[0].lang_hint == "mixed"
    assert "present" in lines[0].spoken_text
    assert "proposal" in lines[0].spoken_text
    assert "client" in lines[0].spoken_text
    assert lines[1].lang_hint == "mixed"
    assert "email" in lines[1].spoken_text
    # Pure literary Chinese inherits primary_lang="yue" for 粵讀書面語
    assert lines[2].lang_hint == "yue"


def test_polyphone_pronunciation_rules_longest_match_first() -> None:
    rules = [
        PronunciationRuleItem(source_term="行", replacement_text="haang4", lang="yue"),
        PronunciationRuleItem(source_term="銀行", replacement_text="ngan4 hong4", lang="yue"),
    ]
    lines = split_chapter_into_lines(
        "佢喺銀行門口行路。",
        primary_lang="yue",
        pronunciation_rules=rules,
    )

    assert len(lines) == 1
    assert lines[0].display_text == "佢喺銀行門口行路。"
    assert lines[0].spoken_text == "佢喺ngan4 hong4門口haang4路。"


def test_overly_long_clause_is_subsplit_for_gptsovits() -> None:
    long_line = ", ".join(f"clause number {i} carries steady narrative detail" for i in range(10))
    lines = split_chapter_into_lines(long_line + ".", primary_lang="en")

    assert len(lines) >= 2
    assert all(len(ln.display_text) <= 240 for ln in lines)
    assert [ln.line_index for ln in lines] == list(range(len(lines)))
