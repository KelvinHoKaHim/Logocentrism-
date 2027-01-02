"""Application configuration loaded from environment variables."""

import os
import tomllib
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Typed runtime configuration for Audiobook Studio API and ARQ workers."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Runtime & mock modes
    app_env: str = "development"
    api_host: str = "0.0.0.0"
    api_port: int = 8000
    storage_mode: Literal["local", "r2"] = "local"
    local_storage_path: str = "./.storage_local"
    llm_mode: Literal["mock", "qwen", "openrouter"] = "mock"
    tts_provider: Literal[
        "mock", "edge", "runpod", "runpod_gptsovits", "runpod_voxcpm", "doubao"
    ] = "mock"
    tts_model_version: str = "voxcpm2-1.0"
    auto_seed_demo: bool = True
    job_execution_mode: Literal["inline", "arq"] = "inline"
    # In-flight line syntheses during chapter render. Keep small on the shared Fly VM.
    render_line_concurrency: int = 3
    web_dist_path: str = ""
    catalog_lookup_enabled: bool = True

    # Supabase Postgres & Auth
    database_url: str = "postgresql+asyncpg://postgres:postgres@localhost:54322/postgres"
    supabase_url: str = ""
    supabase_anon_key: str = ""
    supabase_service_role_key: str = ""
    supabase_jwt_secret: str = ""

    # Redis / ARQ
    redis_url: str = "redis://localhost:6379/0"

    # Cloudflare R2
    r2_account_id: str = ""
    r2_endpoint_url: str = ""
    r2_access_key_id: str = ""
    r2_secret_access_key: str = ""
    r2_bucket_name: str = "audiobook-studio"
    r2_public_cdn_url: str = ""

    # Alibaba Cloud Model Studio (Qwen)
    dashscope_api_key: str = ""
    dashscope_base_url: str = "https://dashscope-intl.aliyuncs.com/compatible-mode/v1"
    qwen_director_model: str = "qwen4-max"
    qwen_omni_model: str = "qwen3.8-omni-flash"

    # OpenRouter (OpenAI-compatible gateway hosting qwen/qwen4-max & qwen/qwen3.8-omni-flash)
    openrouter_api_key: str = ""
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    openrouter_director_model: str = "qwen/qwen4-max"
    openrouter_omni_model: str = "qwen/qwen3.8-omni-flash"
    openrouter_site_url: str = "https://github.com/KelvinHoKaHim/Logocentrism-"
    openrouter_app_name: str = "Audiobook Studio"

    # RunPod Serverless & Training
    runpod_api_key: str = ""
    runpod_tts_endpoint_id: str = ""
    # Dedicated VoxCPM Serverless endpoint. Must not reuse the live GPT-SoVITS id.
    runpod_voxcpm_endpoint_id: str = ""
    # Dedicated VoxCPM LoRA training Serverless endpoint. Must not reuse synthesis ids.
    runpod_voxcpm_training_endpoint_id: str = ""
    # serverless (default) queues training without renting a specific on-demand GPU.
    # ondemand is an explicit fallback that still launches a training pod.
    runpod_lora_training_backend: Literal["serverless", "ondemand"] = "serverless"
    runpod_training_image: str = ""
    # VoxCPM LoRA pods must not default to the live GPT-SoVITS :latest image.
    runpod_voxcpm_training_image: str = "ghcr.io/kelvinhokahim/logocentrism-tts-worker:voxcpm"
    runpod_training_gpu_type: str = "NVIDIA L4"
    runpod_webhook_secret: str = ""
    public_webhook_base_url: str = ""
    # PDF parsing offload (local keeps PyMuPDF4LLM in-process; runpod uses Serverless CPU)
    pdf_parser_mode: Literal["local", "runpod"] = "local"
    runpod_pdf_parser_endpoint_id: str = ""
    runpod_pdf_parser_image: str = "ghcr.io/kelvinhokahim/logocentrism-api:pdf-worker"
    runpod_pdf_parser_timeout_seconds: float = 900.0

    # Optional Doubao Seed-TTS 3.0 plug-in
    doubao_api_key: str = ""
    doubao_base_url: str = ""
    doubao_model: str = "seed-tts-3.0"

    # Generative SFX fallback (ElevenLabs / Stable Audio)
    elevenlabs_api_key: str = ""
    generative_sfx_enabled: bool = False

    # Cost guardrails
    max_book_estimated_cost_usd: float = 3.00
    daily_user_token_limit: int = 2_000_000
    daily_user_gpu_seconds_limit: int = 3_600

    @model_validator(mode="after")
    def _load_runpod_config_fallback(self) -> "Settings":
        """Read Runpod API key from ~/.runpod/config.toml when unset outside tests."""
        if self.app_env == "test" or self.runpod_api_key:
            return self
        cfg_path = Path(
            os.environ.get("RUNPOD_CONFIG_PATH", str(Path.home() / ".runpod" / "config.toml"))
        )
        if not cfg_path.is_file():
            return self
        try:
            parsed = tomllib.loads(cfg_path.read_text(encoding="utf-8"))
        except (OSError, tomllib.TOMLDecodeError):
            return self
        raw_key = parsed.get("api_key")
        if isinstance(raw_key, str) and raw_key.strip():
            self.runpod_api_key = raw_key.strip()
        return self


@lru_cache
def get_settings() -> Settings:
    """Return cached Settings instance."""
    return Settings()
