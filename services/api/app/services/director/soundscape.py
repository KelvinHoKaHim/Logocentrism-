"""Scene-matched BGM and ambience selection against the curated Sound Vault catalog."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from app.db.seed import SOUND_VAULT_SEED
from app.services.director.schemas import FictionDirectedLine, SceneState
from app.services.sound_vault import score_tag_match

DEFAULT_BGM_MOOD = "calm_reflection"
RAIN_AMBIENCE = "rain_on_window"
NOIR_BGM = "noir_tension"

# Human-readable catalog notes for the director prompt. Tags stay aligned with SOUND_VAULT_SEED.
_BGM_DESCRIPTIONS: dict[str, str] = {
    "noir_tension": (
        "dark crime, surveillance, or horror dread; not ordinary travel or winter streets"
    ),
    "calm_reflection": "quiet thought, ordinary narration, and unhurried scenes",
    "warm_intimate": "tenderness, closeness, romance, or gentle conversation",
    "mystery": "puzzles, clues, and investigative uncertainty without horror",
    "chase": "pursuit, running, and urgent physical action",
    "melancholy": "sadness, loneliness, weariness, or restrained irritation",
    "hope": "relief, recovery, and a lighter emotional turn",
    "urban_night": "night city streets and late urban movement",
    "pastoral": "countryside, open fields, and rural calm",
    "court_intrigue": "social confrontation, accusations, and verbal standoffs",
    "ocean_swell": "sea voyages and open-water adventure",
    "winter_quiet": "snow, cold air, grey winter cities, and quiet winter travel",
    "festival": "celebrations, crowds in festivity, and warm public joy",
    "library_dust": "libraries, archives, study rooms, and hushed indoor reading",
    "storm_build": "rising conflict and weather-like dramatic escalation",
    "farewell": "partings, departures, and goodbye scenes",
    "childhood": "memory, youth, and warm recollection",
}

_AMBIENCE_DESCRIPTIONS: dict[str, str] = {
    "rain_on_window": "rain on glass or wet weather; use only when rain is actually present",
    "harbor_night": "night harbor, pier, ferry terminal, and waterfront",
    "cafe_interior": "cafe or tea-house interior with low crowd murmur",
    "street_traffic": "city streets, station squares, traffic, and outdoor urban movement",
    "wind_in_trees": "wind through trees or open winter air without rain",
    "forest_night": "night forest and woodland",
    "ocean_shore": "shoreline waves",
    "fireplace": "indoor fire crackle",
    "marketplace": "busy market crowd",
    "temple_courtyard": "quiet temple or courtyard",
    "office_hvac": "plain indoor room tone, offices, cabins, and vehicle interiors",
}

_RAIN_CUES: tuple[str, ...] = (
    "rain",
    "rainy",
    "raining",
    "drizzle",
    "downpour",
    "raindrop",
    "raindrops",
    "wet pavement",
    "雨",
    "下雨",
    "雨點",
    "雨点",
    "雨聲",
    "雨声",
    "夜雨",
    "落雨",
    "大雨",
    "細雨",
    "细雨",
)
_SNOW_CUES: tuple[str, ...] = ("snow", "snowy", "winter", "雪", "下雪", "冬天", "冬季", "冰")
_NOIR_CUES: tuple[str, ...] = (
    "noir",
    "horror",
    "corpse",
    "murder",
    "stalk",
    "surveillance",
    "dread",
    "屍體",
    "尸体",
    "謀殺",
    "谋杀",
    "兇案",
    "凶案",
    "跟蹤",
    "跟踪",
    "恐怖",
)
_VEHICLE_CUES: tuple[str, ...] = (
    "bus",
    "train",
    "car",
    "vehicle",
    "carriage",
    "cabin",
    "coach",
    "subway",
    "metro",
    "車上",
    "车上",
    "車廂",
    "车厢",
    "巴士",
    "火車",
    "火车",
    "地鐵",
    "地铁",
    "客車",
    "客车",
    "班車",
    "班车",
)
_STATION_CUES: tuple[str, ...] = (
    "station",
    "platform",
    "square",
    "terminal",
    "車站",
    "车站",
    "站台",
    "廣場",
    "广场",
    "月台",
)
_STREET_CUES: tuple[str, ...] = (
    "street",
    "traffic",
    "road",
    "city",
    "urban",
    "avenue",
    "街",
    "馬路",
    "马路",
    "城市",
    "市區",
    "市区",
)
_HARBOR_CUES: tuple[str, ...] = (
    "harbor",
    "harbour",
    "pier",
    "wharf",
    "ferry",
    "dock",
    "碼頭",
    "码头",
    "渡輪",
    "渡轮",
    "維港",
    "维港",
)
_CAFE_CUES: tuple[str, ...] = ("cafe", "café", "coffee", "tea house", "咖啡", "茶餐廳", "茶餐厅")
_FOREST_CUES: tuple[str, ...] = ("forest", "woods", "woodland", "森林", "樹林", "树林")
_OCEAN_CUES: tuple[str, ...] = ("ocean", "sea", "shore", "waves", "海邊", "海边", "海浪")
_FIRE_CUES: tuple[str, ...] = ("fireplace", "hearth", "壁爐", "壁炉", "爐火", "炉火")
_MARKET_CUES: tuple[str, ...] = ("market", "bazaar", "市場", "市场", "街市")
_TEMPLE_CUES: tuple[str, ...] = ("temple", "shrine", "寺", "廟", "庙", "祠")
_OFFICE_CUES: tuple[str, ...] = ("office", "cubicle", "辦公室", "办公室")
_LIBRARY_CUES: tuple[str, ...] = ("library", "archive", "圖書館", "图书馆")
_WIND_CUES: tuple[str, ...] = ("wind", "windy", "gust", "風", "风")
_NIGHT_CUES: tuple[str, ...] = ("night", "midnight", "夜晚", "夜裡", "夜里", "深夜")
_CONFRONT_CUES: tuple[str, ...] = (
    "confront",
    "accusation",
    "argue",
    "standoff",
    "shouted",
    "對峙",
    "对峙",
    "質問",
    "质问",
    "爭吵",
    "争吵",
    "罵",
    "骂",
)
_SAD_CUES: tuple[str, ...] = (
    "sad",
    "lonely",
    "weary",
    "irritated",
    "tear",
    "cry",
    "傷",
    "伤",
    "寂寞",
    "疲倦",
    "煩",
    "烦",
    "厭",
    "厌",
)
_WARM_CUES: tuple[str, ...] = ("warm", "smile", "kiss", "embrace", "溫柔", "温柔", "擁抱", "拥抱")
_CHASE_CUES: tuple[str, ...] = ("chase", "pursue", "running", "sprint", "追", "逃跑", "狂奔")
_FAREWELL_CUES: tuple[str, ...] = ("goodbye", "farewell", "parting", "再見", "再见", "離別", "离别")
_HOPE_CUES: tuple[str, ...] = ("hope", "relief", "希望", "放心")
_FESTIVAL_CUES: tuple[str, ...] = (
    "festival",
    "celebration",
    "parade",
    "節慶",
    "节庆",
    "慶典",
    "庆典",
)
_CHILD_CUES: tuple[str, ...] = ("childhood", "memory", "remembered", "童年", "回憶", "回忆")
_PASTORAL_CUES: tuple[str, ...] = (
    "countryside",
    "meadow",
    "village",
    "田野",
    "鄉村",
    "乡村",
    "農村",
)
_MYSTERY_CUES: tuple[str, ...] = ("mystery", "clue", "puzzle", "謎", "谜", "線索", "线索")


def catalog_bgm_tags() -> tuple[str, ...]:
    return tuple(
        str(item["canonical_tag"]) for item in SOUND_VAULT_SEED if item["asset_type"] == "bgm"
    )


def catalog_ambience_tags() -> tuple[str, ...]:
    return tuple(
        str(item["canonical_tag"])
        for item in SOUND_VAULT_SEED
        if item["asset_type"] == "ambience"
    )


def catalog_prompt_block() -> str:
    """Sound Vault vocabulary for the cached Fiction director prefix."""
    bgm_lines = [
        f"- {tag}: {_BGM_DESCRIPTIONS.get(tag, tag)}" for tag in catalog_bgm_tags()
    ]
    amb_lines = [
        f"- {tag}: {_AMBIENCE_DESCRIPTIONS.get(tag, tag)}" for tag in catalog_ambience_tags()
    ]
    return (
        "SOUND VAULT BGM CATALOG (scene_state.bgm_mood MUST be one of these tags):\n"
        + "\n".join(bgm_lines)
        + "\nSOUND VAULT AMBIENCE CATALOG (scene_state.ambience MUST be one of these tags, "
        "or null when no bed fits):\n"
        + "\n".join(amb_lines)
        + "\nMatch music and ambience to the current scene. Use rain_on_window only when "
        "rain is present. Use noir_tension only for noir, crime, or horror dread. "
        "When the location, weather, or dramatic situation changes, update bgm_mood and "
        "ambience even if that change happens inside the current chunk."
    )


def _contains_any(text: str, cues: Sequence[str]) -> bool:
    lowered = text.lower()
    for cue in cues:
        if cue.isascii():
            if re.search(rf"\b{re.escape(cue.lower())}\b", lowered):
                return True
        elif cue in text:
            return True
    return False


def scene_has_rain(text: str) -> bool:
    return _contains_any(text, _RAIN_CUES)


def scene_has_noir(text: str) -> bool:
    return _contains_any(text, _NOIR_CUES)


def _best_catalog_tag(query: str | None, tags: Sequence[str]) -> str | None:
    if not query or not str(query).strip():
        return None
    raw = str(query).strip()
    lowered = raw.lower().replace(" ", "_").replace("-", "_")
    for tag in tags:
        if lowered == tag or raw.lower() == tag:
            return tag
    ranked = sorted(tags, key=lambda tag: score_tag_match(raw, tag), reverse=True)
    if not ranked:
        return None
    best = ranked[0]
    if score_tag_match(raw, best) <= 0:
        return None
    return best


def normalize_bgm_tag(query: str | None) -> str | None:
    return _best_catalog_tag(query, catalog_bgm_tags())


def normalize_ambience_tag(query: str | None) -> str | None:
    return _best_catalog_tag(query, catalog_ambience_tags())


def persisted_audio_drama_scene_tags(
    *,
    soundscape_mode: str,
    scene_bgm_mood: str | None,
    scene_ambience: str | None,
) -> tuple[str | None, str | None]:
    """Persist director scene tags. Empty ambience stays empty; it never becomes rain."""
    if soundscape_mode != "audio_drama":
        return None, None
    bgm = normalize_bgm_tag(scene_bgm_mood) or DEFAULT_BGM_MOOD
    ambience = normalize_ambience_tag(scene_ambience)
    return bgm, ambience


@dataclass(frozen=True)
class SceneSoundscape:
    bgm_mood: str
    ambience: str | None
    location: str | None = None


def infer_scene_soundscape(
    text: str,
    *,
    prior_bgm: str | None = None,
    prior_ambience: str | None = None,
    prior_location: str | None = None,
) -> SceneSoundscape:
    """Pick catalog BGM/ambience from scene wording in English or Chinese."""
    blob = text or ""
    location = prior_location
    ambience: str | None = prior_ambience
    bgm = prior_bgm or DEFAULT_BGM_MOOD

    if _contains_any(blob, _VEHICLE_CUES):
        location = "vehicle interior"
        ambience = "office_hvac"
    elif _contains_any(blob, _STATION_CUES):
        location = "station square"
        ambience = "street_traffic"
    elif _contains_any(blob, _HARBOR_CUES):
        location = "harbor"
        ambience = "harbor_night"
    elif _contains_any(blob, _CAFE_CUES):
        location = "cafe"
        ambience = "cafe_interior"
    elif _contains_any(blob, _FOREST_CUES):
        location = "forest"
        ambience = "forest_night" if _contains_any(blob, _NIGHT_CUES) else "wind_in_trees"
    elif _contains_any(blob, _OCEAN_CUES):
        location = "shore"
        ambience = "ocean_shore"
    elif _contains_any(blob, _FIRE_CUES):
        location = "hearth room"
        ambience = "fireplace"
    elif _contains_any(blob, _MARKET_CUES):
        location = "market"
        ambience = "marketplace"
    elif _contains_any(blob, _TEMPLE_CUES):
        location = "temple"
        ambience = "temple_courtyard"
    elif _contains_any(blob, _LIBRARY_CUES):
        location = "library"
        ambience = "office_hvac"
    elif _contains_any(blob, _OFFICE_CUES):
        location = "office"
        ambience = "office_hvac"
    elif _contains_any(blob, _STREET_CUES):
        location = "city street"
        ambience = "street_traffic"
    elif _contains_any(blob, _WIND_CUES) or _contains_any(blob, _SNOW_CUES):
        ambience = "wind_in_trees"

    if scene_has_rain(blob):
        ambience = RAIN_AMBIENCE
    elif ambience == RAIN_AMBIENCE:
        if location == "vehicle interior":
            ambience = "office_hvac"
        elif location in {"station square", "city street"}:
            ambience = "street_traffic"
        elif _contains_any(blob, _SNOW_CUES) or _contains_any(blob, _WIND_CUES):
            ambience = "wind_in_trees"
        elif prior_ambience and prior_ambience != RAIN_AMBIENCE:
            ambience = prior_ambience
        else:
            ambience = None

    if scene_has_noir(blob):
        bgm = NOIR_BGM
    elif _contains_any(blob, _CHASE_CUES):
        bgm = "chase"
    elif _contains_any(blob, _CONFRONT_CUES):
        bgm = "court_intrigue"
    elif _contains_any(blob, _SNOW_CUES):
        bgm = "winter_quiet"
    elif _contains_any(blob, _FAREWELL_CUES):
        bgm = "farewell"
    elif _contains_any(blob, _FESTIVAL_CUES):
        bgm = "festival"
    elif _contains_any(blob, _CHILD_CUES):
        bgm = "childhood"
    elif _contains_any(blob, _LIBRARY_CUES):
        bgm = "library_dust"
    elif _contains_any(blob, _OCEAN_CUES):
        bgm = "ocean_swell"
    elif _contains_any(blob, _PASTORAL_CUES):
        bgm = "pastoral"
    elif _contains_any(blob, _WARM_CUES):
        bgm = "warm_intimate"
    elif _contains_any(blob, _SAD_CUES):
        bgm = "melancholy"
    elif _contains_any(blob, _HOPE_CUES):
        bgm = "hope"
    elif _contains_any(blob, _MYSTERY_CUES):
        bgm = "mystery"
    elif _contains_any(blob, _NIGHT_CUES) and _contains_any(blob, _STREET_CUES + _STATION_CUES):
        bgm = "urban_night"
    elif prior_bgm:
        bgm = prior_bgm
    else:
        bgm = DEFAULT_BGM_MOOD

    if bgm == NOIR_BGM and not scene_has_noir(blob):
        bgm = prior_bgm if prior_bgm and prior_bgm != NOIR_BGM else DEFAULT_BGM_MOOD
    if ambience == RAIN_AMBIENCE and not scene_has_rain(blob):
        ambience = None

    return SceneSoundscape(bgm_mood=bgm, ambience=ambience, location=location)


def _choose_line_tags(*, window: str, inferred: SceneSoundscape) -> tuple[str, str | None]:
    """Prefer scene-local catalog matches so one chunk mood cannot stamp every line."""
    bgm = inferred.bgm_mood
    ambience = inferred.ambience
    if ambience == RAIN_AMBIENCE and not scene_has_rain(window):
        ambience = None
    if bgm == NOIR_BGM and not scene_has_noir(window):
        bgm = DEFAULT_BGM_MOOD
    return bgm or DEFAULT_BGM_MOOD, ambience


def apply_line_soundscapes(
    *,
    line_texts: Sequence[str],
    directed: Sequence[FictionDirectedLine],
    scene_state: SceneState,
    prior_state: SceneState | None = None,
) -> tuple[list[FictionDirectedLine], SceneState]:
    """Assign catalog BGM/ambience per line so scene changes can land inside a chunk."""
    prior = prior_state or SceneState()
    assigned: list[FictionDirectedLine] = []
    last_bgm = normalize_bgm_tag(prior.bgm_mood)
    last_amb = normalize_ambience_tag(prior.ambience)
    last_location = prior.location if prior.location != "Unknown" else None
    history: list[str] = []
    if last_location:
        history.append(last_location)

    for text, directive in zip(line_texts, directed, strict=True):
        history.append(text)
        rolling = " ".join(history[-4:])
        inferred = infer_scene_soundscape(
            rolling or text,
            prior_bgm=last_bgm,
            prior_ambience=last_amb,
            prior_location=last_location,
        )
        bgm, ambience = _choose_line_tags(window=rolling or text, inferred=inferred)
        assigned.append(
            directive.model_copy(update={"scene_bgm_mood": bgm, "scene_ambience": ambience})
        )
        last_bgm = bgm
        last_amb = ambience
        if inferred.location:
            last_location = inferred.location

    updated_state = scene_state.model_copy(
        update={
            "bgm_mood": last_bgm or scene_state.bgm_mood or DEFAULT_BGM_MOOD,
            "ambience": last_amb,
            "location": last_location or scene_state.location,
        }
    )
    return assigned, updated_state
