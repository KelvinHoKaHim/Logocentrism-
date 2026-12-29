"""Application configuration loaded from environment variables."""

from functools import lru_cache
from typing import Literal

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
    llm_mode: Literal["mock", "qwen"] = "mock"
    tts_provider: Literal["mock", "runpod", "runpod_gptsovits"] = "mock"
    tts_model_version: str = "gptsovits-v2pro-1.0"
    auto_seed_demo: bool = True
    job_execution_mode: Literal["inline", "arq"] = "inline"
    web_dist_path: str = ""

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

    # RunPod Serverless & Training
    runpod_api_key: str = ""
    runpod_tts_endpoint_id: str = ""
    runpod_training_image: str = ""
    runpod_training_gpu_type: str = "NVIDIA L4"
    runpod_webhook_secret: str = ""
    public_webhook_base_url: str = ""

    # Cost guardrails
    max_book_estimated_cost_usd: float = 3.00
    daily_user_token_limit: int = 2_000_000
    daily_user_gpu_seconds_limit: int = 3_600


@lru_cache
def get_settings() -> Settings:
    """Return cached Settings instance."""
    return Settings()
