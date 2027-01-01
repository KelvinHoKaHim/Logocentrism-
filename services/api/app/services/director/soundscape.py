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
        "SOUND VAULT BGM CATALOG (scene_state.bgm_mood and each line's scene_bgm_mood "
        "MUST be one of these tags):\n"
        + "\n".join(bgm_lines)
        + "\n"
        + ambience_header.replace(
            "scene_state.ambience",
            "scene_state.ambience and each line's scene_ambience",
        )
        + "\n".join(amb_lines)
        + "\nMatch music and ambience to the current scene. Emit scene_bgm_mood and "
        "scene_ambience on every directed line. Keep the previous line's tags while the "
        "scene continues, including across chunk boundaries. Change those tags when the "
        "location, weather, or dramatic situation changes, even if that change happens "
        "inside the current chunk and even if the line has no stock confrontation keywords. "
        "Do not change the bed for a brief mood word or a single reflective sentence. "
        "Keep the same scene music until the scene itself changes. "
        "Use rain_on_window only when rain is present. Use noir_tension only for noir, "
        "crime, or horror dread. Leave ambience null when no matching bed is available."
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


def _fallback_bgm(rolling: str, carried_bgm: str | None) -> str:
    if carried_bgm and carried_bgm != NOIR_BGM:
        return carried_bgm
    if _SNOW_RE.search(rolling or ""):
        return "winter_quiet"
    return DEFAULT_BGM_MOOD


def _guard_bgm(tag: str | None, rolling: str, *, carried_bgm: str | None) -> str:
    chosen = tag or carried_bgm or DEFAULT_BGM_MOOD
    if chosen == NOIR_BGM and not scene_has_noir(rolling):
        return _fallback_bgm(rolling, carried_bgm)
    return chosen


def _guard_ambience(
    tag: str | None,
    rolling: str,
    *,
    available_ambience: Collection[str] | None,
) -> str | None:
    ambience = tag
    if ambience == RAIN_AMBIENCE and not scene_has_rain(rolling):
        ambience = None
    return _filter_available_ambience(ambience, available_ambience)


# Catalog roles for continuity. These classify director tags; they do not read line text.
_SCENE_BEDS = frozenset(
    {
        "winter_quiet",
        "urban_night",
        "pastoral",
        "ocean_swell",
        "library_dust",
        "mystery",
    }
)
_DRAMATIC_BEDS = frozenset(
    {
        "court_intrigue",
        "storm_build",
        "chase",
        "farewell",
        "festival",
        "noir_tension",
    }
)
_COLOR_BEDS = frozenset(
    {
        "melancholy",
        "calm_reflection",
        "warm_intimate",
        "hope",
        "childhood",
    }
)
_MIN_SCENE_HOLD = 3
_MIN_COLOR_HOLD = 5
_MIN_BED_LINES = 5
_MIN_CHAPTER_FOR_BED_LENGTH = 25
_FLIP_BACK_MAX = 4
_MIN_AMBIENCE_HOLD = 3


def _run_end(tags: Sequence[str | None], start: int) -> int:
    tag = tags[start]
    end = start + 1
    while end < len(tags) and tags[end] == tag:
        end += 1
    return end


def _accept_bgm_change(
    current: str,
    proposed: str,
    *,
    run: int,
    returns_to_current: bool,
    reaches_end: bool,
) -> bool:
    if proposed == current:
        return True
    # A scene bed such as winter_quiet stays through later color-mood lines.
    if current in _SCENE_BEDS and proposed in _COLOR_BEDS:
        return False
    # A held scene or dramatic change is real even if later lines fall back to a color mood.
    if proposed in _SCENE_BEDS or proposed in _DRAMATIC_BEDS:
        return run >= _MIN_SCENE_HOLD or (reaches_end and run >= 1)
    # A dramatic bed lasts through that scene, then yields when the director
    # stays on a different fitting bed for a sustained stretch.
    if current in _DRAMATIC_BEDS:
        if returns_to_current and run <= _FLIP_BACK_MAX:
            return False
        return run >= _MIN_COLOR_HOLD
    if returns_to_current and run <= _FLIP_BACK_MAX:
        return False
    return run >= _MIN_COLOR_HOLD


def _accept_ambience_change(
    current: str | None,
    proposed: str | None,
    *,
    run: int,
    returns_to_current: bool,
    reaches_end: bool,
) -> bool:
    if proposed == current:
        return True
    if returns_to_current and run <= _FLIP_BACK_MAX:
        return False
    return run >= _MIN_AMBIENCE_HOLD or (reaches_end and run >= 1)


def _surrounding_bed(
    tag: str,
    previous: tuple[int, int, str] | None,
    following: tuple[int, int, str] | None,
) -> str:
    if previous is None and following is None:
        return tag
    if previous is None:
        return following[2]
    if following is None:
        return previous[2]
    previous_tag = previous[2]
    following_tag = following[2]
    if previous_tag == following_tag:
        return previous_tag
    previous_len = previous[1] - previous[0]
    following_len = following[1] - following[0]
    # A too-short dramatic sting joins the neighboring dramatic scene.
    if tag in _DRAMATIC_BEDS and following_tag in _DRAMATIC_BEDS:
        return following_tag
    if tag in _DRAMATIC_BEDS and previous_tag in _DRAMATIC_BEDS:
        return previous_tag
    return previous_tag if previous_len >= following_len else following_tag


def enforce_minimum_bed_length(
    tags: Sequence[str],
    *,
    min_lines: int = _MIN_BED_LINES,
) -> list[str]:
    """Replace a too-short bed with the surrounding scene underscore."""
    if len(tags) < _MIN_CHAPTER_FOR_BED_LENGTH:
        return list(tags)
    smoothed = list(tags)
    changed = True
    while changed:
        changed = False
        runs: list[tuple[int, int, str]] = []
        index = 0
        while index < len(smoothed):
            end = _run_end(smoothed, index)
            runs.append((index, end, smoothed[index]))
            index = end
        if len(runs) <= 1:
            break
        for run_index, (start, end, tag) in enumerate(runs):
            if end - start >= min_lines:
                continue
            previous = runs[run_index - 1] if run_index > 0 else None
            following = runs[run_index + 1] if run_index + 1 < len(runs) else None
            replacement = _surrounding_bed(tag, previous, following)
            if replacement == tag:
                continue
            for cursor in range(start, end):
                smoothed[cursor] = replacement
            changed = True
            break
    return smoothed


def smooth_bgm_sequence(proposed: Sequence[str]) -> list[str]:
    """Hold a scene bed through isolated director flip-backs."""
    if not proposed:
        return []
    smoothed = [proposed[0]] * len(proposed)
    current = proposed[0]
    index = 0
    while index < len(proposed):
        tag = proposed[index]
        end = _run_end(proposed, index)
        run = end - index
        if tag == current:
            for cursor in range(index, end):
                smoothed[cursor] = current
            index = end
            continue
        accept = _accept_bgm_change(
            current,
            tag,
            run=run,
            returns_to_current=end < len(proposed) and proposed[end] == current,
            reaches_end=end == len(proposed),
        )
        chosen = tag if accept else current
        for cursor in range(index, end):
            smoothed[cursor] = chosen
        if accept:
            current = tag
        index = end
    return enforce_minimum_bed_length(smoothed)


def smooth_ambience_sequence(proposed: Sequence[str | None]) -> list[str | None]:
    """Hold ambience through isolated director flip-backs."""
    if not proposed:
        return []
    smoothed: list[str | None] = [proposed[0]] * len(proposed)
    current = proposed[0]
    index = 0
    while index < len(proposed):
        tag = proposed[index]
        end = _run_end(proposed, index)
        run = end - index
        if tag == current:
            for cursor in range(index, end):
                smoothed[cursor] = current
            index = end
            continue
        accept = _accept_ambience_change(
            current,
            tag,
            run=run,
            returns_to_current=end < len(proposed) and proposed[end] == current,
            reaches_end=end == len(proposed),
        )
        chosen = tag if accept else current
        for cursor in range(index, end):
            smoothed[cursor] = chosen
        if accept:
            current = tag
        index = end
    return smoothed


def smooth_chapter_soundscapes(
    directed: Sequence[FictionDirectedLine],
) -> list[FictionDirectedLine]:
    """Keep director scene judgment, then smooth short bed flip-backs across the chapter."""
    if not directed:
        return []
    bgm = smooth_bgm_sequence(
        [line.scene_bgm_mood or DEFAULT_BGM_MOOD for line in directed]
    )
    ambience = smooth_ambience_sequence([line.scene_ambience for line in directed])
    return [
        line.model_copy(update={"scene_bgm_mood": mood, "scene_ambience": bed})
        for line, mood, bed in zip(directed, bgm, ambience, strict=True)
    ]


def apply_line_soundscapes(
    *,
    line_texts: Sequence[str],
    directed: Sequence[FictionDirectedLine],
    scene_state: SceneState,
    prior_state: SceneState | None = None,
    available_ambience: Collection[str] | None = None,
) -> tuple[list[FictionDirectedLine], SceneState]:
    """Keep director catalog tags; carry continuing-scene music across lines and chunks."""
    prior = prior_state or SceneState()
    assigned: list[FictionDirectedLine] = []
    chunk_bgm = normalize_bgm_tag(scene_state.bgm_mood)
    chunk_amb = normalize_ambience_tag(scene_state.ambience)
    last_bgm = normalize_bgm_tag(prior.bgm_mood)
    last_amb = _filter_available_ambience(
        normalize_ambience_tag(prior.ambience),
        available_ambience,
    )
    last_location = (
        prior.location
        if prior.location and prior.location != "Unknown"
        else (
            scene_state.location
            if scene_state.location and scene_state.location != "Unknown"
            else None
        )
    )
    history: list[str] = []

    for text, directive in zip(line_texts, directed, strict=True):
        history.append(text)
        rolling = " ".join(history[-4:])
        line_bgm = normalize_bgm_tag(directive.scene_bgm_mood)
        line_amb_emitted = directive.scene_ambience is not None
        line_amb = normalize_ambience_tag(directive.scene_ambience)

        if line_bgm:
            bgm = line_bgm
        elif last_bgm:
            bgm = last_bgm
        elif chunk_bgm:
            bgm = chunk_bgm
        else:
            bgm = DEFAULT_BGM_MOOD

        # Weather onset fallback only when the director omitted a per-line tag.
        if line_bgm is None and _SNOW_RE.search(text or ""):
            bgm = "winter_quiet"

        bgm = _guard_bgm(bgm, rolling, carried_bgm=last_bgm)

        if line_amb_emitted:
            ambience = line_amb
        elif last_bgm is not None:
            ambience = last_amb
        else:
            ambience = chunk_amb
        ambience = _guard_ambience(
            ambience,
            rolling,
            available_ambience=available_ambience,
        )

        assigned.append(
            directive.model_copy(update={"scene_bgm_mood": bgm, "scene_ambience": ambience})
        )
        last_bgm = bgm
        last_amb = ambience

    updated_state = scene_state.model_copy(
        update={
            "bgm_mood": last_bgm or scene_state.bgm_mood or DEFAULT_BGM_MOOD,
            "ambience": last_amb,
            "location": last_location or scene_state.location,
        }
    )
    return assigned, updated_state
