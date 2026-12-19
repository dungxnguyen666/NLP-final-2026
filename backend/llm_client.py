"""Shared structured LLM client protocol and HTTP implementation."""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from functools import lru_cache
from math import isfinite
from pathlib import Path
from threading import Lock
from time import perf_counter, sleep
from typing import Protocol, TypeVar, runtime_checkable

import httpx
from dotenv import dotenv_values
from pydantic import BaseModel, Field, SecretStr, ValidationError

from .schemas import TokenUsage

logger = logging.getLogger(__name__)
DEFAULT_BASE_URL = "https://api.openai.com/v1"
ENV_FILE = Path(__file__).resolve().parents[1] / ".env"
MAX_BACKOFF_SECONDS = 8
GROQ_GPT_OSS_MODELS = {"openai/gpt-oss-20b", "openai/gpt-oss-120b"}
GROQ_COMPLETION_LIMITS = {
    "curriculum_spec": 1400,
    "lesson_draft": 4200,
    "lesson_review": 1800,
    "lesson_patch": 2200,
    "request_routing": 500,
}
Schema = TypeVar("Schema", bound=BaseModel)
SchemaT = TypeVar("SchemaT", bound=BaseModel)


@runtime_checkable
class StructuredLLMClient(Protocol):
    """Shared contract implemented by both real LLMClient (TV2) and MockLLMClient (tests)."""

    def complete(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        schema: type[SchemaT],
        operation: str,
        prompt_version: str,
        dataset_hash: str | None = None,
    ) -> SchemaT:
        """Return a Pydantic-validated structured output object."""
        ...


class LLMError(RuntimeError):
    """A provider or response failure safe to report without provider content."""

    def __init__(self, reason: str, *, status_code: int | None = None):
        super().__init__(f"LLM request failed: {reason}")
        self.reason = reason
        self.status_code = status_code


class LLMSettings(BaseModel):
    model: str = Field(min_length=1)
    api_key: SecretStr
    base_url: str = DEFAULT_BASE_URL
    timeout_seconds: float = Field(default=20, gt=0, le=120)
    max_retries: int = Field(default=2, ge=0, le=5)
    max_retry_wait_seconds: float = Field(default=MAX_BACKOFF_SECONDS, ge=0, le=120)

    @classmethod
    def from_env(cls, env_file: Path = ENV_FILE) -> "LLMSettings | None":
        """Read process settings first and fall back to the repo's local .env."""
        file_values = dotenv_values(env_file, interpolate=False)

        def value(name: str, default: str = "") -> str:
            return (os.environ.get(name, file_values.get(name)) or default).strip()

        key, model = value("LLM_API_KEY"), value("LLM_MODEL")
        if not key and not model:
            return None
        if not key or not model:
            raise LLMError("incomplete_configuration")
        try:
            settings = cls(
                model=model,
                api_key=key,
                base_url=value("LLM_BASE_URL", DEFAULT_BASE_URL),
                timeout_seconds=value("LLM_TIMEOUT_SECONDS", "20"),
                max_retries=value("LLM_MAX_RETRIES", "2"),
                max_retry_wait_seconds=value("LLM_MAX_RETRY_WAIT_SECONDS", str(MAX_BACKOFF_SECONDS)),
            )
            url = httpx.URL(settings.base_url)
            if url.scheme not in ("https", "http") or not url.host or url.userinfo or url.query or url.fragment:
                raise LLMError("invalid_base_url")
        except (ValidationError, httpx.InvalidURL):
            raise LLMError("invalid_configuration") from None
        return settings


class _Usage(BaseModel):
    prompt_tokens: int | None = Field(default=None, ge=0)
    completion_tokens: int | None = Field(default=None, ge=0)
    total_tokens: int | None = Field(default=None, ge=0)


class _ProviderMessage(BaseModel):
    content: str | None = None
    refusal: str | None = None


class _Choice(BaseModel):
    message: _ProviderMessage
    finish_reason: str | None = None


class _ProviderResponse(BaseModel):
    choices: list[_Choice] = Field(min_length=1)


def _strip_schema_metadata(node: object) -> object:
    if isinstance(node, dict):
        cleaned: dict[str, object] = {}
        for key, val in node.items():
            if key == "properties" and isinstance(val, dict):
                cleaned[key] = {prop: _strip_schema_metadata(sub) for prop, sub in val.items()}
            elif key in ("title", "description") and isinstance(val, str):
                continue
            else:
                cleaned[key] = _strip_schema_metadata(val)
        return cleaned
    if isinstance(node, list):
        return [_strip_schema_metadata(item) for item in node]
    return node


@lru_cache(maxsize=32)
def _compact_json_schema(schema: type[BaseModel]) -> str:
    return json.dumps(
        _strip_schema_metadata(schema.model_json_schema()),
        ensure_ascii=False,
        separators=(",", ":"),
    )


def _extract_json_text(content: str | None) -> str:
    text = (content or "").strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if len(lines) >= 2 and lines[0].startswith("```") and lines[-1].strip() == "```":
            return "\n".join(lines[1:-1]).strip()
    return text


def _format_validation_hint(exc: ValidationError) -> str:
    parts = []
    has_json_invalid = False
    for err in exc.errors()[:3]:
        loc = ".".join(str(part) for part in err.get("loc", ())) or "root"
        err_type = err.get("type", "invalid")
        if err_type == "json_invalid":
            has_json_invalid = True
        parts.append(f"{loc}: {err_type}")
    if has_json_invalid:
        parts.append(r"escape all LaTeX backslashes as \\")
    return "; ".join(parts)


def _retry_after(response: httpx.Response) -> float | None:
    value = response.headers.get("Retry-After")
    if not value:
        return None
    try:
        delay = float(value)
        return max(0, delay) if isfinite(delay) else None
    except ValueError:
        try:
            deadline = parsedate_to_datetime(value)
            if deadline.tzinfo is None:
                deadline = deadline.replace(tzinfo=timezone.utc)
            return max(0, (deadline - datetime.now(timezone.utc)).total_seconds())
        except (TypeError, ValueError, OverflowError):
            return None


def _provider_code(response: httpx.Response) -> str | None:
    try:
        return response.json()["error"]["code"]
    except (ValueError, TypeError, KeyError):
        return None


class LLMClient:
    """Share one synchronous HTTP connection pool across agents."""

    def __init__(self, settings: LLMSettings, *, transport: httpx.BaseTransport | None = None):
        self.settings = settings
        self._usage_lock = Lock()
        self._token_usage = TokenUsage()
        self._http = httpx.Client(
            base_url=settings.base_url.rstrip("/") + "/",
            headers={"Authorization": f"Bearer {settings.api_key.get_secret_value()}"},
            timeout=settings.timeout_seconds,
            transport=transport,
        )

    def close(self) -> None:
        self._http.close()

    @property
    def token_usage(self) -> TokenUsage:
        with self._usage_lock:
            return self._token_usage.model_copy()

    def complete(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        schema: type[Schema],
        operation: str,
        prompt_version: str,
        dataset_hash: str | None = None,
    ) -> Schema:
        """Request a JSON object and validate it against the caller's Pydantic model."""
        base_messages = [
            {"role": "system", "content": (
                f"{system_prompt}\nReturn one JSON object matching this JSON Schema:\n"
                f"{_compact_json_schema(schema)}"
            )},
            {"role": "user", "content": user_prompt},
        ]
        request = {
            "model": self.settings.model,
            "messages": list(base_messages),
            "response_format": {"type": "json_object"},
        }
        if self._http.base_url.host == "api.groq.com" and self.settings.model in GROQ_GPT_OSS_MODELS:
            request["max_completion_tokens"] = GROQ_COMPLETION_LIMITS.get(operation, 1600)
            request["reasoning_effort"] = "low"
        started = perf_counter()
        usage: dict[str, int | None] = dict.fromkeys(_Usage.model_fields)
        retries = 0
        error = None
        last_rate_limit_wait = None
        max_retry_wait = self.settings.max_retry_wait_seconds
        schema_hint: str | None = None
        try:
            for attempt in range(self.settings.max_retries + 1):
                retries = attempt
                retry_after = None
                can_retry = True
                attempt_request = (
                    {
                        **request,
                        "messages": [
                            *base_messages,
                            {
                                "role": "user",
                                "content": (
                                    f"Previous JSON failed schema validation ({schema_hint}). "
                                    "Return one valid JSON object matching the schema."
                                ),
                            },
                        ],
                    }
                    if schema_hint
                    else request
                )
                schema_hint = None
                try:
                    response = self._http.post("chat/completions", json=attempt_request)
                    if response.is_success:
                        payload = response.json()
                        try:
                            counts = _Usage.model_validate(payload.get("usage") or {})
                        except (AttributeError, ValidationError):
                            counts = _Usage()
                        token_counts = counts.model_dump()
                        if counts.total_tokens is None and (counts.prompt_tokens is not None or counts.completion_tokens is not None):
                            token_counts["total_tokens"] = (counts.prompt_tokens or 0) + (counts.completion_tokens or 0)
                        for field, count in token_counts.items():
                            if count is not None:
                                usage[field] = (usage[field] or 0) + count
                        choice = _ProviderResponse.model_validate(payload).choices[0]
                        if choice.message.refusal or choice.finish_reason == "content_filter":
                            raise LLMError("provider_refusal")
                        if choice.finish_reason not in ("stop", None):
                            raise ValueError("Incomplete structured output")
                        result = schema.model_validate_json(_extract_json_text(choice.message.content), strict=True)
                        error = None
                        return result

                    status = response.status_code
                    provider_code = _provider_code(response) if status in (400, 429) else None
                    exhausted_quota = status == 429 and provider_code == "insufficient_quota"
                    json_validate_failed = status == 400 and provider_code == "json_validate_failed"
                    can_retry = not exhausted_quota and (
                        json_validate_failed or status in (408, 429) or 500 <= status <= 599
                    )
                    retry_after = _retry_after(response) if can_retry else None
                    if json_validate_failed:
                        schema_hint = r"json_validate_failed; escape all LaTeX backslashes as \\"
                    if status == 429:
                        last_rate_limit_wait = retry_after
                    error = LLMError("insufficient_quota" if exhausted_quota else "api_error", status_code=status)
                except httpx.TimeoutException:
                    error = LLMError("timeout")
                except httpx.TransportError:
                    error = LLMError("network_error")
                except ValidationError as exc:
                    error = LLMError("invalid_response")
                    schema_hint = _format_validation_hint(exc)
                except ValueError:
                    error = LLMError("invalid_response")
                except LLMError as refusal:
                    error = refusal
                    can_retry = False

                if not can_retry or attempt == self.settings.max_retries:
                    raise error
                if retry_after is not None and retry_after > max_retry_wait:
                    raise error
                delay = min(MAX_BACKOFF_SECONDS, max_retry_wait, 0.5 * (2 ** attempt))
                sleep(max(delay, retry_after or 0))
        finally:
            prompt_tokens = usage["prompt_tokens"] or 0
            completion_tokens = usage["completion_tokens"] or 0
            total_tokens = usage["total_tokens"] or 0
            with self._usage_lock:
                self._token_usage.prompt_tokens += prompt_tokens
                self._token_usage.completion_tokens += completion_tokens
                self._token_usage.total_tokens += total_tokens
            metrics = {
                "operation": operation,
                "model": self.settings.model,
                "prompt_version": prompt_version,
                "dataset_hash": dataset_hash,
                "latency_ms": round((perf_counter() - started) * 1000),
                "retries": retries,
                "status": error.reason if error else "ok",
                "http_status": error.status_code if error else None,
                "rate_limit_retry_after_seconds": last_rate_limit_wait,
                **usage,
            }
            logger.log(logging.WARNING if error else logging.INFO, "llm_call %s", json.dumps(metrics))


def get_llm_client(env_file: Path = ENV_FILE) -> LLMClient:
    """Build an LLMClient from process environment or local .env settings."""
    settings = LLMSettings.from_env(env_file)
    if settings is None:
        raise LLMError("missing_configuration")
    return LLMClient(settings)
