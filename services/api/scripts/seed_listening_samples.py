"""Idempotently seed real spoken multi-chapter sample audiobooks into Supabase + R2.

Usage (from repo root):
  set -a && source .env && set +a
  PYTHONPATH=services/api services/api/.venv/bin/python -m scripts.seed_listening_samples
"""

from __future__ import annotations

import asyncio
import os
import tempfile
import uuid
from pathlib import Path
from typing import Any

from ebooklib import epub
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config import Settings
from app.db.demo_seed import DEMO_BOOK_ID, DEMO_OWNER_USER_ID
from app.db.models import Book, Chapter, Character, ScriptLine, Voice
from app.db.seed import seed_starter_voices
from app.db.session import create_db_engine
from app.services.audio_master import export_m4b, re_stitch_chapter
from app.services.starter_pack import bootstrap_neural_starter_voices_and_demo
from app.services.storage import R2StorageBackend, clip_cache_key, upload_source_key
from app.services.tts import EdgeTTSProvider, EmotionClipConfig, VoiceConfig
from app.services.tts.base import compute_clip_hash

SAMPLE_MODEL_VERSION = "neural-edge-2.0"
SMOKE_BOOK_ID = uuid.UUID("009f2d29-1f3b-4afd-8c2c-a12b2e79283c")

ARTHUR_VOICE_ID = uuid.UUID("00000000-0000-4000-8000-000000000101")
CLARA_VOICE_ID = uuid.UUID("00000000-0000-4000-8000-000000000102")
CHI_YUEN_VOICE_ID = uuid.UUID("00000000-0000-4000-8000-000000000103")
HIU_TUNG_VOICE_ID = uuid.UUID("00000000-0000-4000-8000-000000000104")
MINGXUAN_VOICE_ID = uuid.UUID("00000000-0000-4000-8000-000000000105")
WANQING_VOICE_ID = uuid.UUID("00000000-0000-4000-8000-000000000106")


def _sid(book_tag: str, suffix: str) -> uuid.UUID:
    return uuid.uuid5(uuid.NAMESPACE_URL, f"audiobook-studio:{book_tag}:{suffix}")


def _build_epub_bytes(
    *,
    book_id: uuid.UUID,
    title: str,
    author: str,
    lang: str,
    chapters: list[dict[str, Any]],
) -> bytes:
    book = epub.EpubBook()
    book.set_identifier(str(book_id))
    book.set_title(title)
    book.set_language(lang)
    book.add_author(author)

    spine: list[Any] = ["nav"]
    toc: list[Any] = []
    for idx, ch in enumerate(chapters):
        paras = "\n".join(f"<p>{line['text']}</p>" for line in ch["lines"])
        item = epub.EpubHtml(
            title=ch["title"],
            file_name=f"chap_{idx + 1}.xhtml",
            lang=lang,
        )
        item.content = f"<h1>{ch['title']}</h1>\n{paras}"
        book.add_item(item)
        spine.append(item)
        toc.append(item)

    book.toc = toc
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = spine
    with tempfile.TemporaryDirectory() as tmpdir:
        out_path = Path(tmpdir) / "sample.epub"
        epub.write_epub(str(out_path), book)
        return out_path.read_bytes()


SAMPLE_BOOKS: list[dict[str, Any]] = [
    {
        "tag": "scandal-bohemia",
        "id": uuid.UUID("00000000-0000-4000-8000-00000000d002"),
        "title": "Sherlock Holmes: A Scandal in Bohemia",
        "author": "Arthur Conan Doyle",
        "mode": "fiction",
        "primary_lang": "en",
        "cantonese_register": None,
        "characters": [
            {
                "key": "narrator",
                "canonical_name": "Narrator",
                "aliases": ["Dr. Watson"],
                "is_narrator": True,
                "bio_text": (
                    "Chronicler of Baker Street recounting the remarkable evening of March 1888."
                ),
                "vocal_traits_json": {"delivery_style": "classic_documentary"},
                "assigned_voice_id": ARTHUR_VOICE_ID,
                "match_reason": (
                    "Matched Arthur Pendelton: mature British baritone for classic fiction."
                ),
            },
            {
                "key": "irene",
                "canonical_name": "Irene Adler",
                "aliases": ["The Woman"],
                "is_narrator": False,
                "bio_text": (
                    "Resourceful contralto and adventuress who outwitted Sherlock Holmes."
                ),
                "vocal_traits_json": {
                    "gender": "female",
                    "age_group": "young",
                    "timbre_tags": ["clear", "poised"],
                },
                "assigned_voice_id": CLARA_VOICE_ID,
                "match_reason": "Matched Clara Vance: articulate, expressive female voice.",
            },
            {
                "key": "visitor",
                "canonical_name": "Count von Kramm",
                "aliases": ["the masked gentleman"],
                "is_narrator": False,
                "bio_text": (
                    "An imposing noble visitor guarding a royal secret behind a black velvet mask."
                ),
                "vocal_traits_json": {
                    "gender": "male",
                    "age_group": "middle_aged",
                    "timbre_tags": ["resonant", "tense"],
                },
                "assigned_voice_id": MINGXUAN_VOICE_ID,
                "match_reason": "Distinct deeper register contrasting with the narrator.",
            },
        ],
        "chapters": [
            {
                "title": "Chapter 1: A Masked Visitor on Baker Street",
                "heading_path": "Chapter 1: A Masked Visitor",
                "rolling_summary": (
                    "A masked visitor arrives at 221B Baker Street seeking help recovering "
                    "a compromising photograph from Irene Adler."
                ),
                "lines": [
                    (
                        "narrator",
                        "neutral",
                        "en",
                        1.0,
                        500,
                        "To Sherlock Holmes she is always the woman, eclipsing every other name.",
                    ),
                    (
                        "narrator",
                        "neutral",
                        "en",
                        0.98,
                        450,
                        (
                            "Late one March evening, a tall figure in a fur-trimmed cloak "
                            "stepped into the warm glow of Baker Street."
                        ),
                    ),
                    (
                        "visitor",
                        "tense",
                        "en",
                        0.97,
                        450,
                        (
                            "You may address me as Count von Kramm, a Bohemian nobleman "
                            "faced with a most delicate crisis."
                        ),
                    ),
                    (
                        "narrator",
                        "neutral",
                        "en",
                        1.0,
                        420,
                        (
                            "Holmes laced his fingers beneath his chin and studied the "
                            "visitor's boots before replying a single word."
                        ),
                    ),
                    (
                        "visitor",
                        "tense",
                        "en",
                        1.02,
                        480,
                        (
                            "Five years ago in Warsaw, I made the acquaintance of the "
                            "well-known adventuress, Miss Irene Adler."
                        ),
                    ),
                    (
                        "narrator",
                        "neutral",
                        "en",
                        0.98,
                        450,
                        (
                            "There was a photograph, taken on cabinet paper, that could "
                            "shake the foundations of an entire royal marriage."
                        ),
                    ),
                    (
                        "visitor",
                        "sad",
                        "en",
                        0.96,
                        520,
                        (
                            "Twice we broke in, twice we searched her luggage, and twice "
                            "we came away completely empty-handed."
                        ),
                    ),
                    (
                        "narrator",
                        "warm",
                        "en",
                        1.0,
                        460,
                        (
                            "Holmes smiled faintly at the thought of a rival worth "
                            "measuring his wits against."
                        ),
                    ),
                    (
                        "narrator",
                        "neutral",
                        "en",
                        1.0,
                        650,
                        (
                            "By dawn the fog had cleared over Regent's Park, and the "
                            "investigation of Briony Lodge had begun."
                        ),
                    ),
                ],
            },
            {
                "title": "Chapter 2: Irene Adler's Countermove",
                "heading_path": "Chapter 2: Irene Adler's Countermove",
                "rolling_summary": (
                    "Holmes uncovers the hiding place in Briony Lodge, only to find "
                    "Irene Adler has left London with the photograph and a letter."
                ),
                "lines": [
                    (
                        "narrator",
                        "neutral",
                        "en",
                        1.0,
                        480,
                        (
                            "When Holmes staged a cry of fire outside Briony Lodge, "
                            "Irene instinctively glanced toward the panelled wall."
                        ),
                    ),
                    (
                        "narrator",
                        "tense",
                        "en",
                        1.02,
                        450,
                        (
                            "The very next morning, we knocked upon the silent doorway "
                            "to find the drawing room stripped bare."
                        ),
                    ),
                    (
                        "narrator",
                        "neutral",
                        "en",
                        0.99,
                        480,
                        (
                            "Inside the sliding recess rested not the royal portrait, "
                            "but a single envelope addressed directly to Sherlock Holmes."
                        ),
                    ),
                    (
                        "irene",
                        "warm",
                        "en",
                        0.98,
                        460,
                        (
                            "My dear Mr. Sherlock Holmes, you really did it very well, "
                            "and I was completely deceived by your clerical disguise."
                        ),
                    ),
                    (
                        "irene",
                        "excited",
                        "en",
                        1.01,
                        480,
                        (
                            "Until after the alarm of fire, I had not a suspicion; "
                            "then, recognizing your craft, I acted swiftly."
                        ),
                    ),
                    (
                        "irene",
                        "neutral",
                        "en",
                        0.99,
                        480,
                        (
                            "I am leaving England forever with a man far better than "
                            "the King, and I keep the photograph solely for my protection."
                        ),
                    ),
                    (
                        "irene",
                        "warm",
                        "en",
                        0.97,
                        520,
                        (
                            "May the King rest undisturbed in his palace; he will "
                            "never again hear from Irene Norton, once Irene Adler."
                        ),
                    ),
                    (
                        "narrator",
                        "warm",
                        "en",
                        0.98,
                        480,
                        (
                            "Holmes asked for no reward save the solitary photograph "
                            "she had left behind on the mantel."
                        ),
                    ),
                    (
                        "narrator",
                        "neutral",
                        "en",
                        0.96,
                        700,
                        (
                            "And when he speaks of clever minds across Europe, it is "
                            "always under the honourable title of the woman."
                        ),
                    ),
                ],
            },
        ],
    },
    {
        "tag": "peak-tram-nocturne",
        "id": uuid.UUID("00000000-0000-4000-8000-00000000d003"),
        "title": "太平山夜話 / Peak Tram Nocturne",
        "author": "Ka-Him Lam",
        "mode": "fiction",
        "primary_lang": "yue",
        "cantonese_register": "colloquial_dialogue_yue",
        "characters": [
            {
                "key": "narrator",
                "canonical_name": "Narrator",
                "aliases": ["旁白"],
                "is_narrator": True,
                "bio_text": (
                    "Observant Hong Kong storyteller weaving Cantonese prose "
                    "with city evening detail."
                ),
                "vocal_traits_json": {"delivery_style": "editorial_narrator"},
                "assigned_voice_id": CHI_YUEN_VOICE_ID,
                "match_reason": "Matched Chi-Yuen Chan: natural Hong Kong Cantonese narration.",
            },
            {
                "key": "lok",
                "canonical_name": "阿樂 (Lok)",
                "aliases": ["Lok"],
                "is_narrator": False,
                "bio_text": (
                    "Night-shift sound archivist recording the last Peak Tram chimes before storm."
                ),
                "vocal_traits_json": {
                    "gender": "male",
                    "age_group": "middle_aged",
                    "timbre_tags": ["warm", "measured"],
                },
                "assigned_voice_id": ARTHUR_VOICE_ID,
                "match_reason": "Warm baritone contrasting cleanly against Cantonese narrator.",
            },
            {
                "key": "wing",
                "canonical_name": "詠詩 (Wing)",
                "aliases": ["Wing"],
                "is_narrator": False,
                "bio_text": (
                    "Architect and lifelong Mid-Levels resident fluent in "
                    "Cantonese-English code-switching."
                ),
                "vocal_traits_json": {
                    "gender": "female",
                    "age_group": "young",
                    "timbre_tags": ["clear", "agile"],
                },
                "assigned_voice_id": HIU_TUNG_VOICE_ID,
                "match_reason": (
                    "Matched Hiu-Tung Lam: crisp HK Cantonese and English code-switching."
                ),
            },
        ],
        "chapters": [
            {
                "title": "第一章：花園道尾班纜車",
                "heading_path": "第一章：花園道尾班纜車",
                "rolling_summary": (
                    "阿樂同詠詩趕上花園道尾班山頂纜車，講起半山夜雨同舊錄音帶。"
                ),
                "lines": [
                    (
                        "narrator",
                        "neutral",
                        "yue",
                        1.0,
                        480,
                        "晚上十一點半，花園道總站仲飄緊好細嘅毛毛雨。",
                    ),
                    (
                        "narrator",
                        "neutral",
                        "yue",
                        0.99,
                        450,
                        "最後一班山頂纜車亮住暖黃色嘅燈，靜靜咁喺軌道上面等緊最後幾位乘客。",
                    ),
                    (
                        "wing",
                        "excited",
                        "yue",
                        1.02,
                        420,
                        "阿樂快啲啦！再唔跑就miss咗last tram，要截taxi上山頂好貴㗎。",
                    ),
                    (
                        "lok",
                        "warm",
                        "en",
                        0.98,
                        450,
                        (
                            "Hold on, I just packed the microphone. "
                            "You always rush the climb like it is a race."
                        ),
                    ),
                    (
                        "narrator",
                        "neutral",
                        "yue",
                        0.99,
                        460,
                        "閘門緩緩關上，鋼纜開始發出一陣低沉又有規律嘅嗡鳴聲。",
                    ),
                    (
                        "wing",
                        "warm",
                        "yue",
                        0.99,
                        440,
                        "你睇右手邊啲高樓，斜晒㗎！每次坐上去我都覺得成個中環喺度慢慢褪後。",
                    ),
                    (
                        "lok",
                        "neutral",
                        "en",
                        0.97,
                        440,
                        (
                            "Listen closely when we pass May Road. "
                            "The steel rail echoes softly through the trees."
                        ),
                    ),
                    (
                        "narrator",
                        "warm",
                        "yue",
                        0.98,
                        500,
                        "車廂入面冇乜人講嘢，只有雨點輕輕打喺車頂嘅節奏。",
                    ),
                    (
                        "wing",
                        "neutral",
                        "yue",
                        1.0,
                        640,
                        "如果今晚個recording靚嘅話，我請你去茶餐廳飲杯熱鴛鴦，deal唔deal？",
                    ),
                ],
            },
            {
                "title": "第二章：霧鎖盧吉道",
                "heading_path": "第二章：霧鎖盧吉道",
                "rolling_summary": (
                    "兩個人沿住盧吉道行入大霧，遠望維港燈光同聽城市低吟。"
                ),
                "lines": [
                    (
                        "narrator",
                        "neutral",
                        "yue",
                        0.98,
                        480,
                        "行到山頂廣場，白茫茫嘅海霧已經遮住咗半條盧吉道。",
                    ),
                    (
                        "narrator",
                        "warm",
                        "yue",
                        0.97,
                        450,
                        "但係間唔中一陣海風吹過，成個維多利亞港嘅霓虹燈海又會忽然間閃出嚟。",
                    ),
                    (
                        "wing",
                        "sad",
                        "yue",
                        0.94,
                        480,
                        "有時我真係好怕，十年後再返嚟行呢條路，呢度嘅聲音同光影會唔會唔同晒。",
                    ),
                    (
                        "lok",
                        "warm",
                        "en",
                        0.96,
                        460,
                        (
                            "Cities always change, Wing. That is why we keep a small "
                            "recording of tonight while it still feels alive."
                        ),
                    ),
                    (
                        "narrator",
                        "neutral",
                        "yue",
                        0.99,
                        450,
                        "阿樂按下錄音鍵，遠處尖沙咀碼頭傳來一聲長長嘅渡輪汽笛。",
                    ),
                    (
                        "wing",
                        "warm",
                        "yue",
                        1.0,
                        430,
                        "嘩，啱啱嗰聲ferry horn好正呀！連霧入面嘅echo都收得清清楚楚。",
                    ),
                    (
                        "narrator",
                        "neutral",
                        "yue",
                        0.98,
                        480,
                        "兩個人並肩靠住石欄，睇住海面上兩條慢慢交錯嘅船尾白浪。",
                    ),
                    (
                        "lok",
                        "warm",
                        "en",
                        0.97,
                        480,
                        (
                            "Track complete. Let us head down before the mist settles "
                            "back over the walkway."
                        ),
                    ),
                    (
                        "narrator",
                        "neutral",
                        "yue",
                        0.95,
                        680,
                        "燈影喺霧色裡面一明一滅，好似幫成個香港寫低一段溫柔嘅尾聲。",
                    ),
                ],
            },
        ],
    },
    {
        "tag": "jiangnan-letters",
        "id": uuid.UUID("00000000-0000-4000-8000-00000000d004"),
        "title": "江南書簡 · 夜航船 (Letters from Jiangnan)",
        "author": "Su Wanqing",
        "mode": "fiction",
        "primary_lang": "zh",
        "cantonese_register": None,
        "characters": [
            {
                "key": "narrator",
                "canonical_name": "Narrator",
                "aliases": ["叙述者"],
                "is_narrator": True,
                "bio_text": "Warm, reflective Mandarin narrator reading literary epistolary prose.",
                "vocal_traits_json": {"delivery_style": "editorial_narrator"},
                "assigned_voice_id": MINGXUAN_VOICE_ID,
                "match_reason": "Matched Mingxuan Zhou: poised Mandarin baritone narration.",
            },
            {
                "key": "wanqing",
                "canonical_name": "苏晚晴",
                "aliases": ["晚晴"],
                "is_narrator": False,
                "bio_text": (
                    "Book restorer writing letters from Suzhou Creek and Wuzhen during autumn rain."
                ),
                "vocal_traits_json": {
                    "gender": "female",
                    "age_group": "young",
                    "timbre_tags": ["gentle", "clear"],
                },
                "assigned_voice_id": WANQING_VOICE_ID,
                "match_reason": "Matched Wanqing Su: lyrical, intimate Mandarin delivery.",
            },
        ],
        "chapters": [
            {
                "title": "第一章：蘇州河畔的舊信",
                "heading_path": "第一章：蘇州河畔的舊信",
                "rolling_summary": "修书匠在苏州河边的旧木抽屉里发现了一叠三十年前的家书。",
                "lines": [
                    (
                        "narrator",
                        "neutral",
                        "zh",
                        0.98,
                        500,
                        "深秋的苏州河总是起得特别慢，早晨的雾气贴着石桥，久久不肯散去。",
                    ),
                    (
                        "narrator",
                        "warm",
                        "zh",
                        0.97,
                        460,
                        "修书铺的二楼开着一扇木窗，桌上摊着一叠边角泛黄、墨迹却依旧清晰的信笺。",
                    ),
                    (
                        "wanqing",
                        "warm",
                        "zh",
                        0.97,
                        460,
                        "先生，您寄来的那本线装书我已经补好了，夹在扉页里的信，也原封不动放回了里面。",
                    ),
                    (
                        "wanqing",
                        "neutral",
                        "zh",
                        0.98,
                        450,
                        "信里写着，从前邮路很慢，一封家书从姑苏寄到杭州，总要走上好几个雨天。",
                    ),
                    (
                        "narrator",
                        "neutral",
                        "zh",
                        0.99,
                        460,
                        "窗外传来老式电车叮叮当当的声音，与屋里沙沙翻页的声响交叠在一起。",
                    ),
                    (
                        "wanqing",
                        "sad",
                        "zh",
                        0.93,
                        500,
                        "如今一条消息只要一秒钟就能送到对岸，可我们好像反而很少再坐下来，慢慢写一句真话。",
                    ),
                    (
                        "narrator",
                        "warm",
                        "zh",
                        0.97,
                        480,
                        "茶杯里最后一缕热气慢慢散在空气中，夕阳把书脊照得一片琥珀色。",
                    ),
                    (
                        "wanqing",
                        "warm",
                        "zh",
                        0.98,
                        480,
                        "等下周天气放晴，我想把这些信整理成册，留给以后经过这里的人读。",
                    ),
                    (
                        "narrator",
                        "neutral",
                        "zh",
                        0.96,
                        680,
                        "暮色落进河面，第一盏路灯亮起，旧书页里的秋天仿佛才刚刚开始。",
                    ),
                ],
            },
            {
                "title": "第二章：烏鎮聽雨",
                "heading_path": "第二章：烏鎮聽雨",
                "rolling_summary": "夜雨落满乌镇石板巷，乌篷船的灯火照亮了水面与远去的回音。",
                "lines": [
                    (
                        "narrator",
                        "neutral",
                        "zh",
                        0.97,
                        500,
                        "入夜以后，江南的细雨落在了青石板和乌瓦檐上，敲出一阵柔和的鼓点。",
                    ),
                    (
                        "narrator",
                        "warm",
                        "zh",
                        0.97,
                        460,
                        "一艘小小的乌篷船从拱桥下缓缓划过，船头挂着的风灯在水里拉出一道温暖的光带。",
                    ),
                    (
                        "wanqing",
                        "warm",
                        "zh",
                        0.96,
                        460,
                        "你听，雨声打在篷顶上特别近，像有人在耳边轻声数着时间。",
                    ),
                    (
                        "wanqing",
                        "excited",
                        "zh",
                        1.01,
                        440,
                        "快看桥边那家老茶馆，窗子还亮着呢，我们靠岸去讨一壶热桂花乌龙吧。",
                    ),
                    (
                        "narrator",
                        "neutral",
                        "zh",
                        0.98,
                        460,
                        "船桨轻轻收起，涟漪一圈圈推开，倒映在水里的灯笼慢慢晃动着，又重新变得安静。",
                    ),
                    (
                        "wanqing",
                        "neutral",
                        "zh",
                        0.96,
                        480,
                        "其实旅行不需要赶很多路，只要能记得某个下雨的晚上、一杯热茶，还有一段慢慢的谈话。",
                    ),
                    (
                        "narrator",
                        "warm",
                        "zh",
                        0.96,
                        480,
                        "远处的钟声穿过薄雾，沿着水道一直飘向更深的夜色。",
                    ),
                    (
                        "narrator",
                        "neutral",
                        "zh",
                        0.95,
                        720,
                        "而那些写在旧信纸上的故事，就这样在水声和雨声之间，被安安稳稳地留了下来。",
                    ),
                ],
            },
        ],
    },
]


async def _seed_book(
    session: AsyncSession,
    *,
    spec: dict[str, Any],
    voices_by_id: dict[uuid.UUID, Voice],
    storage: R2StorageBackend,
    tts: EdgeTTSProvider,
) -> dict[str, Any]:
    tag: str = spec["tag"]
    book_id: uuid.UUID = spec["id"]
    epub_chapters = [
        {"title": ch["title"], "lines": [{"text": row[5]} for row in ch["lines"]]}
        for ch in spec["chapters"]
    ]
    source_key = upload_source_key(DEMO_OWNER_USER_ID, book_id, "epub")
    if not storage.object_exists(source_key):
        storage.put_bytes(
            source_key,
            _build_epub_bytes(
                book_id=book_id,
                title=spec["title"],
                author=spec["author"],
                lang=spec["primary_lang"],
                chapters=epub_chapters,
            ),
            content_type="application/epub+zip",
        )

    book = await session.get(Book, book_id)
    if book is None:
        book = Book(
            id=book_id,
            user_id=DEMO_OWNER_USER_ID,
            title=spec["title"],
            author=spec["author"],
            cover_r2_key=None,
            source_r2_key=source_key,
            source_format="epub",
            mode=spec["mode"],
            primary_lang=spec["primary_lang"],
            cantonese_register=spec["cantonese_register"],
            settings_json={"is_demo": True, "footnote_mode": "skip"},
            status="rendering",
            progress_json={
                "stage": "rendering",
                "chapters_done": 0,
                "chapters_total": len(spec["chapters"]),
            },
        )
        session.add(book)
    else:
        book.user_id = DEMO_OWNER_USER_ID
        book.title = spec["title"]
        book.author = spec["author"]
        book.source_r2_key = source_key
        book.primary_lang = spec["primary_lang"]
        book.cantonese_register = spec["cantonese_register"]
        book.settings_json = {"is_demo": True, "footnote_mode": "skip"}
    await session.flush()

    char_counts: dict[str, int] = {}
    for ch in spec["chapters"]:
        for row in ch["lines"]:
            char_counts[row[0]] = char_counts.get(row[0], 0) + 1

    chars_by_key: dict[str, Character] = {}
    for cspec in spec["characters"]:
        cid = _sid(tag, f"char:{cspec['key']}")
        char = await session.get(Character, cid)
        if char is None:
            char = Character(
                id=cid,
                book_id=book_id,
                canonical_name=cspec["canonical_name"],
                aliases=cspec["aliases"],
                line_count=char_counts.get(cspec["key"], 0),
                is_narrator=cspec["is_narrator"],
                bio_text=cspec["bio_text"],
                vocal_traits_json=cspec["vocal_traits_json"],
                assigned_voice_id=cspec["assigned_voice_id"],
                match_reason=cspec["match_reason"],
            )
            session.add(char)
        else:
            char.canonical_name = cspec["canonical_name"]
            char.aliases = cspec["aliases"]
            char.line_count = char_counts.get(cspec["key"], 0)
            char.is_narrator = cspec["is_narrator"]
            char.bio_text = cspec["bio_text"]
            char.vocal_traits_json = cspec["vocal_traits_json"]
            char.assigned_voice_id = cspec["assigned_voice_id"]
            char.match_reason = cspec["match_reason"]
        chars_by_key[cspec["key"]] = char
    await session.flush()

    chapter_durations: list[int] = []
    for ch_idx, ch_spec in enumerate(spec["chapters"]):
        ch_id = _sid(tag, f"ch:{ch_idx}")
        chapter = await session.get(Chapter, ch_id)
        if chapter is None:
            chapter = Chapter(
                id=ch_id,
                book_id=book_id,
                chapter_index=ch_idx,
                title=ch_spec["title"],
                heading_path=ch_spec["heading_path"],
                rolling_summary=ch_spec["rolling_summary"],
                status="rendering",
            )
            session.add(chapter)
        else:
            chapter.title = ch_spec["title"]
            chapter.heading_path = ch_spec["heading_path"]
            chapter.rolling_summary = ch_spec["rolling_summary"]
        await session.flush()

        for line_idx, (char_key, emotion_slot, lang_hint, speed, pause_ms, text) in enumerate(
            ch_spec["lines"]
        ):
            line_id = _sid(tag, f"ch:{ch_idx}:line:{line_idx}")
            char = chars_by_key[char_key]
            voice = voices_by_id[char.assigned_voice_id]
            profile = voice.profile_json or {}
            langs = profile.get("languages_detected") or []
            voice_cfg = VoiceConfig(
                voice_id=voice.id,
                name=voice.name,
                model_type=voice.model_type,
                gpt_ckpt_r2_key=voice.gpt_ckpt_r2_key,
                sovits_pth_r2_key=voice.sovits_pth_r2_key,
                model_version=SAMPLE_MODEL_VERSION,
                gender=str(profile.get("gender") or "") or None,
                primary_lang=str(langs[0]) if langs else None,
            )
            by_slot = {clip.slot: clip for clip in voice.emotion_clips}
            chosen = by_slot.get(emotion_slot) or by_slot.get("neutral") or (
                voice.emotion_clips[0] if voice.emotion_clips else None
            )
            emotion_cfg = (
                EmotionClipConfig(
                    slot=emotion_slot,
                    r2_wav_key=chosen.r2_wav_key,
                    ref_text=chosen.ref_text,
                    ref_lang=chosen.ref_lang,
                )
                if chosen is not None
                else None
            )
            clip_hash = compute_clip_hash(
                normalized_text=text,
                voice_id=voice.id,
                emotion_slot=emotion_slot,
                speed_factor=speed,
                model_version=SAMPLE_MODEL_VERSION,
            )
            clip_key = clip_cache_key(clip_hash)
            if not storage.object_exists(clip_key):
                wav_bytes = await tts.synthesize_line(
                    text=text,
                    lang=lang_hint,
                    voice_config=voice_cfg,
                    emotion_clip=emotion_cfg,
                    speed_factor=speed,
                )
                storage.put_bytes(clip_key, wav_bytes, content_type="audio/wav")

            if char_key != "narrator":
                if lang_hint in {"yue", "zh"} and not text.startswith(("「", "“", '"')):
                    display_text = f"「{text}」"
                elif lang_hint == "en" and not text.startswith(('"', "“")):
                    display_text = f'"{text}"'
                else:
                    display_text = text
            else:
                display_text = text

            sl = await session.get(ScriptLine, line_id)
            if sl is None:
                sl = ScriptLine(
                    id=line_id,
                    chapter_id=ch_id,
                    line_index=line_idx,
                    display_text=display_text,
                    spoken_text=text,
                    lang_hint=lang_hint,
                    character_id=char.id,
                    emotion_slot=emotion_slot,
                    speed_factor=speed,
                    pause_after_ms=pause_ms,
                    clip_hash=clip_hash,
                    clip_r2_key=clip_key,
                )
                session.add(sl)
            else:
                sl.line_index = line_idx
                sl.display_text = display_text
                sl.spoken_text = text
                sl.lang_hint = lang_hint
                sl.character_id = char.id
                sl.emotion_slot = emotion_slot
                sl.speed_factor = speed
                sl.pause_after_ms = pause_ms
                sl.clip_hash = clip_hash
                sl.clip_r2_key = clip_key

        await session.flush()
        manifest = await re_stitch_chapter(session, ch_id, storage)
        chapter_durations.append(manifest.duration_ms)
        print(
            f"  [{spec['title']}] ch {ch_idx}: {len(ch_spec['lines'])} lines, "
            f"{manifest.duration_ms / 1000:.1f}s",
            flush=True,
        )

    m4b_key = await export_m4b(session, book_id, storage)
    book.status = "ready"
    book.progress_json = {
        "stage": "ready",
        "chapters_done": len(spec["chapters"]),
        "chapters_total": len(spec["chapters"]),
        "cost_alert": False,
    }
    await session.flush()
    return {
        "book_id": str(book_id),
        "title": spec["title"],
        "chapters": len(spec["chapters"]),
        "total_duration_ms": sum(chapter_durations),
        "m4b_r2_key": m4b_key,
    }


async def main() -> None:
    base_settings = Settings()
    remaster_settings = base_settings.model_copy(
        update={
            "tts_model_version": SAMPLE_MODEL_VERSION,
        }
    )
    database_url = os.environ["DATABASE_URL"]
    storage = R2StorageBackend(
        bucket_name=os.environ["R2_BUCKET_NAME"],
        endpoint_url=os.environ["R2_ENDPOINT_URL"],
        access_key_id=os.environ["R2_ACCESS_KEY_ID"],
        secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"],
    )
    tts = EdgeTTSProvider()
    engine = create_db_engine(database_url)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            async with session.begin():
                # 1. Remove leftover mock smoke-test book from live DB
                await session.execute(delete(Book).where(Book.id == SMOKE_BOOK_ID))

                # 2. Re-master all 23 starter voice clips + Harbor Lights demo chapter
                boot = await bootstrap_neural_starter_voices_and_demo(
                    session,
                    storage=storage,
                    settings=remaster_settings,
                    rerender_demo=True,
                )
                print(
                    f"Re-mastered starter pack: {boot['clips_synthesized']} clips, "
                    f"demo {boot['demo_lines_rendered']} lines, "
                    f"{(boot['demo_duration_ms'] or 0) / 1000:.1f}s",
                    flush=True,
                )

                # 3. Load starter voices & unconditionally re-export Harbor Lights M4B
                await seed_starter_voices(session)
                voices = list(
                    (
                        await session.execute(
                            select(Voice)
                            .where(Voice.is_starter.is_(True))
                            .options(selectinload(Voice.emotion_clips))
                        )
                    ).scalars()
                )
                voices_by_id = {v.id: v for v in voices}

                harbor = await session.get(Book, DEMO_BOOK_ID)
                if harbor is not None:
                    m4b_key = await export_m4b(session, DEMO_BOOK_ID, storage)
                    print(f"Re-exported Harbor Lights M4B: {m4b_key}", flush=True)

            # Commit each sample book independently so progress is durable
            results: list[dict[str, Any]] = []
            for spec in SAMPLE_BOOKS:
                async with session.begin():
                    res = await _seed_book(
                        session,
                        spec=spec,
                        voices_by_id=voices_by_id,
                        storage=storage,
                        tts=tts,
                    )
                    results.append(res)
            print("Seeded sample books:")
            for r in results:
                print(
                    f" - {r['book_id']} | {r['title']} | "
                    f"{r['chapters']} ch | {r['total_duration_ms'] / 1000:.1f}s | "
                    f"{r['m4b_r2_key']}"
                )
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
