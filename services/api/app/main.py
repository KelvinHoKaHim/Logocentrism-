"""FastAPI application entrypoint for Audiobook Studio."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import get_settings
from app.routers import books, local_storage, playback, voices, webhooks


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
    application.include_router(playback.router)
    application.include_router(webhooks.router)
    application.include_router(local_storage.router)

    return application


app = create_app()
