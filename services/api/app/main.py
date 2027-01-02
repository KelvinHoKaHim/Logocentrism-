"""FastAPI application entrypoint for Audiobook Studio."""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, Response

from app.config import get_settings
from app.db.session import get_engine
from app.routers import books, listening, local_storage, playback, voices, webhooks
from app.services.storage import get_storage_backend
from app.tasks.inline_jobs import resume_interrupted_inline_renders

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_application: FastAPI) -> AsyncIterator[None]:
    """Resume interrupted inline renders after a process restart."""
    settings = get_settings()
    if settings.job_execution_mode == "inline":
        try:
            await resume_interrupted_inline_renders(
                engine=get_engine(),
                storage=get_storage_backend(settings),
                settings=settings,
            )
        except Exception:
            logger.exception("Could not resume interrupted book renders on startup.")
    yield


def create_app() -> FastAPI:
    """Construct and configure the FastAPI application instance."""
    application = FastAPI(
        title="Audiobook Studio API",
        version="0.1.0",
        description="Backend API for PDF/EPUB ingestion, Qwen directing, TTS, and playback sync.",
        lifespan=lifespan,
    )

    application.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @application.get("/health", tags=["system"])
    async def health_check() -> dict[str, str]:
        settings = get_settings()
        return {
            "status": "ok",
            "service": "audiobook-studio-api",
            "storage_mode": settings.storage_mode,
            "llm_mode": settings.llm_mode,
            "tts_provider": settings.tts_provider,
        }

    application.include_router(voices.router)
    application.include_router(books.router)
    application.include_router(listening.router)
    application.include_router(playback.router)
    application.include_router(webhooks.router)
    application.include_router(local_storage.router)

    settings = get_settings()
    if settings.web_dist_path:
        dist_dir = Path(settings.web_dist_path).resolve()
    else:
        parents = Path(__file__).resolve().parents
        repo_root = parents[3] if len(parents) > 3 else parents[-1]
        dist_dir = (repo_root / "apps" / "mobile" / "dist").resolve()
    index_file = dist_dir / "index.html"
    if index_file.is_file():
        runtime_cfg = json.dumps(
            {
                "supabaseUrl": settings.supabase_url,
                "supabaseAnonKey": settings.supabase_anon_key,
            }
        ).replace("<", "\\u003c")
        index_html = index_file.read_text("utf-8")
        script_marker = '<script src="'
        preload_tag = ""
        if script_marker in index_html:
            src_start = index_html.index(script_marker) + len(script_marker)
            src_end = index_html.find('"', src_start)
            if src_end > src_start:
                preload_tag = (
                    f'<link rel="preload" href="{index_html[src_start:src_end]}" as="script"/>'
                )
        index_html = index_html.replace(
            "</head>",
            f"{preload_tag}<script>window.__RUNTIME_CONFIG__={runtime_cfg};</script></head>",
            1,
        )

        legal_aliases = {
            "privacy": "privacy.html",
            "terms": "terms.html",
        }

        @application.get("/{full_path:path}", include_in_schema=False)
        async def serve_spa(full_path: str) -> Response:
            if full_path == "v1" or full_path.startswith("v1/"):
                raise HTTPException(status_code=404, detail="Not Found")
            if full_path:
                relative = legal_aliases.get(full_path, full_path)
                candidate = (dist_dir / relative).resolve()
                if candidate.is_relative_to(dist_dir) and candidate.is_file():
                    headers: dict[str, str] = {}
                    if full_path.startswith("_expo/static/") or candidate.suffix in {
                        ".js",
                        ".css",
                        ".woff",
                        ".woff2",
                        ".ttf",
                        ".png",
                        ".jpg",
                        ".jpeg",
                        ".ico",
                        ".webp",
                    }:
                        headers["Cache-Control"] = "public, max-age=31536000, immutable"
                    elif candidate.suffix == ".html":
                        headers["Cache-Control"] = "no-cache"
                    return FileResponse(candidate, headers=headers)
            return HTMLResponse(index_html, headers={"Cache-Control": "no-cache"})

    return application


app = create_app()
