"""Scene-matched BGM/ambience directing and persist fallbacks."""

from __future__ import annotations

import json
from typing import Any

import httpx

from app.db.seed import SOUND_VAULT_SEED
from app.services.director.fiction import direct_fiction_book
from app.services.director.schemas import FictionDirectedLine, SceneState
from app.services.director.soundscape import (
    apply_line_soundscapes,
    catalog_ambience_tags,
    catalog_bgm_tags,
    infer_scene_soundscape,
    persisted_audio_drama_scene_tags,
    smooth_bgm_sequence,
    smooth_chapter_soundscapes,
)
from app.services.qwen_client import QwenClient
from app.services.splitter import PreSplitLine
from app.services.storage import LocalDiskStorageBackend

_CATALOG_BGM = {
    str(item["canonical_tag"]) for item in SOUND_VAULT_SEED if item["asset_type"] == "bgm"
}
_CATALOG_AMB = {
    str(item["canonical_tag"]) for item in SOUND_VAULT_SEED if item["asset_type"] == "ambience"
}


def _lines(texts: list[str], *, lang: str = "zh") -> list[PreSplitLine]:
    return [
        PreSplitLine(line_index=i, display_text=text, spoken_text=text, lang_hint=lang)
        for i, text in enumerate(texts)
    ]


def test_empty_ambience_does_not_persist_as_rain() -> None:
    bgm, ambience = persisted_audio_drama_scene_tags(
        soundscape_mode="audio_drama",
        scene_bgm_mood=None,
        scene_ambience=None,
    )
    assert bgm == "calm_reflection"
    assert ambience is None

    bgm, ambience = persisted_audio_drama_scene_tags(
        soundscape_mode="audio_drama",
        scene_bgm_mood="winter_quiet",
        scene_ambience="",
    )
    assert bgm == "winter_quiet"
    assert ambience is None

    clean_bgm, clean_amb = persisted_audio_drama_scene_tags(
        soundscape_mode="clean",
        scene_bgm_mood="noir_tension",
        scene_ambience="rain_on_window",
    )
    assert clean_bgm is None
    assert clean_amb is None


async def test_non_rain_winter_travel_is_not_assigned_rain_or_chapter_noir() -> None:
    texts = [
        "蔣丞坐在車上，望著陰天。",
        "一個女孩靠在他肩上睡著了。",
        "他有點煩，沒有說話。",
        "後來下起了雪。",
        "灰色的冬日城市慢慢靠近。",
        "他們走進車站廣場。",
        "對面有人攔住他們對峙。",
    ]
    result = await direct_fiction_book(
        [(0, "第一章", _lines(texts))],
        primary_lang="yue",
        llm_mode="mock",
        chunk_size=25,
    )
    directed = result.chapter_lines[0]
    assert len(directed) == len(texts)
    assert all(line.scene_ambience != "rain_on_window" for line in directed)
    assert all(line.scene_bgm_mood in _CATALOG_BGM for line in directed)
    assert all(
        line.scene_ambience is None or line.scene_ambience in _CATALOG_AMB for line in directed
    )
    moods = {line.scene_bgm_mood for line in directed}
    assert moods != {"noir_tension"}
    assert "noir_tension" not in moods
    assert "winter_quiet" in moods
    assert directed[0].scene_ambience != "rain_on_window"
    # Scene change inside the same directing chunk: travel -> snow/station -> confrontation.
    assert directed[0].scene_bgm_mood != directed[3].scene_bgm_mood
    assert directed[3].scene_bgm_mood == "winter_quiet"
    assert directed[6].scene_bgm_mood == "court_intrigue"
    assert directed[5].scene_ambience == "street_traffic"


async def test_rain_scene_still_selects_rain_ambience() -> None:
    texts = [
        "Rain drummed against the ferry terminal glass.",
        "The harbor lights blurred in the downpour.",
    ]
    result = await direct_fiction_book(
        [(0, "Chapter 1", _lines(texts, lang="en"))],
        llm_mode="mock",
    )
    directed = result.chapter_lines[0]
    assert all(line.scene_ambience == "rain_on_window" for line in directed)


async def test_qwen_chunk_rain_and_noir_are_corrected_when_scene_has_neither() -> None:
    texts = [
        "蔣丞坐在車上，望著陰天。",
        "後來下起了雪，灰色的冬日城市靠近車站廣場。",
    ]
    captured: list[dict[str, Any]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        captured.append(body)
        if len(captured) == 1:
            payload = {
                "scene_state": {
                    "location": "Rainy Wharf",
                    "pov_character": "Narrator",
                    "characters_present": ["蔣丞"],
                    "scene_tension": "high",
                    "bgm_mood": "noir_tension",
                    "ambience": "rain_on_window",
                },
                "new_characters": [],
                "lines": [
                    {
                        "line_index": i,
                        "speaker": "Narrator",
                        "style_prompt": "(calm, atmospheric, measured pace)",
                        "sfx_cue": None,
                        "pause_after_ms": 450,
                        "spoken_text_override": None,
                    }
                    for i in range(2)
                ],
            }
        else:
            payload = {
                "characters": [
                    {
                        "canonical_name": "Narrator",
                        "aliases": [],
                        "is_narrator": True,
                        "bio_text": "Primary story narrator.",
                        "vocal_traits_json": {},
                    }
                ],
                "alias_to_canonical": {},
            }
        return httpx.Response(
            200,
            json={
                "id": f"scene-{len(captured)}",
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
        result = await direct_fiction_book(
            [(0, "第一章", _lines(texts))],
            primary_lang="yue",
            qwen_client=client,
            llm_mode="qwen",
            chunk_size=25,
        )

    prefix = captured[0]["messages"][0]["content"][0]["text"]
    assert "winter_quiet" in prefix
    assert "scene_bgm_mood" in prefix
    user_prompt = captured[0]["messages"][1]["content"]
    if isinstance(user_prompt, list):
        user_prompt = user_prompt[0]["text"]
    assert "scene_bgm_mood" in user_prompt
    directed = result.chapter_lines[0]
    assert all(line.scene_ambience != "rain_on_window" for line in directed)
    assert all(line.scene_bgm_mood != "noir_tension" for line in directed)
    assert directed[1].scene_bgm_mood == "winter_quiet"
    assert directed[0].scene_bgm_mood != directed[1].scene_bgm_mood


def test_catalog_helpers_cover_seed_tags() -> None:
    assert set(catalog_bgm_tags()) == _CATALOG_BGM
    assert set(catalog_ambience_tags()) == _CATALOG_AMB


def _directed(
    texts: list[str],
    *,
    bgm_moods: list[str | None] | None = None,
    ambiences: list[str | None] | None = None,
) -> list[FictionDirectedLine]:
    return [
        FictionDirectedLine(
            line_index=i,
            speaker="Narrator",
            style_prompt="(calm, atmospheric, measured pace)",
            scene_bgm_mood=None if bgm_moods is None else bgm_moods[i],
            scene_ambience=None if ambiences is None else ambiences[i],
        )
        for i, _text in enumerate(texts)
    ]


def _assign_in_chunks(
    texts: list[str],
    *,
    scene_state: SceneState,
    chunk_size: int = 25,
    available_ambience: set[str] | None = None,
    directed: list[FictionDirectedLine] | None = None,
) -> list[FictionDirectedLine]:
    directives = directed or _directed(texts)
    assigned: list[FictionDirectedLine] = []
    prior: SceneState | None = None
    for start in range(0, len(texts), chunk_size):
        chunk_texts = texts[start : start + chunk_size]
        chunk_directed = directives[start : start + chunk_size]
        chunk_assigned, prior = apply_line_soundscapes(
            line_texts=chunk_texts,
            directed=chunk_directed,
            scene_state=scene_state,
            prior_state=prior,
            available_ambience=available_ambience,
        )
        assigned.extend(chunk_assigned)
    return assigned


def _chapter_wording_129() -> list[str]:
    """Anchor the reported chapter-1 indices without copying the novel."""
    texts = [f"行程继续，第{i}句。" for i in range(129)]
    texts[0] = "车已经开了快三个小时了。"
    texts[19] = "他看着窗外的风景，心里有点烦躁。"
    texts[27] = "终于下雪了。"
    texts[33] = "雪落在灰色的街道上。"
    texts[34] = "火车到了火车站广场。"
    texts[41] = "说不定都不会再见面了。"
    texts[50] = "冬日的街道还在往前延伸。"
    texts[70] = "几个人围上来推他。"
    texts[71] = "书包被扯到地上。"
    texts[100] = "电话那头只说：「不要。」"
    texts[110] = "「撕票吧。」"
    return texts


def _ranges(tags: list[str | None]) -> list[tuple[int, int, str | None]]:
    ranges: list[tuple[int, int, str | None]] = []
    start = 0
    for index, tag in enumerate(tags):
        if index == 0:
            continue
        if tag != tags[start]:
            ranges.append((start, index - 1, tags[start]))
            start = index
    ranges.append((start, len(tags) - 1, tags[start]))
    return ranges


def test_chinese_false_positives_and_missed_vehicle_are_fixed() -> None:
    vehicle = infer_scene_soundscape("车已经开了快三个小时了")
    assert vehicle.location == "vehicle interior"
    assert vehicle.ambience == "office_hvac"

    scenery = infer_scene_soundscape("他看着窗外的风景")
    assert scenery.ambience != "wind_in_trees"

    reunion = infer_scene_soundscape("说不定都不会再见面了")
    assert reunion.bgm_mood != "farewell"

    station = infer_scene_soundscape("火车到了火车站")
    assert station.location == "station square"
    assert station.ambience == "street_traffic"

    irritated = infer_scene_soundscape("他有点烦躁")
    assert irritated.bgm_mood != "melancholy"


def test_director_catalog_choice_is_kept_when_it_fits_the_scene() -> None:
    texts = [
        "车已经开了快三个小时了。",
        "他有点烦躁，看着窗外的风景。",
        "说不定都不会再见面了。",
    ]
    assigned, _state = apply_line_soundscapes(
        line_texts=texts,
        directed=_directed(texts),
        scene_state=SceneState(
            location="vehicle interior",
            bgm_mood="winter_quiet",
            ambience=None,
        ),
    )
    assert [line.scene_bgm_mood for line in assigned] == [
        "winter_quiet",
        "winter_quiet",
        "winter_quiet",
    ]
    assert all(line.scene_bgm_mood != "farewell" for line in assigned)
    assert all(line.scene_bgm_mood != "melancholy" for line in assigned)
    assert all(line.scene_ambience != "wind_in_trees" for line in assigned)
    assert all(line.scene_ambience != "rain_on_window" for line in assigned)


def test_scene_change_inside_chunk_can_update_music_without_dropping_prior_judgment() -> None:
    texts = [
        "车已经开了快三个小时了。",
        "后来下起了雪。",
        "他们走进火车站广场。",
        "几个人围上来推他，电话那头说撕票吧。",
    ]
    assigned, _state = apply_line_soundscapes(
        line_texts=texts,
        directed=_directed(
            texts,
            bgm_moods=["winter_quiet", "winter_quiet", "winter_quiet", "court_intrigue"],
        ),
        scene_state=SceneState(
            location="vehicle interior",
            bgm_mood="winter_quiet",
            ambience=None,
        ),
        available_ambience={"rain_on_window", "ocean_shore"},
    )
    assert assigned[0].scene_bgm_mood == "winter_quiet"
    assert assigned[1].scene_bgm_mood == "winter_quiet"
    assert assigned[3].scene_bgm_mood == "court_intrigue"
    assert assigned[3].scene_bgm_mood != "farewell"
    assert all(line.scene_ambience is None for line in assigned)
    assert "对峙" not in texts[3]
    assert "質問" not in texts[3]
    assert "争吵" not in texts[3]


def test_unavailable_ambience_is_left_empty() -> None:
    bgm, ambience = persisted_audio_drama_scene_tags(
        soundscape_mode="audio_drama",
        scene_bgm_mood="winter_quiet",
        scene_ambience="street_traffic",
        available_ambience={"rain_on_window", "ocean_shore"},
    )
    assert bgm == "winter_quiet"
    assert ambience is None

    rain_bgm, rain_amb = persisted_audio_drama_scene_tags(
        soundscape_mode="audio_drama",
        scene_bgm_mood="calm_reflection",
        scene_ambience="rain_on_window",
        available_ambience={"rain_on_window", "ocean_shore"},
    )
    assert rain_bgm == "calm_reflection"
    assert rain_amb == "rain_on_window"


def test_live_like_storage_lists_only_present_ambience(tmp_path) -> None:  # type: ignore[no-untyped-def]
    from app.services.director.soundscape import available_ambience_tags

    storage = LocalDiskStorageBackend(tmp_path / "r2")
    storage.put_bytes("sound_vault/ambience/rain_on_window.wav", b"RAIN", content_type="audio/wav")
    storage.put_bytes("sound_vault/ambience/ocean_shore.wav", b"OCEAN", content_type="audio/wav")
    assert available_ambience_tags(storage) == frozenset({"rain_on_window", "ocean_shore"})


def test_snow_carries_across_later_lines_and_chunk_boundary() -> None:
    texts = _chapter_wording_129()
    live_ambience = {"rain_on_window", "ocean_shore"}

    stored = _assign_in_chunks(
        texts,
        scene_state=SceneState(bgm_mood="noir_tension", ambience="rain_on_window"),
        available_ambience=live_ambience,
    )
    stored_bgm = [line.scene_bgm_mood for line in stored]
    stored_amb = [line.scene_ambience for line in stored]
    assert stored_bgm[0:27] == ["calm_reflection"] * 27
    assert stored_bgm[27:129] == ["winter_quiet"] * 102
    assert stored_bgm[50] == "winter_quiet"
    assert all(tag is None for tag in stored_amb)
    assert _ranges(stored_bgm) == [
        (0, 26, "calm_reflection"),
        (27, 128, "winter_quiet"),
    ]

    winter_chunk = _assign_in_chunks(
        texts,
        scene_state=SceneState(bgm_mood="winter_quiet", ambience=None),
        available_ambience=live_ambience,
    )
    assert [line.scene_bgm_mood for line in winter_chunk] == ["winter_quiet"] * 129

    calm_chunk = _assign_in_chunks(
        texts,
        scene_state=SceneState(bgm_mood="calm_reflection", ambience=None),
        available_ambience=live_ambience,
    )
    calm_bgm = [line.scene_bgm_mood for line in calm_chunk]
    assert calm_bgm[0:27] == ["calm_reflection"] * 27
    assert calm_bgm[27:129] == ["winter_quiet"] * 102
    assert calm_bgm[33] == "winter_quiet"
    assert calm_bgm[50] == "winter_quiet"


def test_director_per_line_music_changes_bullying_and_phone_without_keywords() -> None:
    texts = _chapter_wording_129()
    moods: list[str | None] = []
    for index in range(129):
        if index < 27:
            moods.append("calm_reflection")
        elif index < 70:
            moods.append("winter_quiet")
        elif index < 100:
            moods.append("court_intrigue")
        else:
            moods.append("storm_build")
    assigned = _assign_in_chunks(
        texts,
        scene_state=SceneState(bgm_mood="winter_quiet", ambience=None),
        directed=_directed(texts, bgm_moods=moods),
        available_ambience={"rain_on_window", "ocean_shore"},
    )
    bgm = [line.scene_bgm_mood for line in assigned]
    assert _ranges(bgm) == [
        (0, 26, "calm_reflection"),
        (27, 69, "winter_quiet"),
        (70, 99, "court_intrigue"),
        (100, 128, "storm_build"),
    ]
    joined = "".join(texts[70:129])
    assert "对峙" not in joined
    assert "質問" not in joined
    assert "争吵" not in joined
    assert "不要" in texts[100]
    assert "撕票吧" in texts[110]
    assert assigned[50].scene_bgm_mood == "winter_quiet"
    assert all(line.scene_ambience is None for line in assigned)


def _expand_ranges(ranges: list[tuple[int, int, str]]) -> list[str]:
    tags = [""] * (ranges[-1][1] + 1)
    for start, end, tag in ranges:
        for index in range(start, end + 1):
            tags[index] = tag
    return tags


def test_short_mood_flips_do_not_fragment_the_scene_bed() -> None:
    proposed = (
        ["melancholy"] * 6
        + ["calm_reflection"]
        + ["melancholy"] * 9
        + ["calm_reflection"] * 3
        + ["melancholy"] * 8
    )
    assert smooth_bgm_sequence(proposed) == ["melancholy"] * len(proposed)


def test_winter_bed_holds_through_later_melancholy_lines() -> None:
    proposed = (
        ["melancholy"] * 27
        + ["winter_quiet"] * 4
        + ["melancholy"] * 2
        + ["winter_quiet"] * 2
        + ["melancholy"]
        + ["winter_quiet"]
        + ["melancholy"] * 17
        + ["storm_build"] * 4
        + ["court_intrigue"] * 11
    )
    smoothed = smooth_bgm_sequence(proposed)
    assert smoothed[0:27] == ["melancholy"] * 27
    assert smoothed[27:54] == ["winter_quiet"] * 27
    assert smoothed[54:69] == ["court_intrigue"] * 15
    assert "storm_build" not in smoothed
    assert "noir_tension" not in smoothed
    assert smoothed[50] == "winter_quiet"
    assert smoothed[53] == "winter_quiet"
    assert smoothed[54] == "court_intrigue"


def test_live_director_fragmentation_is_smoothed_without_losing_confrontation() -> None:
    # Continuity regression using the live-model tag ranges reported for chapter 1.
    # This is not a substitute for a live qwen/qwen4-max verification run.
    proposed = _expand_ranges(
        [
            (0, 5, "melancholy"),
            (6, 6, "calm_reflection"),
            (7, 15, "melancholy"),
            (16, 18, "calm_reflection"),
            (19, 26, "melancholy"),
            (27, 30, "winter_quiet"),
            (31, 32, "melancholy"),
            (33, 34, "winter_quiet"),
            (35, 35, "melancholy"),
            (36, 36, "winter_quiet"),
            (37, 53, "melancholy"),
            (54, 57, "storm_build"),
            (58, 68, "court_intrigue"),
            (69, 82, "calm_reflection"),
            (83, 95, "melancholy"),
            (96, 99, "warm_intimate"),
            (100, 112, "melancholy"),
            (113, 117, "storm_build"),
            (118, 128, "melancholy"),
        ]
    )
    smoothed = smooth_bgm_sequence(proposed)
    assert _ranges(smoothed) == [
        (0, 26, "melancholy"),
        (27, 53, "winter_quiet"),
        (54, 68, "court_intrigue"),
        (69, 82, "calm_reflection"),
        (83, 112, "melancholy"),
        (113, 117, "storm_build"),
        (118, 128, "melancholy"),
    ]
    assert smoothed[50] == "winter_quiet"
    assert smoothed[53] == "winter_quiet"
    assert smoothed[54] == "court_intrigue"
    assert smoothed[69] != "court_intrigue"
    assert smoothed[96] == "melancholy"
    assert smoothed[113] == "storm_build"
    assert smoothed[123] != "court_intrigue"
    assert "noir_tension" not in smoothed
    for start, end, _tag in _ranges(smoothed):
        assert end - start + 1 >= 5


def test_latest_live_short_storm_beds_are_absorbed_into_surrounding_scenes() -> None:
    # Continuity regression using the live-model beds reported for commit f5086d9.
    # This is not a substitute for a live qwen/qwen4-max verification run.
    proposed = _expand_ranges(
        [
            (0, 26, "melancholy"),
            (27, 53, "winter_quiet"),
            (54, 57, "storm_build"),
            (58, 68, "court_intrigue"),
            (69, 84, "calm_reflection"),
            (85, 115, "melancholy"),
            (116, 118, "storm_build"),
            (119, 128, "melancholy"),
        ]
    )
    smoothed = smooth_bgm_sequence(proposed)
    assert _ranges(smoothed) == [
        (0, 26, "melancholy"),
        (27, 53, "winter_quiet"),
        (54, 68, "court_intrigue"),
        (69, 84, "calm_reflection"),
        (85, 128, "melancholy"),
    ]
    assert "storm_build" not in smoothed
    assert smoothed[69] != "court_intrigue"
    assert smoothed[128] != "court_intrigue"
    for start, end, _tag in _ranges(smoothed):
        assert end - start + 1 >= 5


def test_dramatic_bed_yields_after_sustained_director_change_but_not_short_flips() -> None:
    proposed = (
        ["court_intrigue"] * 11
        + ["calm_reflection"] * 8
        + ["warm_intimate"] * 2
        + ["calm_reflection"] * 6
        + ["storm_build"] * 5
        + ["melancholy"]
    )
    smoothed = smooth_bgm_sequence(proposed)
    assert smoothed[0:11] == ["court_intrigue"] * 11
    assert smoothed[11:19] == ["calm_reflection"] * 8
    assert smoothed[19:21] == ["calm_reflection"] * 2
    assert smoothed[21:27] == ["calm_reflection"] * 6
    assert smoothed[27:32] == ["storm_build"] * 5
    assert smoothed[32] == "storm_build"


def test_smoothed_chapter_keeps_unavailable_ambience_empty() -> None:
    texts = ["终于下雪了。", "灰色的冬日城市。", "他有点寂寞。"]
    directed = _directed(
        texts,
        bgm_moods=["winter_quiet", "melancholy", "melancholy"],
        ambiences=["street_traffic", "street_traffic", "rain_on_window"],
    )
    assigned, _state = apply_line_soundscapes(
        line_texts=texts,
        directed=directed,
        scene_state=SceneState(bgm_mood="winter_quiet", ambience=None),
        available_ambience={"rain_on_window", "ocean_shore"},
    )
    smoothed = smooth_chapter_soundscapes(assigned)
    assert [line.scene_bgm_mood for line in smoothed] == ["winter_quiet"] * 3
    assert all(line.scene_ambience is None for line in smoothed)
