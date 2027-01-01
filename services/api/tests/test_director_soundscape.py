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
    directed = result.chapter_lines[0]
    assert all(line.scene_ambience != "rain_on_window" for line in directed)
    assert all(line.scene_bgm_mood != "noir_tension" for line in directed)
    assert directed[1].scene_bgm_mood == "winter_quiet"
    assert directed[0].scene_bgm_mood != directed[1].scene_bgm_mood


def test_catalog_helpers_cover_seed_tags() -> None:
    assert set(catalog_bgm_tags()) == _CATALOG_BGM
    assert set(catalog_ambience_tags()) == _CATALOG_AMB


def _directed(texts: list[str]) -> list[FictionDirectedLine]:
    return [
        FictionDirectedLine(
            line_index=i,
            speaker="Narrator",
            style_prompt="(calm, atmospheric, measured pace)",
        )
        for i, _text in enumerate(texts)
    ]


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
        "对面有人拦住他们对峙。",
    ]
    assigned, _state = apply_line_soundscapes(
        line_texts=texts,
        directed=_directed(texts),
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
