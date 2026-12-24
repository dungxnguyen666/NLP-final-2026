import json
import logging
from contextlib import closing

import httpx
import pytest
from pydantic import BaseModel

import backend.llm_client as module
from backend.llm_client import LLMClient, LLMError, LLMSettings


class Answer(BaseModel):
    score: int


def reply(content, *, finish_reason="stop", usage=None):
    return httpx.Response(200, json={
        "choices": [{"message": {"content": content}, "finish_reason": finish_reason}],
        "usage": usage or {},
    })


def complete(client):
    return client.complete(
        system_prompt="Give one score.",
        user_prompt="Private classroom prompt",
        schema=Answer,
        operation="test_scoring",
        prompt_version="test-v2",
        dataset_hash="dataset-hash",
    )


def test_settings_read_env_file_with_process_precedence(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text("LLM_MODEL=file-model\nLLM_API_KEY=file-key\nLLM_MAX_RETRIES=1\n")
    for name in ("LLM_API_KEY", "LLM_BASE_URL", "LLM_TIMEOUT_SECONDS", "LLM_MAX_RETRIES"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("LLM_MODEL", "process-model")
    settings = LLMSettings.from_env(env_file)
    assert settings.model == "process-model"
    assert settings.api_key.get_secret_value() == "file-key"
    assert "file-key" not in repr(settings)
    assert settings.max_retries == 1


def test_retries_schema_and_rate_limit_and_logs_only_metadata(monkeypatch, caplog):
    replies = iter([
        httpx.Response(429, headers={"Retry-After": "2"}),
        reply('{"score":"bad"}', usage={"prompt_tokens": 11, "completion_tokens": 3}),
        reply('{"score":5}', usage={"prompt_tokens": 11, "completion_tokens": 2, "total_tokens": 13}),
    ])
    sleeps = []
    monkeypatch.setattr(module, "sleep", sleeps.append)

    def send(request):
        assert request.url.path == "/v1/chat/completions"
        assert request.headers["Authorization"] == "Bearer private-test-key"
        data = json.loads(request.content)
        assert data["response_format"] == {"type": "json_object"}
        assert '"score"' in data["messages"][0]["content"]
        return next(replies)

    with closing(LLMClient(
        LLMSettings(model="demo-model", api_key="private-test-key", max_retries=2),
        transport=httpx.MockTransport(send),
    )) as client, caplog.at_level(logging.INFO, logger=module.__name__):
        assert complete(client).score == 5
        assert client.token_usage.model_dump() == {"prompt_tokens": 22, "completion_tokens": 5, "total_tokens": 27}

    assert sleeps == [2, 1.0]
    record = json.loads(caplog.records[-1].getMessage().split(" ", 1)[1])
    assert record["retries"] == 2
    assert record["status"] == "ok"
    assert record["total_tokens"] == 27
    assert record["model"] == "demo-model"
    assert record["prompt_version"] == "test-v2"
    assert record["dataset_hash"] == "dataset-hash"
    assert record["latency_ms"] >= 0
    assert "Private classroom prompt" not in caplog.text
    assert "private-test-key" not in caplog.text


def test_groq_waits_for_token_window_when_configured(tmp_path, monkeypatch, caplog):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "LLM_API_KEY=fake\nLLM_MODEL=openai/gpt-oss-120b\nLLM_BASE_URL=https://api.groq.com/openai/v1\n"
        "LLM_TIMEOUT_SECONDS=20\nLLM_MAX_RETRIES=2\nLLM_MAX_RETRY_WAIT_SECONDS=65\n",
        encoding="utf-8",
    )
    for name in ("LLM_API_KEY", "LLM_MODEL", "LLM_BASE_URL", "LLM_TIMEOUT_SECONDS", "LLM_MAX_RETRIES", "LLM_MAX_RETRY_WAIT_SECONDS"):
        monkeypatch.delenv(name, raising=False)
    replies = iter([httpx.Response(429, headers={"Retry-After": "37.5"}), reply('{"score":5}')])
    sleeps = []
    monkeypatch.setattr(module, "sleep", sleeps.append)

    def send(request):
        assert request.url.host == "api.groq.com"
        assert request.extensions["timeout"]["read"] == 20
        body = json.loads(request.content)
        assert body["max_completion_tokens"] == 1600
        assert body["reasoning_effort"] == "low"
        return next(replies)

    with closing(LLMClient(
        LLMSettings.from_env(env_file), transport=httpx.MockTransport(send),
    )) as client, caplog.at_level(logging.INFO, logger=module.__name__):
        assert complete(client).score == 5

    assert sleeps == [37.5]
    record = json.loads(caplog.records[-1].getMessage().split(" ", 1)[1])
    assert record["rate_limit_retry_after_seconds"] == 37.5
    assert record["retries"] == 1


@pytest.mark.parametrize("failure,expected_attempts,reason", [
    ("timeout", 3, "timeout"),
    ("server_error", 3, "api_error"),
    ("unauthorized", 1, "api_error"),
    ("quota", 1, "insufficient_quota"),
    ("long_rate_limit", 1, "api_error"),
    ("schema", 3, "invalid_response"),
    ("truncated", 3, "invalid_response"),
    ("refusal", 1, "provider_refusal"),
])
def test_failures_are_bounded(monkeypatch, failure, expected_attempts, reason):
    monkeypatch.setattr(module, "sleep", lambda _: None)
    requests = []

    def send(request):
        requests.append(request)
        if failure == "timeout":
            raise httpx.ReadTimeout("mock timeout", request=request)
        return {
            "server_error": httpx.Response(503),
            "unauthorized": httpx.Response(401, text="provider-secrets"),
            "quota": httpx.Response(429, json={"error": {"code": "insufficient_quota"}}),
            "long_rate_limit": httpx.Response(429, headers={"Retry-After": "30"}),
            "schema": reply('{"score":"5"}'),
            "truncated": reply('{"score":5}', finish_reason="length"),
            "refusal": reply(None, finish_reason="content_filter"),
        }[failure]

    with closing(LLMClient(
        LLMSettings(model="demo-model", api_key="key", max_retries=2),
        transport=httpx.MockTransport(send),
    )) as client, pytest.raises(LLMError) as caught:
        complete(client)
    assert len(requests) == expected_attempts
    assert caught.value.reason == reason
    assert "provider-secrets" not in str(caught.value)


def test_compact_schema_preserves_title_and_description_fields():
    from backend.schemas import Activity, LessonPlan

    compact_plan = json.loads(module._compact_json_schema(LessonPlan))
    compact_activity = json.loads(module._compact_json_schema(Activity))
    assert "title" not in compact_plan
    assert "title" in compact_plan["properties"]
    assert "description" in compact_activity["properties"]


def test_markdown_fenced_json_and_validation_retry_hint(monkeypatch):
    monkeypatch.setattr(module, "sleep", lambda _: None)
    sent_bodies = []
    replies = iter([
        reply('{"score":"bad"}'),
        reply('```json\n{"score": 9}\n```'),
    ])

    def send(request):
        sent_bodies.append(json.loads(request.content))
        return next(replies)

    with closing(LLMClient(
        LLMSettings(model="demo-model", api_key="secret-key", max_retries=1),
        transport=httpx.MockTransport(send),
    )) as client:
        result = client.complete(
            system_prompt="Return score.",
            user_prompt="Private classroom data",
            schema=Answer,
            operation="test_scoring",
            prompt_version="test-v3",
        )

    assert result.score == 9
    assert len(sent_bodies) == 2
    assert len(sent_bodies[1]["messages"]) == 3
    hint_message = sent_bodies[1]["messages"][2]["content"]
    assert "score" in hint_message
    assert "Private classroom data" not in hint_message
    assert "secret-key" not in hint_message


def test_groq_lesson_draft_uses_updated_completion_limit(monkeypatch):
    monkeypatch.setattr(module, "sleep", lambda _: None)
    seen = []

    def send(request):
        seen.append(json.loads(request.content))
        return reply('{"score": 7}')

    with closing(LLMClient(
        LLMSettings(
            model="openai/gpt-oss-120b",
            api_key="key",
            base_url="https://api.groq.com/openai/v1",
        ),
        transport=httpx.MockTransport(send),
    )) as client:
        client.complete(
            system_prompt="Draft",
            user_prompt="Prompt",
            schema=Answer,
            operation="lesson_draft",
            prompt_version="lesson_draft-v3",
        )

    assert seen[0]["max_completion_tokens"] == 4200


def test_groq_json_validate_failed_retries_with_latex_hint(monkeypatch):
    monkeypatch.setattr(module, "sleep", lambda _: None)
    sent_bodies = []
    replies = iter([
        httpx.Response(400, json={"error": {"code": "json_validate_failed"}}),
        reply('{"score":\\bad}'),
        reply('{"score": 8}'),
    ])

    def send(request):
        sent_bodies.append(json.loads(request.content))
        return next(replies)

    with closing(LLMClient(
        LLMSettings(model="openai/gpt-oss-120b", api_key="key", max_retries=2),
        transport=httpx.MockTransport(send),
    )) as client:
        result = client.complete(
            system_prompt="Score",
            user_prompt="Prompt",
            schema=Answer,
            operation="lesson_draft",
            prompt_version="lesson_draft-v3",
        )

    assert result.score == 8
    assert len(sent_bodies) == 3
    assert "LaTeX backslashes" in sent_bodies[1]["messages"][2]["content"]
    assert "LaTeX backslashes" in sent_bodies[2]["messages"][2]["content"]


def test_from_env_defaults_groq_retry_wait_to_65_and_keeps_non_groq_at_8(tmp_path, monkeypatch):
    for name in ("LLM_API_KEY", "LLM_MODEL", "LLM_BASE_URL", "LLM_TIMEOUT_SECONDS", "LLM_MAX_RETRIES", "LLM_MAX_RETRY_WAIT_SECONDS"):
        monkeypatch.delenv(name, raising=False)

    groq_env = tmp_path / "groq.env"
    groq_env.write_text(
        "LLM_API_KEY=fake\nLLM_MODEL=openai/gpt-oss-120b\nLLM_BASE_URL=https://api.groq.com/openai/v1\n",
        encoding="utf-8",
    )
    groq_settings = LLMSettings.from_env(groq_env)
    assert groq_settings.timeout_seconds == 45
    assert groq_settings.max_retries == 4
    assert groq_settings.max_retry_wait_seconds == 65

    other_env = tmp_path / "other.env"
    other_env.write_text(
        "LLM_API_KEY=fake\nLLM_MODEL=gpt-4o-mini\nLLM_BASE_URL=https://api.openai.com/v1\n",
        encoding="utf-8",
    )
    other_settings = LLMSettings.from_env(other_env)
    assert other_settings.timeout_seconds == 20
    assert other_settings.max_retries == 2
    assert other_settings.max_retry_wait_seconds == 8


def test_groq_413_steps_down_completion_cap_and_retries(monkeypatch):
    sleeps = []
    sent_bodies = []
    monkeypatch.setattr(module, "sleep", sleeps.append)
    replies = iter([
        httpx.Response(413),
        reply('{"score": 10}'),
    ])

    def send(request):
        sent_bodies.append(json.loads(request.content))
        return next(replies)

    with closing(LLMClient(
        LLMSettings(
            model="openai/gpt-oss-120b",
            api_key="key",
            base_url="https://api.groq.com/openai/v1",
            max_retries=2,
            max_retry_wait_seconds=65,
        ),
        transport=httpx.MockTransport(send),
    )) as client:
        result = client.complete(
            system_prompt="Draft",
            user_prompt="Prompt",
            schema=Answer,
            operation="lesson_draft",
            prompt_version="lesson_draft-v3",
        )

    assert result.score == 10
    assert [b["max_completion_tokens"] for b in sent_bodies] == [4200, 3000]
    assert sleeps == [6.0]
