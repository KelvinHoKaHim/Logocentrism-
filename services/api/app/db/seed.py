"""Idempotent starter voice seed data and CLI runner (EN / ZH / YUE)."""

import asyncio
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Voice, VoiceEmotionClip
from app.db.session import create_db_engine

STARTER_VOICES: list[dict[str, Any]] = [
    {
        "id": uuid.UUID("00000000-0000-4000-8000-000000000101"),
        "name": "Arthur Pendelton",
        "is_starter": True,
        "model_type": "finetuned_v2pro",
        "training_status": "ready",
        "gpt_ckpt_r2_key": "voices/00000000-0000-4000-8000-000000000101/weights/gpt.ckpt",
        "sovits_pth_r2_key": "voices/00000000-0000-4000-8000-000000000101/weights/sovits.pth",
        "profile_json": {
            "gender": "male",
            "age_group": "mature",
            "languages_detected": ["en"],
            "accent_dialect": "British RP",
            "timbre_tags": ["resonant", "warm", "measured"],
            "delivery_style": "classic_documentary",
            "summary": (
                "Mature British baritone suited for non-fiction narration "
                "and classic literary prose."
            ),
        },
        "emotion_clips": [
            {
                "id": uuid.UUID("00000000-0000-4000-8000-000000001101"),
                "slot": "neutral",
                "r2_wav_key": "voices/00000000-0000-4000-8000-000000000101/emotions/neutral.wav",
                "ref_text": (
                    "The ledger rested undisturbed beside the brass reading lamp "
                    "as dusk settled over the library."
                ),
                "ref_lang": "en",
                "duration_ms": 5400,
            },
            {
                "id": uuid.UUID("00000000-0000-4000-8000-000000001102"),
                "slot": "warm",
                "r2_wav_key": "voices/00000000-0000-4000-8000-000000000101/emotions/warm.wav",
                "ref_text": (
                    "You are always welcome here, no matter how late the evening train arrives."
                ),
                "ref_lang": "en",
                "duration_ms": 4800,
            },
            {
                "id": uuid.UUID("00000000-0000-4000-8000-000000001103"),
                "slot": "tense",
                "r2_wav_key": "voices/00000000-0000-4000-8000-000000000101/emotions/tense.wav",
                "ref_text": (
                    "If that letter reaches the harbor before midnight, "
                    "every safeguard we built will vanish."
                ),
                "ref_lang": "en",
                "duration_ms": 5600,
            },
        ],
    },
    {
        "id": uuid.UUID("00000000-0000-4000-8000-000000000102"),
        "name": "Clara Vance",
        "is_starter": True,
        "model_type": "finetuned_v2pro",
        "training_status": "ready",
        "gpt_ckpt_r2_key": "voices/00000000-0000-4000-8000-000000000102/weights/gpt.ckpt",
        "sovits_pth_r2_key": "voices/00000000-0000-4000-8000-000000000102/weights/sovits.pth",
        "profile_json": {
            "gender": "female",
            "age_group": "young",
            "languages_detected": ["en"],
            "accent_dialect": "General American",
            "timbre_tags": ["crisp", "expressive", "bright"],
            "delivery_style": "intimate_storyteller",
            "summary": (
                "Clear young American voice adaptable across brisk dialogue "
                "and emotional fiction scenes."
            ),
        },
        "emotion_clips": [
            {
                "id": uuid.UUID("00000000-0000-4000-8000-000000001201"),
                "slot": "neutral",
                "r2_wav_key": "voices/00000000-0000-4000-8000-000000000102/emotions/neutral.wav",
                "ref_text": (
                    "Morning light crossed the wooden counter and caught the folded map "
                    "lying near the window."
                ),
                "ref_lang": "en",
                "duration_ms": 5100,
            },
            {
                "id": uuid.UUID("00000000-0000-4000-8000-000000001202"),
                "slot": "warm",
                "r2_wav_key": "voices/00000000-0000-4000-8000-000000000102/emotions/warm.wav",
                "ref_text": (
                    "I saved the quiet table by the courtyard because "
                    "I knew you would need a breath of air."
                ),
                "ref_lang": "en",
                "duration_ms": 5000,
            },
            {
                "id": uuid.UUID("00000000-0000-4000-8000-000000001203"),
                "slot": "tense",
                "r2_wav_key": "voices/00000000-0000-4000-8000-000000000102/emotions/tense.wav",
                "ref_text": (
                    "Keep your voice down and check the corridor—someone unlocked "
                    "that door two minutes ago."
                ),
                "ref_lang": "en",
                "duration_ms": 5200,
            },
            {
                "id": uuid.UUID("00000000-0000-4000-8000-000000001204"),
                "slot": "sad",
                "r2_wav_key": "voices/00000000-0000-4000-8000-000000000102/emotions/sad.wav",
                "ref_text": (
                    "We kept promising to return in the spring, "
                    "until the house was no longer ours to visit."
                ),
                "ref_lang": "en",
                "duration_ms": 5700,
            },
            {
                "id": uuid.UUID("00000000-0000-4000-8000-000000001205"),
                "slot": "excited",
                "r2_wav_key": "voices/00000000-0000-4000-8000-000000000102/emotions/excited.wav",
                "ref_text": (
                    "It actually worked—the whole archive came back online "
                    "right as the bell struck twelve!"
                ),
                "ref_lang": "en",
                "duration_ms": 4700,
            },
        ],
    },
    {
        "id": uuid.UUID("00000000-0000-4000-8000-000000000103"),
        "name": "Chi-Yuen Chan (陳志遠)",
        "is_starter": True,
        "model_type": "finetuned_v2pro",
        "training_status": "ready",
        "gpt_ckpt_r2_key": "voices/00000000-0000-4000-8000-000000000103/weights/gpt.ckpt",
        "sovits_pth_r2_key": "voices/00000000-0000-4000-8000-000000000103/weights/sovits.pth",
        "profile_json": {
            "gender": "male",
            "age_group": "middle_aged",
            "languages_detected": ["yue", "en"],
            "accent_dialect": "Hong Kong Cantonese",
            "timbre_tags": ["deep", "warm", "slightly_raspy"],
            "delivery_style": "restrained_authoritative",
            "summary": (
                "Mid-40s calm Hong Kong male voice suited for reflective narration "
                "or seasoned leads."
            ),
        },
        "emotion_clips": [
            {
                "id": uuid.UUID("00000000-0000-4000-8000-000000001301"),
                "slot": "neutral",
                "r2_wav_key": "voices/00000000-0000-4000-8000-000000000103/emotions/neutral.wav",
                "ref_text": "雨點打喺渡輪碼頭嘅玻璃上，遠處維港嘅燈光慢慢散開。",
                "ref_lang": "yue",
                "duration_ms": 5300,
            },
            {
                "id": uuid.UUID("00000000-0000-4000-8000-000000001302"),
                "slot": "warm",
                "r2_wav_key": "voices/00000000-0000-4000-8000-000000000103/emotions/warm.wav",
                "ref_text": "返到嚟就好喇，唔使急，慢慢坐低飲啖熱茶先。",
                "ref_lang": "yue",
                "duration_ms": 4900,
            },
            {
                "id": uuid.UUID("00000000-0000-4000-8000-000000001303"),
                "slot": "tense",
                "r2_wav_key": "voices/00000000-0000-4000-8000-000000000103/emotions/tense.wav",
                "ref_text": "你唔使再講，件事比我想像中更加複雜，我自己處理。",
                "ref_lang": "yue",
                "duration_ms": 5200,
            },
            {
                "id": uuid.UUID("00000000-0000-4000-8000-000000001304"),
                "slot": "sad",
                "r2_wav_key": "voices/00000000-0000-4000-8000-000000000103/emotions/sad.wav",
                "ref_text": "有啲嘢錯過咗就係錯過咗，再點回頭都返唔到從前。",
                "ref_lang": "yue",
                "duration_ms": 5500,
            },
            {
                "id": uuid.UUID("00000000-0000-4000-8000-000000001305"),
                "slot": "excited",
                "r2_wav_key": "voices/00000000-0000-4000-8000-000000000103/emotions/excited.wav",
                "ref_text": "真係搞掂咗！我哋終於趕得切喺 Deadline 之前交齊全部嘢。",
                "ref_lang": "yue",
                "duration_ms": 5100,
            },
        ],
    },
    {
        "id": uuid.UUID("00000000-0000-4000-8000-000000000104"),
        "name": "Hiu-Tung Lam (林曉彤)",
        "is_starter": True,
        "model_type": "finetuned_v2pro",
        "training_status": "ready",
        "gpt_ckpt_r2_key": "voices/00000000-0000-4000-8000-000000000104/weights/gpt.ckpt",
        "sovits_pth_r2_key": "voices/00000000-0000-4000-8000-000000000104/weights/sovits.pth",
        "profile_json": {
            "gender": "female",
            "age_group": "young",
            "languages_detected": ["yue", "en"],
            "accent_dialect": "Hong Kong Cantonese",
            "timbre_tags": ["clear", "agile", "warm"],
            "delivery_style": "conversational_expressive",
            "summary": (
                "Natural young Hong Kong voice handling literary Cantonese "
                "and code-switched dialogue cleanly."
            ),
        },
        "emotion_clips": [
            {
                "id": uuid.UUID("00000000-0000-4000-8000-000000001401"),
                "slot": "neutral",
                "r2_wav_key": "voices/00000000-0000-4000-8000-000000000104/emotions/neutral.wav",
                "ref_text": "朝早九點嘅中環已經人來人往，咖啡店門口排起一條長龍。",
                "ref_lang": "yue",
                "duration_ms": 5000,
            },
            {
                "id": uuid.UUID("00000000-0000-4000-8000-000000001402"),
                "slot": "warm",
                "r2_wav_key": "voices/00000000-0000-4000-8000-000000000104/emotions/warm.wav",
                "ref_text": "唔緊要呀，我同你一齊睇一次份 draft，實會諗到辦法。",
                "ref_lang": "yue",
                "duration_ms": 4900,
            },
            {
                "id": uuid.UUID("00000000-0000-4000-8000-000000001403"),
                "slot": "excited",
                "r2_wav_key": "voices/00000000-0000-4000-8000-000000000104/emotions/excited.wav",
                "ref_text": "你快啲過嚟睇！個展覽嘅光影效果靚到好似電影一樣。",
                "ref_lang": "yue",
                "duration_ms": 4800,
            },
            {
                "id": uuid.UUID("00000000-0000-4000-8000-000000001404"),
                "slot": "sad",
                "r2_wav_key": "voices/00000000-0000-4000-8000-000000000104/emotions/sad.wav",
                "ref_text": "我喺站台等咗好耐，最後都係冇見到你出現。",
                "ref_lang": "yue",
                "duration_ms": 5200,
            },
        ],
    },
    {
        "id": uuid.UUID("00000000-0000-4000-8000-000000000105"),
        "name": "Mingxuan Zhou (周明軒)",
        "is_starter": True,
        "model_type": "finetuned_v2pro",
        "training_status": "ready",
        "gpt_ckpt_r2_key": "voices/00000000-0000-4000-8000-000000000105/weights/gpt.ckpt",
        "sovits_pth_r2_key": "voices/00000000-0000-4000-8000-000000000105/weights/sovits.pth",
        "profile_json": {
            "gender": "male",
            "age_group": "mature",
            "languages_detected": ["zh"],
            "accent_dialect": "Standard Mandarin",
            "timbre_tags": ["rich", "steady", "grounded"],
            "delivery_style": "editorial_narrator",
            "summary": (
                "Composed Mandarin baritone crafted for history, essays, "
                "and dramatic fiction narration."
            ),
        },
        "emotion_clips": [
            {
                "id": uuid.UUID("00000000-0000-4000-8000-000000001501"),
                "slot": "neutral",
                "r2_wav_key": "voices/00000000-0000-4000-8000-000000000105/emotions/neutral.wav",
                "ref_text": "窗外的雨势渐渐平稳下来，书桌上的旧地图在台灯下泛出淡淡的光泽。",
                "ref_lang": "zh",
                "duration_ms": 5600,
            },
            {
                "id": uuid.UUID("00000000-0000-4000-8000-000000001502"),
                "slot": "warm",
                "r2_wav_key": "voices/00000000-0000-4000-8000-000000000105/emotions/warm.wav",
                "ref_text": "能在这座老城再次遇见故人，本身就是一段值得珍藏的缘分。",
                "ref_lang": "zh",
                "duration_ms": 5300,
            },
            {
                "id": uuid.UUID("00000000-0000-4000-8000-000000001503"),
                "slot": "tense",
                "r2_wav_key": "voices/00000000-0000-4000-8000-000000000105/emotions/tense.wav",
                "ref_text": "我们没有时间犹豫了，一旦钟声敲响，所有通道都会彻底封锁。",
                "ref_lang": "zh",
                "duration_ms": 5400,
            },
        ],
    },
    {
        "id": uuid.UUID("00000000-0000-4000-8000-000000000106"),
        "name": "Wanqing Su (蘇婉清)",
        "is_starter": True,
        "model_type": "zero_shot",
        "training_status": "ready",
        "gpt_ckpt_r2_key": None,
        "sovits_pth_r2_key": None,
        "profile_json": {
            "gender": "female",
            "age_group": "young",
            "languages_detected": ["zh", "en"],
            "accent_dialect": "Standard Mandarin",
            "timbre_tags": ["soft", "lyrical", "intimate"],
            "delivery_style": "gentle_storyteller",
            "summary": (
                "Gentle bilingual Mandarin-English voice ideal for literary fiction "
                "and reflective passages."
            ),
        },
        "emotion_clips": [
            {
                "id": uuid.UUID("00000000-0000-4000-8000-000000001601"),
                "slot": "neutral",
                "r2_wav_key": "voices/00000000-0000-4000-8000-000000000106/emotions/neutral.wav",
                "ref_text": "清晨的微风穿过竹林，把石阶上的薄雾一点点吹散。",
                "ref_lang": "zh",
                "duration_ms": 5100,
            },
            {
                "id": uuid.UUID("00000000-0000-4000-8000-000000001602"),
                "slot": "warm",
                "r2_wav_key": "voices/00000000-0000-4000-8000-000000000106/emotions/warm.wav",
                "ref_text": "别担心，无论路上遇到什么，我都会陪你慢慢走完这一程。",
                "ref_lang": "zh",
                "duration_ms": 5000,
            },
            {
                "id": uuid.UUID("00000000-0000-4000-8000-000000001603"),
                "slot": "sad",
                "r2_wav_key": "voices/00000000-0000-4000-8000-000000000106/emotions/sad.wav",
                "ref_text": "信纸折好了又打开，终究还是没能写下最后那句告别。",
                "ref_lang": "zh",
                "duration_ms": 5400,
            },
        ],
    },
]


async def seed_starter_voices(session: AsyncSession) -> list[Voice]:
    """Idempotently upsert the 6 starter voices and their emotion clips."""
    voices: list[Voice] = []
    for entry in STARTER_VOICES:
        voice_id: uuid.UUID = entry["id"]
        existing = await session.get(Voice, voice_id)
        if existing is None:
            voice = Voice(
                id=voice_id,
                user_id=None,
                name=entry["name"],
                is_starter=entry["is_starter"],
                model_type=entry["model_type"],
                training_status=entry["training_status"],
                gpt_ckpt_r2_key=entry["gpt_ckpt_r2_key"],
                sovits_pth_r2_key=entry["sovits_pth_r2_key"],
                profile_json=entry["profile_json"],
            )
            session.add(voice)
        else:
            voice = existing
            voice.user_id = None
            voice.name = entry["name"]
            voice.is_starter = entry["is_starter"]
            voice.model_type = entry["model_type"]
            voice.training_status = entry["training_status"]
            voice.gpt_ckpt_r2_key = entry["gpt_ckpt_r2_key"]
            voice.sovits_pth_r2_key = entry["sovits_pth_r2_key"]
            voice.profile_json = entry["profile_json"]

        await session.flush()

        for clip_data in entry["emotion_clips"]:
            stmt = select(VoiceEmotionClip).where(
                VoiceEmotionClip.voice_id == voice_id,
                VoiceEmotionClip.slot == clip_data["slot"],
            )
            existing_clip = (await session.execute(stmt)).scalar_one_or_none()
            if existing_clip is None:
                session.add(
                    VoiceEmotionClip(
                        id=clip_data["id"],
                        voice_id=voice_id,
                        slot=clip_data["slot"],
                        r2_wav_key=clip_data["r2_wav_key"],
                        ref_text=clip_data["ref_text"],
                        ref_lang=clip_data["ref_lang"],
                        duration_ms=clip_data["duration_ms"],
                    )
                )
            else:
                existing_clip.r2_wav_key = clip_data["r2_wav_key"]
                existing_clip.ref_text = clip_data["ref_text"]
                existing_clip.ref_lang = clip_data["ref_lang"]
                existing_clip.duration_ms = clip_data["duration_ms"]

        voices.append(voice)

    await session.flush()
    return voices


async def _main() -> None:
    engine = create_db_engine()
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            async with session.begin():
                seeded = await seed_starter_voices(session)
                print(f"Seeded {len(seeded)} starter voices.")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(_main())
