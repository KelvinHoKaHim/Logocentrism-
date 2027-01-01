"""Scene-matched BGM and ambience selection against the curated Sound Vault catalog."""

from __future__ import annotations

import re
from collections.abc import Collection, Sequence
from dataclasses import dataclass

from app.db.seed import SOUND_VAULT_SEED
from app.services.director.schemas import FictionDirectedLine, SceneState
from app.services.sound_vault import score_tag_match
from app.services.storage import StorageBackend, sound_vault_key

DEFAULT_BGM_MOOD = "calm_reflection"
RAIN_AMBIENCE = "rain_on_window"
NOIR_BGM = "noir_tension"
FAREWELL_BGM = "farewell"
CONFRONT_BGM = "court_intrigue"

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

_RAIN_RE = re.compile(
    r"\b(?:rain|rainy|raining|drizzle|downpour|raindrops?)\b|"
    r"下雨|雨點|雨点|雨聲|雨声|夜雨|落雨|大雨|細雨|细雨|雨",
    re.IGNORECASE,
)
_SNOW_RE = re.compile(
    r"\b(?:snow|snowy|winter)\b|下雪|冬天|冬季|雪",
    re.IGNORECASE,
)
_NOIR_RE = re.compile(
    r"\b(?:noir|horror|corpse|murder|stalk|surveillance|dread)\b|"
    r"屍體|尸体|謀殺|谋杀|兇案|凶案|跟蹤|跟踪|恐怖",
    re.IGNORECASE,
)
_STATION_RE = re.compile(
    r"\b(?:station|platform|terminal)\b|"
    r"火車站|火车站|車站|车站|站台|月台|廣場|广场",
    re.IGNORECASE,
)
_VEHICLE_RE = re.compile(
    r"\b(?:bus|train|vehicle|carriage|cabin|coach|subway|metro)\b|"
    r"車上|车上|車廂|车厢|車窗|车窗|巴士|地鐵|地铁|"
    r"火車(?!站)|火车(?!站)|客車|客车|班車|班车|"
    r"車已經開|车已经开|坐車|坐车|下車|下车",
    re.IGNORECASE,
)
_HARBOR_RE = re.compile(
    r"\b(?:harbor|harbour|pier|wharf|ferry|dock)\b|碼頭|码头|渡輪|渡轮|維港|维港",
    re.IGNORECASE,
)
_CAFE_RE = re.compile(r"\b(?:cafe|café|coffee)\b|咖啡|茶餐廳|茶餐厅", re.IGNORECASE)
_FOREST_RE = re.compile(r"\b(?:forest|woods|woodland)\b|森林|樹林|树林", re.IGNORECASE)
_OCEAN_RE = re.compile(r"\b(?:ocean|shore|waves)\b|海邊|海边|海浪", re.IGNORECASE)
_FIRE_RE = re.compile(r"\b(?:fireplace|hearth)\b|壁爐|壁炉|爐火|炉火", re.IGNORECASE)
_MARKET_RE = re.compile(r"\b(?:market|bazaar)\b|市場|市场|街市", re.IGNORECASE)
_TEMPLE_RE = re.compile(r"\b(?:temple|shrine)\b|寺|廟|庙", re.IGNORECASE)
_OFFICE_RE = re.compile(r"\b(?:office|cubicle)\b|辦公室|办公室", re.IGNORECASE)
_LIBRARY_RE = re.compile(r"\b(?:library|archive)\b|圖書館|图书馆", re.IGNORECASE)
_STREET_RE = re.compile(
    r"\b(?:street|traffic|avenue)\b|馬路|马路|市區|市区",
    re.IGNORECASE,
)
_WIND_RE = re.compile(
    r"\b(?:wind|windy|gust)\b|"
    r"颳風|刮风|大風|大风|寒風|寒风|冷風|冷风|風吹|风吹|起風|起风|"
    r"風(?!景|光)|风(?!景|光)",
    re.IGNORECASE,
)
_NIGHT_RE = re.compile(r"\b(?:night|midnight)\b|夜晚|夜裡|夜里|深夜", re.IGNORECASE)
_CONFRONT_RE = re.compile(
    r"\b(?:confront|accusation|argue|standoff|shouted)\b|"
    r"對峙|对峙|質問|质问|爭吵|争吵",
    re.IGNORECASE,
)
_SAD_RE = re.compile(
    r"\b(?:lonely|weary|tear|tears)\b|寂寞|疲倦|傷心|伤心",
    re.IGNORECASE,
)
_WARM_RE = re.compile(r"\b(?:smile|kiss|embrace)\b|溫柔|温柔|擁抱|拥抱", re.IGNORECASE)
_CHASE_RE = re.compile(r"\b(?:chase|pursue|sprint)\b|逃跑|狂奔", re.IGNORECASE)
_FAREWELL_RE = re.compile(
    r"\b(?:goodbye|farewell|parting)\b|再見(?!面)|再见(?!面)|離別|离别",
    re.IGNORECASE,
)
_HOPE_RE = re.compile(r"\b(?:hope|relief)\b|放心", re.IGNORECASE)
_FESTIVAL_RE = re.compile(r"\b(?:festival|celebration|parade)\b|節慶|节庆|慶典|庆典", re.IGNORECASE)
_CHILD_RE = re.compile(r"\b(?:childhood|remembered)\b|童年|回憶|回忆", re.IGNORECASE)
_PASTORAL_RE = re.compile(
    r"\b(?:countryside|meadow|village)\b|田野|鄉村|乡村|農村",
    re.IGNORECASE,
)
_MYSTERY_RE = re.compile(r"\b(?:mystery|clue|puzzle)\b|線索|线索", re.IGNORECASE)
_DEPART_VEHICLE_RE = re.compile(r"下車|下车|出站|走出車站|走出车站")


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


def available_ambience_tags(storage: StorageBackend) -> frozenset[str]:
    """Return ambience tags whose WAV objects actually exist in storage."""
    found: list[str] = []
    for tag in catalog_ambience_tags():
        if storage.object_exists(sound_vault_key("ambience", tag)):
            found.append(tag)
    return frozenset(found)


def catalog_prompt_block(*, available_ambience: Collection[str] | None = None) -> str:
    """Sound Vault vocabulary for the cached Fiction director prefix."""
    bgm_lines = [
        f"- {tag}: {_BGM_DESCRIPTIONS.get(tag, tag)}" for tag in catalog_bgm_tags()
    ]
    ambience_tags = (
        [tag for tag in catalog_ambience_tags() if tag in available_ambience]
        if available_ambience is not None
        else list(catalog_ambience_tags())
    )
    amb_lines = [
        f"- {tag}: {_AMBIENCE_DESCRIPTIONS.get(tag, tag)}" for tag in ambience_tags
    ]
    ambience_header = (
        "SOUND VAULT AMBIENCE CATALOG (scene_state.ambience MUST be one of these tags, "
        "or null when no bed fits or the WAV is unavailable):\n"
    )
    if not amb_lines:
        ambience_header += "- (none available; leave ambience null)\n"
    return (
        "SOUND VAULT BGM CATALOG (scene_state.bgm_mood MUST be one of these tags):\n"
        + "\n".join(bgm_lines)
        + "\n"
        + ambience_header
        + "\n".join(amb_lines)
        + "\nMatch music and ambience to the current scene. Use rain_on_window only when "
        "rain is present. Use noir_tension only for noir, crime, or horror dread. "
        "Leave ambience null when no matching bed is available. "
        "When the location, weather, or dramatic situation changes, update bgm_mood and "
        "ambience even if that change happens inside the current chunk."
    )


def scene_has_rain(text: str) -> bool:
    return _RAIN_RE.search(text or "") is not None


def scene_has_noir(text: str) -> bool:
    return _NOIR_RE.search(text or "") is not None


def scene_has_farewell(text: str) -> bool:
    return _FAREWELL_RE.search(text or "") is not None


def scene_has_confrontation(text: str) -> bool:
    return _CONFRONT_RE.search(text or "") is not None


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


def _filter_available_ambience(
    tag: str | None,
    available_ambience: Collection[str] | None,
) -> str | None:
    if tag is None:
        return None
    if available_ambience is not None and tag not in available_ambience:
        return None
    return tag


def persisted_audio_drama_scene_tags(
    *,
    soundscape_mode: str,
    scene_bgm_mood: str | None,
    scene_ambience: str | None,
    available_ambience: Collection[str] | None = None,
) -> tuple[str | None, str | None]:
    """Persist director scene tags. Empty or unavailable ambience stays empty."""
    if soundscape_mode != "audio_drama":
        return None, None
    bgm = normalize_bgm_tag(scene_bgm_mood) or DEFAULT_BGM_MOOD
    ambience = _filter_available_ambience(
        normalize_ambience_tag(scene_ambience),
        available_ambience,
    )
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

    if _STATION_RE.search(blob) or _DEPART_VEHICLE_RE.search(blob):
        location = "station square"
        ambience = "street_traffic"
    elif _VEHICLE_RE.search(blob):
        location = "vehicle interior"
        ambience = "office_hvac"
    elif _HARBOR_RE.search(blob):
        location = "harbor"
        ambience = "harbor_night"
    elif _CAFE_RE.search(blob):
        location = "cafe"
        ambience = "cafe_interior"
    elif _FOREST_RE.search(blob):
        location = "forest"
        ambience = "forest_night" if _NIGHT_RE.search(blob) else "wind_in_trees"
    elif _OCEAN_RE.search(blob):
        location = "shore"
        ambience = "ocean_shore"
    elif _FIRE_RE.search(blob):
        location = "hearth room"
        ambience = "fireplace"
    elif _MARKET_RE.search(blob):
        location = "market"
        ambience = "marketplace"
    elif _TEMPLE_RE.search(blob):
        location = "temple"
        ambience = "temple_courtyard"
    elif _LIBRARY_RE.search(blob):
        location = "library"
        ambience = "office_hvac"
    elif _OFFICE_RE.search(blob):
        location = "office"
        ambience = "office_hvac"
    elif _STREET_RE.search(blob) and prior_location != "vehicle interior":
        location = "city street"
        ambience = "street_traffic"
    elif (_WIND_RE.search(blob) or _SNOW_RE.search(blob)) and prior_location != "vehicle interior":
        ambience = "wind_in_trees"

    if scene_has_rain(blob):
        ambience = RAIN_AMBIENCE
    elif ambience == RAIN_AMBIENCE:
        if location == "vehicle interior":
            ambience = "office_hvac"
        elif location in {"station square", "city street"}:
            ambience = "street_traffic"
        elif _SNOW_RE.search(blob) or _WIND_RE.search(blob):
            ambience = "wind_in_trees"
        elif prior_ambience and prior_ambience != RAIN_AMBIENCE:
            ambience = prior_ambience
        else:
            ambience = None

    if scene_has_noir(blob):
        bgm = NOIR_BGM
    elif _CHASE_RE.search(blob):
        bgm = "chase"
    elif scene_has_confrontation(blob):
        bgm = CONFRONT_BGM
    elif _SNOW_RE.search(blob):
        bgm = "winter_quiet"
    elif scene_has_farewell(blob):
        bgm = FAREWELL_BGM
    elif _FESTIVAL_RE.search(blob):
        bgm = "festival"
    elif _CHILD_RE.search(blob):
        bgm = "childhood"
    elif _LIBRARY_RE.search(blob):
        bgm = "library_dust"
    elif _OCEAN_RE.search(blob):
        bgm = "ocean_swell"
    elif _PASTORAL_RE.search(blob):
        bgm = "pastoral"
    elif _WARM_RE.search(blob):
        bgm = "warm_intimate"
    elif _SAD_RE.search(blob):
        bgm = "melancholy"
    elif _HOPE_RE.search(blob):
        bgm = "hope"
    elif _MYSTERY_RE.search(blob):
        bgm = "mystery"
    elif _NIGHT_RE.search(blob) and (_STREET_RE.search(blob) or _STATION_RE.search(blob)):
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


def _bgm_fits_scene(tag: str, window: str, *, carried_bgm: str | None) -> bool:
    if tag == NOIR_BGM and not scene_has_noir(window):
        return False
    if tag == FAREWELL_BGM and not scene_has_farewell(window):
        return False
    if tag == CONFRONT_BGM and not scene_has_confrontation(window) and carried_bgm != CONFRONT_BGM:
        return False
    return True


def _ambience_fits_scene(tag: str | None, window: str) -> bool:
    if tag == RAIN_AMBIENCE and not scene_has_rain(window):
        return False
    windy = _WIND_RE.search(window) is not None
    snowy = _SNOW_RE.search(window) is not None
    if tag == "wind_in_trees" and not windy and not snowy:
        return False
    return True


def _scene_changed(line_text: str, inferred: SceneSoundscape, carried_location: str | None) -> bool:
    if inferred.location and carried_location and inferred.location != carried_location:
        return True
    if (
        scene_has_confrontation(line_text)
        or scene_has_rain(line_text)
        or _SNOW_RE.search(line_text)
    ):
        return True
    if scene_has_farewell(line_text):
        return True
    return False


def apply_line_soundscapes(
    *,
    line_texts: Sequence[str],
    directed: Sequence[FictionDirectedLine],
    scene_state: SceneState,
    prior_state: SceneState | None = None,
    available_ambience: Collection[str] | None = None,
) -> tuple[list[FictionDirectedLine], SceneState]:
    """Keep fitting director catalog tags; infer only as fallback or scene-change aid."""
    prior = prior_state or SceneState()
    assigned: list[FictionDirectedLine] = []
    director_bgm = normalize_bgm_tag(scene_state.bgm_mood) or normalize_bgm_tag(prior.bgm_mood)
    director_amb = normalize_ambience_tag(
        scene_state.ambience if scene_state.ambience is not None else prior.ambience
    )
    last_bgm = director_bgm
    last_amb = _filter_available_ambience(director_amb, available_ambience)
    last_location = (
        scene_state.location
        if scene_state.location and scene_state.location != "Unknown"
        else (prior.location if prior.location != "Unknown" else None)
    )
    history: list[str] = []

    for text, directive in zip(line_texts, directed, strict=True):
        history.append(text)
        rolling = " ".join(history[-4:])
        inferred = infer_scene_soundscape(
            rolling or text,
            prior_bgm=last_bgm,
            prior_ambience=last_amb,
            prior_location=last_location,
        )
        line_bgm = normalize_bgm_tag(directive.scene_bgm_mood) or director_bgm
        line_amb = normalize_ambience_tag(
            directive.scene_ambience
            if directive.scene_ambience is not None
            else director_amb
        )
        changed = _scene_changed(text, inferred, last_location)

        if (
            line_bgm
            and _bgm_fits_scene(line_bgm, rolling, carried_bgm=last_bgm)
            and not changed
        ):
            bgm = line_bgm
        elif changed and inferred.bgm_mood:
            bgm = inferred.bgm_mood
        elif line_bgm and _bgm_fits_scene(line_bgm, rolling, carried_bgm=last_bgm):
            bgm = line_bgm
        else:
            bgm = inferred.bgm_mood or last_bgm or DEFAULT_BGM_MOOD

        if bgm == NOIR_BGM and not scene_has_noir(rolling):
            bgm = inferred.bgm_mood if inferred.bgm_mood != NOIR_BGM else DEFAULT_BGM_MOOD
        if bgm == FAREWELL_BGM and not scene_has_farewell(rolling):
            bgm = inferred.bgm_mood if inferred.bgm_mood != FAREWELL_BGM else DEFAULT_BGM_MOOD

        if (
            line_amb
            and _ambience_fits_scene(line_amb, rolling)
            and not changed
        ):
            ambience = line_amb
        elif changed:
            ambience = inferred.ambience
        elif line_amb and _ambience_fits_scene(line_amb, rolling):
            ambience = line_amb
        else:
            ambience = inferred.ambience if inferred.ambience is not None else last_amb

        if ambience == RAIN_AMBIENCE and not scene_has_rain(rolling):
            ambience = None
        ambience = _filter_available_ambience(ambience, available_ambience)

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
