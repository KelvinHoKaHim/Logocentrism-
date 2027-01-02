"""Alibaba Cloud Model Studio Qwen client wrapper (T2.1).

Uses OpenAI-compatible SDK against DashScope HK/SG endpoints with:
- Context Caching static-prefix message ordering
- `enable_thinking=False` enforced by default
- Pydantic v2 structured JSON validation and retry on malformed output
- Native audio input support for Qwen3.8-Omni-Flash voice auto-tagging
"""

from __future__ import annotations

import json
import logging
import re
from copy import deepcopy
from typing import Any, TypeVar

import httpx
from openai import APIStatusError, AsyncOpenAI
from pydantic import BaseModel, ValidationError

from app.config import Settings, get_settings

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)

_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_CODE_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL | re.IGNORECASE)
_JSON_DECODER = json.JSONDecoder()
_RAW_RESPONSE_LIMIT = 8000
_JSON_SCHEMA_REJECT_STATUSES = {400, 404, 422}


class QwenStructuredOutputError(RuntimeError):
    """Raised when Qwen fails to return valid schema-conforming JSON after retries."""

    def __init__(
        self,
        message: str,
        *,
        raw_response: str | None = None,
        cleaned_response: str | None = None,
    ) -> None:
        super().__init__(message)
        self.raw_response = raw_response
        self.cleaned_response = cleaned_response


def _truncate_for_diagnosis(text: str | None, *, limit: int = _RAW_RESPONSE_LIMIT) -> str:
    if not text:
        return ""
    if len(text) <= limit:
        return text
    omitted = len(text) - limit
    return f"{text[:limit]}\n...[truncated {omitted} chars]"


def _json_value_at(text: str, start: int) -> str | None:
    try:
        _, end = _JSON_DECODER.raw_decode(text, start)
    except json.JSONDecodeError:
        return None
    return text[start:end]


def _extract_json_value(text: str) -> str | None:
    """Return the first complete JSON object or array, leaving valid JSON intact."""
    stripped = text.strip()
    if not stripped:
        return None
    try:
        json.loads(stripped)
    except json.JSONDecodeError:
        pass
    else:
        return stripped

    if stripped[0] in "{[":
        # Keep a complete leading value, including JSON followed by trailing prose.
        # Truncated objects/arrays must not be replaced by a nested complete value
        # such as scene_state, which would validate as an empty directing chunk.
        return _json_value_at(stripped, 0)

    for idx, char in enumerate(stripped):
        if char not in "{[":
            continue
        value = _json_value_at(stripped, idx)
        if value is not None:
            return value
    return None


def strip_json_wrappers(raw_text: str) -> str:
    """Strip think blocks, Markdown fences, and surrounding prose around JSON.

    Valid JSON objects and arrays are preserved. Arrays are never sliced into
    concatenated objects by trimming from the first `{` to the last `}`.
    """
    cleaned = _THINK_BLOCK_RE.sub("", raw_text).strip()
    fence_match = _CODE_FENCE_RE.search(cleaned)
    if fence_match:
        fenced = fence_match.group(1).strip()
        extracted = _extract_json_value(fenced)
        if extracted is not None:
            return extracted
        cleaned = fenced
    extracted = _extract_json_value(cleaned)
    return extracted if extracted is not None else cleaned


def _is_nullable_schema(node: dict[str, Any]) -> bool:
    node_type = node.get("type")
    if node_type == "null":
        return True
    if isinstance(node_type, list) and "null" in node_type:
        return True
    for key in ("anyOf", "oneOf"):
        options = node.get(key)
        if isinstance(options, list) and any(
            isinstance(option, dict) and _is_nullable_schema(option) for option in options
        ):
            return True
    return False


def _make_nullable_schema(node: dict[str, Any]) -> dict[str, Any]:
    if _is_nullable_schema(node):
        return node
    return {"anyOf": [node, {"type": "null"}]}


def adapt_schema_for_strict_provider(schema: dict[str, Any]) -> dict[str, Any]:
    """Adapt a Pydantic JSON Schema for providers that require strict objects.

    Every object lists all properties as required and sets additionalProperties
    to false. Fields that were optional in the application schema become
    nullable so omitted values can be expressed as null. Application-side
    Pydantic validation is unchanged.
    """

    def _adapt(node: Any) -> Any:
        if isinstance(node, list):
            return [_adapt(item) for item in node]
        if not isinstance(node, dict):
            return node

        adapted = {key: _adapt(value) for key, value in node.items() if key != "$schema"}
        properties = adapted.get("properties")
        if isinstance(properties, dict):
            originally_required = set(adapted.get("required") or [])
            strict_properties: dict[str, Any] = {}
            for name, prop in properties.items():
                if name not in originally_required and isinstance(prop, dict):
                    strict_properties[name] = _make_nullable_schema(prop)
                else:
                    strict_properties[name] = prop
            adapted["properties"] = strict_properties
            adapted["required"] = list(properties.keys())
            adapted["additionalProperties"] = False
        elif adapted.get("type") == "object":
            adapted.setdefault("additionalProperties", False)
        return adapted

    return _adapt(deepcopy(schema))


def build_json_schema_response_format(response_model: type[BaseModel]) -> dict[str, Any]:
    """Build an OpenAI/OpenRouter `json_schema` response_format payload."""
    return {
        "type": "json_schema",
        "json_schema": {
            "name": response_model.__name__,
            "strict": True,
            "schema": adapt_schema_for_strict_provider(response_model.model_json_schema()),
        },
    }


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


def _schema_retry_prompt(exc: Exception, schema_json: str) -> str:
    return (
        "Your previous JSON output failed schema validation:\n"
        f"{exc}\n"
        "Return ONLY valid JSON that matches this JSON Schema. "
        "Do not wrap the result in an array or rewrite it into a different shape. "
        "Do not include markdown or commentary.\n"
        f"{schema_json}"
    )


def _is_json_schema_rejection(exc: Exception) -> bool:
    status = getattr(exc, "status_code", None)
    if status not in _JSON_SCHEMA_REJECT_STATUSES:
        return False
    text = str(exc).lower()
    needles = (
        "json_schema",
        "response_format",
        "structured",
        "schema",
        "require_parameters",
        "no endpoints",
        "additionalproperties",
        "strict",
    )
    return status == 404 or any(needle in text for needle in needles)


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
        self._json_schema_supported = True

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

    def _response_format(self, response_model: type[BaseModel]) -> dict[str, Any]:
        if self._json_schema_supported:
            return build_json_schema_response_format(response_model)
        return {"type": "json_object"}

    def _extra_body_for_format(
        self,
        extra_body: dict[str, Any],
        response_format: dict[str, Any],
    ) -> dict[str, Any]:
        body = dict(extra_body)
        if self._is_openrouter and response_format.get("type") == "json_schema":
            provider = dict(body.get("provider") or {})
            provider["require_parameters"] = True
            body["provider"] = provider
        return body

    async def _create_chat_completion(
        self,
        *,
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        extra_body: dict[str, Any],
        response_model: type[BaseModel],
    ) -> Any:
        response_format = self._response_format(response_model)
        try:
            return await self._client.chat.completions.create(
                model=model,
                messages=messages,  # type: ignore[arg-type]
                temperature=temperature,
                response_format=response_format,  # type: ignore[arg-type]
                extra_body=self._extra_body_for_format(extra_body, response_format),
            )
        except APIStatusError as exc:
            if response_format.get("type") != "json_schema" or not _is_json_schema_rejection(exc):
                raise
            logger.warning(
                "Provider rejected json_schema response_format (%s); falling back to json_object",
                exc,
            )
            self._json_schema_supported = False
            fallback_format = {"type": "json_object"}
            return await self._client.chat.completions.create(
                model=model,
                messages=messages,  # type: ignore[arg-type]
                temperature=temperature,
                response_format=fallback_format,
                extra_body=extra_body,
            )

    def _raise_structured_output_error(
        self,
        response_model: type[T],
        *,
        attempts: int,
        last_error: Exception | None,
        raw_text: str | None,
        cleaned: str | None,
        audio: bool = False,
    ) -> None:
        source = " from audio" if audio else ""
        raw_excerpt = _truncate_for_diagnosis(raw_text)
        cleaned_excerpt = _truncate_for_diagnosis(cleaned)
        logger.error(
            "Failed to parse valid %s%s after %s attempts: %s | raw_response=%s",
            response_model.__name__,
            source,
            attempts,
            last_error,
            raw_excerpt,
        )
        message = (
            f"Failed to parse valid {response_model.__name__}{source} after {attempts} attempts: "
            f"{last_error}"
        )
        if raw_excerpt:
            message = f"{message}\nRaw model response:\n{raw_excerpt}"
        raise QwenStructuredOutputError(
            message,
            raw_response=raw_text,
            cleaned_response=cleaned_excerpt or cleaned,
        ) from last_error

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
        last_raw: str | None = None
        last_cleaned: str | None = None

        for attempt in range(max_retries + 1):
            response = await self._create_chat_completion(
                model=target_model,
                messages=messages,
                temperature=temperature,
                extra_body=extra_body,
                response_model=response_model,
            )
            raw_text = _extract_message_text(response)
            cleaned = strip_json_wrappers(raw_text)
            last_raw = raw_text
            last_cleaned = cleaned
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
                        "content": _schema_retry_prompt(exc, schema_json),
                    }
                )

        self._raise_structured_output_error(
            response_model,
            attempts=max_retries + 1,
            last_error=last_error,
            raw_text=last_raw,
            cleaned=last_cleaned,
        )
        raise AssertionError("unreachable")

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
        last_raw: str | None = None
        last_cleaned: str | None = None

        for attempt in range(max_retries + 1):
            response = await self._create_chat_completion(
                model=target_model,
                messages=messages,
                temperature=0.1,
                extra_body=extra_body,
                response_model=response_model,
            )
            raw_text = _extract_message_text(response)
            cleaned = strip_json_wrappers(raw_text)
            last_raw = raw_text
            last_cleaned = cleaned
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
                        "content": _schema_retry_prompt(exc, schema_json),
                    }
                )

        self._raise_structured_output_error(
            response_model,
            attempts=max_retries + 1,
            last_error=last_error,
            raw_text=last_raw,
            cleaned=last_cleaned,
            audio=True,
        )
        raise AssertionError("unreachable")

    async def close(self) -> None:
        await self._client.close()
