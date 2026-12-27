"""CLI to pre-seed the 6 starter voices and ~60s bilingual demo chapter (T7.1).

Usage:
    python -m scripts.seed_demo_assets [--owner-user-id UUID]
"""

from __future__ import annotations

import argparse
import asyncio
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.demo_seed import DEMO_CHAPTER_ID, DEMO_OWNER_USER_ID, seed_demo_book
from app.db.models import Chapter, Voice
from app.db.session import create_db_engine
from app.services.storage import get_storage_backend
from app.tasks.pipeline import get_tts_provider_dep


async def _run(owner_user_id: uuid.UUID) -> None:
    settings = get_settings()
    storage = get_storage_backend(settings)
    tts_provider = get_tts_provider_dep(settings)
    engine = create_db_engine(settings.database_url)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            async with session.begin():
                book = await seed_demo_book(
                    session,
                    storage=storage,
                    tts_provider=tts_provider,
                    settings=settings,
                    owner_user_id=owner_user_id,
                )
                voice_count = len(
                    list(
                        (
                            await session.execute(select(Voice).where(Voice.is_starter.is_(True)))
                        ).scalars()
                    )
                )
                chapter = await session.get(Chapter, DEMO_CHAPTER_ID)
        print(
            f"Seeded {voice_count} starter voices and demo book {book.id} "
            f"(audio={chapter.audio_r2_key if chapter else None}, "
            f"sync={chapter.sync_json_r2_key if chapter else None}, "
            f"duration_ms={chapter.duration_ms if chapter else None})"
        )
    finally:
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description="Pre-seed starter voices and demo chapter.")
    parser.add_argument(
        "--owner-user-id",
        type=uuid.UUID,
        default=DEMO_OWNER_USER_ID,
        help="Owner UUID recorded on the shared demo book row.",
    )
    args = parser.parse_args()
    asyncio.run(_run(args.owner_user_id))


if __name__ == "__main__":
    main()
