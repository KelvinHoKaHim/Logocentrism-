"""Tests for QwenClient caching prefix, enable_thinking guard, and JSON retries (T2.1)."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from pydantic import BaseModel

from app.services.director.schemas import FictionChunkOutput
from app.services.qwen_client import (
    QwenClient,
    QwenStructuredOutputError,
    adapt_schema_for_strict_provider,
    strip_json_wrappers,
)


class _SamplePayload(BaseModel):
    speaker: str
    score: int


def _make_chat_response(content: str) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "id": "chatcmpl-test",
            "object": "chat.completion",
            "created": 1735000000,
            "model": "qwen4-max",
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": content},
                    "finish_reason": "stop",
                }
            ],
        },
    )


async def test_qwen_client_enforces_thinking_false_and_context_cache_prefix() -> None:
    captured_bodies: list[dict[str, Any]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        captured_bodies.append(body)
        return _make_chat_response('{"speaker": "Narrator", "score": 9}')

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http_client:
        client = QwenClient(
            api_key="test-key",
            base_url="https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
            director_model="qwen4-max",
            http_client=http_client,
        )
        result = await client.complete_json(
            _SamplePayload,
            static_system_prefix="STATIC_DIRECTOR_PROMPT",
            dynamic_user_prompt="DYNAMIC_CHUNK",
        )

    assert result == _SamplePayload(speaker="Narrator", score=9)
    assert len(captured_bodies) == 1
    body = captured_bodies[0]
    assert body["enable_thinking"] is False
    assert body["model"] == "qwen4-max"
    first_msg = body["messages"][0]
    assert first_msg["role"] == "system"
    assert first_msg["content"][0]["cache_control"] == {"type": "ephemeral"}
    assert "STATIC_DIRECTOR_PROMPT" in first_msg["content"][0]["text"]
    assert body["messages"][1]["role"] == "user"
    assert body["messages"][1]["content"] == "DYNAMIC_CHUNK"


async def test_qwen_client_retries_malformed_json_and_supports_thinking_override() -> None:
    replies = [
        "```json\n{bad json\n```",
        '<think>matching aliases</think>\n```json\n{"speaker": "Julian Vance", "score": 10}\n```',
    ]
    captured_thinking: list[bool] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        captured_thinking.append(bool(body["enable_thinking"]))
        return _make_chat_response(replies.pop(0))

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http_client:
        client = QwenClient(
            api_key="test-key",
            base_url="https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
            http_client=http_client,
        )
        result = await client.complete_json(
            _SamplePayload,
            static_system_prefix="PREFIX",
            dynamic_user_prompt="PROMPT",
            enable_thinking=True,
            max_retries=2,
        )

    assert result == _SamplePayload(speaker="Julian Vance", score=10)
    assert captured_thinking == [True, True]


async def test_qwen_client_raises_after_max_retries() -> None:
    def _handler(_request: httpx.Request) -> httpx.Response:
        return _make_chat_response('{"speaker": "MissingScore"}')

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http_client:
        client = QwenClient(
            api_key="test-key",
            base_url="https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
            http_client=http_client,
        )
        with pytest.raises(QwenStructuredOutputError):
            await client.complete_json(
                _SamplePayload,
                static_system_prefix="PREFIX",
                dynamic_user_prompt="PROMPT",
                max_retries=1,
            )


async def test_qwen_client_audio_json_uses_omni_model_and_thinking_false() -> None:
    captured_bodies: list[dict[str, Any]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        captured_bodies.append(json.loads(request.content.decode("utf-8")))
        return _make_chat_response('{"speaker": "VoiceSample", "score": 8}')

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http_client:
        client = QwenClient(
            api_key="test-key",
            base_url="https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
            omni_model="qwen3.8-omni-flash",
            http_client=http_client,
        )
        result = await client.complete_audio_json(
            _SamplePayload,
            system_prompt="TAG_AUDIO",
            user_prompt="Analyze voice",
            audio_b64="AAAA",
        )

    assert result.speaker == "VoiceSample"
    body = captured_bodies[0]
    assert body["model"] == "qwen3.8-omni-flash"
    assert body["enable_thinking"] is False
    audio_part = body["messages"][1]["content"][1]
    assert audio_part["type"] == "input_audio"
    assert audio_part["input_audio"]["data"].startswith("data:audio/wav;base64,")


async def test_qwen_client_openrouter_text_and_thinking_toggle() -> None:
    from app.config import Settings

    captured: list[tuple[str, dict[str, Any], dict[str, str]]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        captured.append(
            (
                str(request.url),
                json.loads(request.content.decode("utf-8")),
                dict(request.headers),
            )
        )
        return _make_chat_response('{"speaker": "Narrator", "score": 7}')

    settings = Settings(
        app_env="test",
        llm_mode="openrouter",
        openrouter_api_key="or-test",
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http_client:
        client = QwenClient(settings=settings, http_client=http_client)
        r1 = await client.complete_json(
            _SamplePayload,
            static_system_prefix="PREFIX",
            dynamic_user_prompt="CHUNK",
        )
        r2 = await client.complete_json(
            _SamplePayload,
            static_system_prefix="PREFIX",
            dynamic_user_prompt="ALIAS_PASS",
            enable_thinking=True,
        )

    assert r1.score == 7 and r2.score == 7
    url0, body0, headers0 = captured[0]
    assert url0 == "https://openrouter.ai/api/v1/chat/completions"
    assert body0["model"] == "qwen/qwen4-max"
    assert body0["enable_thinking"] is False
    assert body0["reasoning"] == {"enabled": False}
    assert headers0.get("http-referer") == settings.openrouter_site_url
    assert headers0.get("x-title") == settings.openrouter_app_name

    _, body1, _ = captured[1]
    assert body1["enable_thinking"] is True
    assert body1["reasoning"] == {"enabled": True}


async def test_qwen_client_openrouter_audio_sends_raw_base64() -> None:
    from app.config import Settings

    captured_bodies: list[dict[str, Any]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        captured_bodies.append(json.loads(request.content.decode("utf-8")))
        return _make_chat_response('{"speaker": "VoiceSample", "score": 9}')

    settings = Settings(
        app_env="test",
        llm_mode="openrouter",
        openrouter_api_key="or-test",
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http_client:
        client = QwenClient(settings=settings, http_client=http_client)
        res = await client.complete_audio_json(
            _SamplePayload,
            system_prompt="TAG_AUDIO",
            user_prompt="Analyze voice",
            audio_b64="data:audio/wav;base64,AAAA",
        )

    assert res.score == 9
    body = captured_bodies[0]
    assert body["model"] == "qwen/qwen3.8-omni-flash"
    assert body["enable_thinking"] is False
    assert body["reasoning"] == {"enabled": False}
    audio_part = body["messages"][1]["content"][1]
    assert audio_part["type"] == "input_audio"
    assert audio_part["input_audio"]["data"] == "AAAA"
    assert audio_part["input_audio"]["format"] == "wav"


def test_settings_loads_runpod_api_key_from_config_toml(
    tmp_path: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.config import Settings

    cfg_file = tmp_path / "config.toml"
    cfg_file.write_text('api_key = "rp_from_toml_fixture"\n', encoding="utf-8")
    monkeypatch.setenv("RUNPOD_CONFIG_PATH", str(cfg_file))

    dev_settings = Settings(app_env="development", runpod_api_key="")
    assert dev_settings.runpod_api_key == "rp_from_toml_fixture"

    test_settings = Settings(app_env="test", runpod_api_key="")
    assert test_settings.runpod_api_key == ""


_FICTION_LINE_ARRAY = """[
    {
        "line_index": 0,
        "speaker": "Narrator",
        "style_prompt": "(calm, atmospheric, measured pace)",
        "pause_after_ms": 450,
        "sfx_cue": null,
        "spoken_text_override": null
    },
    {
        "line_index": 1,
        "speaker": "Mei",
        "style_prompt": "(tense, restrained)",
        "pause_after_ms": 500,
        "sfx_cue": null,
        "spoken_text_override": null
    }
]"""


def test_strip_json_wrappers_keeps_valid_array_intact() -> None:
    cleaned = strip_json_wrappers(_FICTION_LINE_ARRAY)
    parsed = json.loads(cleaned)
    assert isinstance(parsed, list)
    assert parsed[0]["line_index"] == 0
    assert parsed[1]["line_index"] == 1
    assert cleaned.lstrip().startswith("[")
    assert cleaned.rstrip().endswith("]")


def test_strip_json_wrappers_does_not_promote_nested_scene_state_from_truncated_chunk() -> None:
    raw = """{
  "scene_state": {
    "location": "Unknown",
    "pov_character": "Narrator",
    "characters_present": ["Narrator"],
    "scene_tension": "low",
    "bgm_mood": null,
    "ambience": null
  },
  "new_characters": [],
  "lines": [
    {"line_index": 50, "speaker": "Narrator"
"""
    cleaned = strip_json_wrappers(raw)
    assert cleaned.lstrip().startswith("{")
    assert '"lines"' in cleaned
    with pytest.raises(ValueError):
        FictionChunkOutput.model_validate_json(cleaned)


def test_strip_json_wrappers_keeps_valid_object_and_strips_wrappers() -> None:
    raw = (
        "<think>plan the chunk</think>\n"
        "Here is the directing JSON:\n"
        "```json\n"
        '{"speaker": "Narrator", "score": 9}\n'
        "```\n"
        "Thanks."
    )
    cleaned = strip_json_wrappers(raw)
    assert json.loads(cleaned) == {"speaker": "Narrator", "score": 9}


def test_adapt_schema_for_strict_provider_requires_properties() -> None:
    adapted = adapt_schema_for_strict_provider(FictionChunkOutput.model_json_schema())
    assert adapted["additionalProperties"] is False
    assert set(adapted["required"]) == {"scene_state", "new_characters", "lines"}
    line_schema = adapted["$defs"]["FictionDirectedLine"]
    assert line_schema["additionalProperties"] is False
    assert set(line_schema["required"]) == {
        "line_index",
        "speaker",
        "style_prompt",
        "pause_after_ms",
        "sfx_cue",
        "spoken_text_override",
        "scene_bgm_mood",
        "scene_ambience",
    }
    # Application model still accepts omitted defaulted fields.
    parsed = FictionChunkOutput.model_validate(
        {"lines": [{"line_index": 0, "speaker": "Narrator"}]}
    )
    assert parsed.lines[0].pause_after_ms == 450


async def test_qwen_client_sends_strict_json_schema_response_format() -> None:
    captured_bodies: list[dict[str, Any]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        captured_bodies.append(json.loads(request.content.decode("utf-8")))
        return _make_chat_response('{"speaker": "Narrator", "score": 9}')

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http_client:
        client = QwenClient(
            api_key="test-key",
            base_url="https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
            http_client=http_client,
        )
        result = await client.complete_json(
            _SamplePayload,
            static_system_prefix="PREFIX",
            dynamic_user_prompt="PROMPT",
        )

    assert result.score == 9
    response_format = captured_bodies[0]["response_format"]
    assert response_format["type"] == "json_schema"
    assert response_format["json_schema"]["strict"] is True
    assert response_format["json_schema"]["name"] == "_SamplePayload"
    schema = response_format["json_schema"]["schema"]
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == {"speaker", "score"}


async def test_qwen_client_falls_back_to_json_object_when_schema_rejected() -> None:
    captured_formats: list[str] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        captured_formats.append(body["response_format"]["type"])
        if body["response_format"]["type"] == "json_schema":
            return httpx.Response(
                400,
                json={"error": {"message": "json_schema is not supported", "code": 400}},
            )
        return _make_chat_response('{"speaker": "Narrator", "score": 4}')

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http_client:
        client = QwenClient(
            api_key="test-key",
            base_url="https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
            http_client=http_client,
        )
        result = await client.complete_json(
            _SamplePayload,
            static_system_prefix="PREFIX",
            dynamic_user_prompt="PROMPT",
        )

    assert result == _SamplePayload(speaker="Narrator", score=4)
    assert captured_formats == ["json_schema", "json_object"]


async def test_qwen_client_does_not_slice_json_array_into_objects() -> None:
    replies = [
        _FICTION_LINE_ARRAY,
        json.dumps(
            {
                "scene_state": {"location": "Pier"},
                "new_characters": [],
                "lines": [
                    {"line_index": 0, "speaker": "Narrator"},
                    {"line_index": 1, "speaker": "Mei"},
                ],
            }
        ),
    ]
    captured_retry_prompts: list[str] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        if len(body["messages"]) > 2:
            captured_retry_prompts.append(body["messages"][-1]["content"])
        return _make_chat_response(replies.pop(0))

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http_client:
        client = QwenClient(
            api_key="test-key",
            base_url="https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
            http_client=http_client,
        )
        result = await client.complete_json(
            FictionChunkOutput,
            static_system_prefix="PREFIX",
            dynamic_user_prompt="PROMPT",
            max_retries=2,
        )

    assert [line.speaker for line in result.lines] == ["Narrator", "Mei"]
    assert captured_retry_prompts
    retry = captured_retry_prompts[0]
    assert "failed schema validation" in retry
    assert "JSON Schema" in retry
    # The invalid array must be rejected as-is rather than rewritten into {"lines": [...]}.
    validation_excerpt = retry.split("failed schema validation:", 1)[1].split("Return ONLY", 1)[0]
    assert '"lines"' not in validation_excerpt


async def test_qwen_client_retries_schema_invalid_json_without_rewriting() -> None:
    replies = [
        '{"speaker": "Narrator"}',
        '{"speaker": "Julian Vance", "score": 10}',
    ]
    assistant_payloads: list[str] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        if len(body["messages"]) >= 3 and body["messages"][-2]["role"] == "assistant":
            assistant_payloads.append(body["messages"][-2]["content"])
        return _make_chat_response(replies.pop(0))

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http_client:
        client = QwenClient(
            api_key="test-key",
            base_url="https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
            http_client=http_client,
        )
        result = await client.complete_json(
            _SamplePayload,
            static_system_prefix="PREFIX",
            dynamic_user_prompt="PROMPT",
            max_retries=1,
        )

    assert result == _SamplePayload(speaker="Julian Vance", score=10)
    assert assistant_payloads == ['{"speaker": "Narrator"}']


async def test_qwen_client_preserves_raw_response_after_parse_failure() -> None:
    raw = _FICTION_LINE_ARRAY

    def _handler(_request: httpx.Request) -> httpx.Response:
        return _make_chat_response(raw)

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http_client:
        client = QwenClient(
            api_key="test-key",
            base_url="https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
            http_client=http_client,
        )
        with pytest.raises(QwenStructuredOutputError) as exc_info:
            await client.complete_json(
                FictionChunkOutput,
                static_system_prefix="PREFIX",
                dynamic_user_prompt="PROMPT",
                max_retries=0,
            )

    err = exc_info.value
    assert err.raw_response == raw
    assert '"line_index": 0' in str(err)
    assert "Raw model response:" in str(err)
    parsed_cleaned = json.loads(err.cleaned_response or "")
    assert isinstance(parsed_cleaned, list)


async def test_qwen_client_openrouter_json_schema_requires_supported_parameters() -> None:
    from app.config import Settings

    captured_bodies: list[dict[str, Any]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        captured_bodies.append(json.loads(request.content.decode("utf-8")))
        return _make_chat_response('{"speaker": "Narrator", "score": 7}')

    settings = Settings(
        app_env="test",
        llm_mode="openrouter",
        openrouter_api_key="or-test",
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http_client:
        client = QwenClient(settings=settings, http_client=http_client)
        await client.complete_json(
            _SamplePayload,
            static_system_prefix="PREFIX",
            dynamic_user_prompt="CHUNK",
        )

    body = captured_bodies[0]
    assert body["response_format"]["type"] == "json_schema"
    assert body["provider"]["require_parameters"] is True


async def test_qwen_client_audio_json_requests_schema_and_parses_object() -> None:
    captured_bodies: list[dict[str, Any]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        captured_bodies.append(json.loads(request.content.decode("utf-8")))
        return _make_chat_response('{"speaker": "VoiceSample", "score": 8}')

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http_client:
        client = QwenClient(
            api_key="test-key",
            base_url="https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
            omni_model="qwen3.8-omni-flash",
            http_client=http_client,
        )
        result = await client.complete_audio_json(
            _SamplePayload,
            system_prompt="TAG_AUDIO",
            user_prompt="Analyze voice",
            audio_b64="AAAA",
        )

    assert result.speaker == "VoiceSample"
    assert captured_bodies[0]["response_format"]["type"] == "json_schema"
