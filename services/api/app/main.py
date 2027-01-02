"""FastAPI application entrypoint for Audiobook Studio."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, Response

from app.config import get_settings
from app.routers import books, listening, local_storage, playback, voices, webhooks


def create_app() -> FastAPI:
    """Construct and configure the FastAPI application instance."""
    application = FastAPI(
        title="Audiobook Studio API",
        version="0.1.0",
        description="Backend API for PDF/EPUB ingestion, Qwen directing, TTS, and playback sync.",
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
        index_html = index_file.read_text("utf-8").replace(
            "</head>",
            f"<script>window.__RUNTIME_CONFIG__={runtime_cfg};</script></head>",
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
                    return FileResponse(candidate)
            return HTMLResponse(index_html)

    return application


app = create_app()
