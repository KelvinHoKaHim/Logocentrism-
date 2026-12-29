"""CLI to export recording scripts, import human WAVs, or bootstrap neural starter voices.

Usage (from services/api):
  .venv/bin/python -m scripts.prepare_starter_voices --export-script ../../docs/STARTER_VOICES.md
  .venv/bin/python -m scripts.prepare_starter_voices --from-dir ./recorded_voices
  .venv/bin/python -m scripts.prepare_starter_voices --bootstrap-speech --rerender-demo
"""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.session import create_db_engine
from app.services.starter_pack import (
    bootstrap_neural_starter_voices_and_demo,
    export_starter_recording_script,
    import_starter_voices_from_dir,
)
from app.services.storage import get_storage_backend


async def _run_import(source_dir: Path) -> dict[str, object]:
    settings = get_settings()
    storage = get_storage_backend(settings)
    engine = create_db_engine(settings.database_url)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            async with session.begin():
                return await import_starter_voices_from_dir(
                    session,
                    source_dir=source_dir,
                    storage=storage,
                )
    finally:
        await engine.dispose()


async def _run_bootstrap(rerender_demo: bool) -> dict[str, object]:
    settings = get_settings()
    storage = get_storage_backend(settings)
    engine = create_db_engine(settings.database_url)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            async with session.begin():
                return await bootstrap_neural_starter_voices_and_demo(
                    session,
                    storage=storage,
                    settings=settings,
                    rerender_demo=rerender_demo,
                )
    finally:
        await engine.dispose()


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Manage Audiobook Studio starter voice reference recordings."
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--export-script", type=Path, help="Write Markdown + JSON prompt script.")
    group.add_argument("--from-dir", type=Path, help="Import human WAVs from <dir>/<voice_id>/.")
    group.add_argument(
        "--bootstrap-speech",
        action="store_true",
        help="Synthesize spoken EN/ZH/YUE neural starter reference WAVs via edge-tts.",
    )
    parser.add_argument(
        "--rerender-demo",
        action="store_true",
        help="Also re-render the 10-line Harbor Lights demo chapter when bootstrapping speech.",
    )
    args = parser.parse_args()

    if args.export_script is not None:
        result = export_starter_recording_script(args.export_script)
    elif args.from_dir is not None:
        result = asyncio.run(_run_import(args.from_dir))
    else:
        result = asyncio.run(_run_bootstrap(args.rerender_demo))

    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
