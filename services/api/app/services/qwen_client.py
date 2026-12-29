"""Alibaba Cloud Model Studio Qwen client wrapper (T2.1).

Uses OpenAI-compatible SDK against DashScope HK/SG endpoints with:
- Context Caching static-prefix message ordering
- `enable_thinking=False` enforced by default
- Pydantic v2 structured JSON validation and retry on malformed output
- Native audio input support for Qwen3.8-Omni-Flash voice auto-tagging
"""

from __future__ import annotations

import json
import re
from typing import Any, TypeVar

import httpx
from openai import AsyncOpenAI
from pydantic import BaseModel, ValidationError

from app.config import Settings, get_settings

T = TypeVar("T", bound=BaseModel)

_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_CODE_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL | re.IGNORECASE)


class QwenStructuredOutputError(RuntimeError):
    """Raised when Qwen fails to return valid schema-conforming JSON after retries."""


def strip_json_wrappers(raw_text: str) -> str:
    """Strip optional <think> blocks and Markdown code fences around JSON output."""
    cleaned = _THINK_BLOCK_RE.sub("", raw_text).strip()
    fence_match = _CODE_FENCE_RE.search(cleaned)
    if fence_match:
        cleaned = fence_match.group(1).strip()
    # Fallback: trim any leading/trailing prose outside outermost braces
    if not cleaned.startswith("{") and "{" in cleaned and "}" in cleaned:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if end > start:
            cleaned = cleaned[start : end + 1]
    return cleaned


def build_cached_messages(
    static_system_prefix: str,
    dynamic_user_prompt: str,
) -> list[dict[str, Any]]:
    """Order static system prompt/schema/Character Bible first for Context Caching."""
    return [
        {
            "role": "system",
            "content": [
                {
                    "type": "text",
                    "text": static_system_prefix,
                    "cache_control": {"type": "ephemeral"},
                }
            ],
        },
        {
            "role": "user",
            "content": dynamic_user_prompt,
        },
    ]


def _extract_message_text(response: Any) -> str:
    content = response.choices[0].message.content
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                parts.append(str(item.get("text", "")))
            elif hasattr(item, "text"):
                parts.append(str(item.text))
        return "\n".join(parts)
    return str(content or "")


class QwenClient:
    """Async Qwen client supporting DashScope and OpenRouter with thinking disabled by default."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        director_model: str | None = None,
        omni_model: str | None = None,
        http_client: httpx.AsyncClient | None = None,
        settings: Settings | None = None,
    ) -> None:
        cfg = settings or get_settings()
        if base_url is not None:
            use_openrouter = "openrouter.ai" in base_url.lower()
        else:
            use_openrouter = cfg.llm_mode == "openrouter" or (
                bool(cfg.openrouter_api_key) and not bool(cfg.dashscope_api_key)
            )
        self._is_openrouter = use_openrouter

        default_headers: dict[str, str] | None = None
        if use_openrouter:
            resolved_base_url = base_url or cfg.openrouter_base_url
            resolved_api_key = api_key or cfg.openrouter_api_key or "missing-key"
            self.director_model = director_model or cfg.openrouter_director_model
            self.omni_model = omni_model or cfg.openrouter_omni_model
            default_headers = {
                "HTTP-Referer": cfg.openrouter_site_url,
                "X-Title": cfg.openrouter_app_name,
            }
        else:
            resolved_base_url = base_url or cfg.dashscope_base_url
            resolved_api_key = api_key or cfg.dashscope_api_key or "missing-key"
            self.director_model = director_model or cfg.qwen_director_model
            self.omni_model = omni_model or cfg.qwen_omni_model

        self._client = AsyncOpenAI(
            api_key=resolved_api_key,
            base_url=resolved_base_url,
            http_client=http_client,
            default_headers=default_headers,
        )

    async def complete_json(
        self,
        response_model: type[T],
        *,
        static_system_prefix: str,
        dynamic_user_prompt: str,
        model: str | None = None,
        enable_thinking: bool = False,
        max_retries: int = 2,
        temperature: float = 0.2,
    ) -> T:
        """Request structured JSON validated against response_model with retry recovery."""
        schema_json = json.dumps(response_model.model_json_schema(), ensure_ascii=False)
        full_prefix = (
            f"{static_system_prefix.rstrip()}\n\n"
            f"Return ONLY valid JSON matching this JSON Schema:\n{schema_json}"
        )
        messages = build_cached_messages(full_prefix, dynamic_user_prompt)
        target_model = model or self.director_model
        extra_body: dict[str, Any] = {"enable_thinking": enable_thinking}
        if self._is_openrouter:
            extra_body["reasoning"] = {"enabled": enable_thinking}
        last_error: Exception | None = None

        for attempt in range(max_retries + 1):
            response = await self._client.chat.completions.create(
                model=target_model,
                messages=messages,  # type: ignore[arg-type]
                temperature=temperature,
                response_format={"type": "json_object"},
                extra_body=extra_body,
            )
            raw_text = _extract_message_text(response)
            cleaned = strip_json_wrappers(raw_text)
            try:
                return response_model.model_validate_json(cleaned)
            except (ValidationError, ValueError) as exc:
                last_error = exc
                if attempt >= max_retries:
                    break
                messages.append({"role": "assistant", "content": raw_text})
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            "Your previous JSON output failed schema validation:\n"
                            f"{exc}\n"
                            "Output ONLY corrected valid JSON with no markdown or commentary."
                        ),
                    }
                )

        raise QwenStructuredOutputError(
            f"Failed to parse valid {response_model.__name__} after {max_retries + 1} attempts: "
            f"{last_error}"
        ) from last_error

    async def complete_audio_json(
        self,
        response_model: type[T],
        *,
        system_prompt: str,
        user_prompt: str,
        audio_b64: str,
        audio_format: str = "wav",
        model: str | None = None,
        max_retries: int = 2,
    ) -> T:
        """Send native audio input to Qwen3.8-Omni-Flash and validate JSON output."""
        schema_json = json.dumps(response_model.model_json_schema(), ensure_ascii=False)
        full_prefix = (
            f"{system_prompt.rstrip()}\n\n"
            f"Return ONLY valid JSON matching this JSON Schema:\n{schema_json}"
        )
        raw_b64 = (
            audio_b64.split(",", 1)[1]
            if audio_b64.startswith("data:") and "," in audio_b64
            else audio_b64
        )
        if self._is_openrouter:
            audio_data_field = raw_b64
            extra_body: dict[str, Any] = {
                "enable_thinking": False,
                "reasoning": {"enabled": False},
            }
        else:
            audio_data_field = f"data:audio/{audio_format};base64,{raw_b64}"
            extra_body = {"enable_thinking": False}

        messages: list[dict[str, Any]] = [
            {
                "role": "system",
                "content": [
                    {
                        "type": "text",
                        "text": full_prefix,
                        "cache_control": {"type": "ephemeral"},
                    }
                ],
            },
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": user_prompt},
                    {
                        "type": "input_audio",
                        "input_audio": {
                            "data": audio_data_field,
                            "format": audio_format,
                        },
                    },
                ],
            },
        ]
        target_model = model or self.omni_model
        last_error: Exception | None = None

        for attempt in range(max_retries + 1):
            response = await self._client.chat.completions.create(
                model=target_model,
                messages=messages,  # type: ignore[arg-type]
                temperature=0.1,
                response_format={"type": "json_object"},
                extra_body=extra_body,
            )
            raw_text = _extract_message_text(response)
            cleaned = strip_json_wrappers(raw_text)
            try:
                return response_model.model_validate_json(cleaned)
            except (ValidationError, ValueError) as exc:
                last_error = exc
                if attempt >= max_retries:
                    break
                messages.append({"role": "assistant", "content": raw_text})
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            f"Previous JSON failed validation:\n{exc}\n"
                            "Output ONLY valid corrected JSON."
                        ),
                    }
                )

        raise QwenStructuredOutputError(
            f"Failed to parse valid {response_model.__name__} from audio after "
            f"{max_retries + 1} attempts: {last_error}"
        ) from last_error

    async def close(self) -> None:
        await self._client.close()
