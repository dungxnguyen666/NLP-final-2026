"""Shared structured LLM client protocol and HTTP implementation."""

from __future__ import annotations

import json
import logging
import os
import re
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
# Groq and Cerebras serve the same gpt-oss weights under different IDs and both meter tokens per minute, so they get
# the same completion caps, reasoning effort and waits. That keeps results from the two hosts comparable.
METERED_HOSTS = {"api.groq.com", "api.cerebras.ai"}
GPT_OSS_MODELS = {"openai/gpt-oss-20b", "openai/gpt-oss-120b", "gpt-oss-20b", "gpt-oss-120b"}
GROQ_COMPLETION_LIMITS = {
    "curriculum_spec": 1400,
    "lesson_draft": 4200,
    "lesson_review": 2200,
    "answer_check": 4000,
    "answer_compare": 2400,
    "lesson_coaching": 3000,
    "lesson_patch": 3600,
    "diagnostic_quiz": 1800,
    "request_routing": 500,
    "answer_qa": 3000,
    "answer_qa_check": 6000,
}
# Smallest completion cap worth retrying after HTTP 413. A full lesson does not fit below 3000 tokens, so going
# lower only burns quota on truncated JSON; the caller shortens its prompt instead.
GROQ_COMPLETION_FLOORS = {"lesson_draft": 3000, "lesson_patch": 1800, "lesson_review": 1800}
DEFAULT_COMPLETION_FLOOR = 1200
# Solving, comparing and repairing decide whether answers are right, so they may think longer than the others.
GPT_OSS_REASONING_EFFORT = {
    "answer_check": "medium", "answer_compare": "medium", "lesson_patch": "medium", "answer_qa": "medium",
    "answer_qa_check": "high",
}
# OpenAI's own reasoning models. Some of them do not reason at all unless the request asks for it.
OPENAI_REASONING_MODEL_RE = re.compile(r"^(?:gpt-(?:[5-9]|\d{2})|o\d)")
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
    def from_env(cls, env_file: Path = ENV_FILE, *, prefix: str = "LLM") -> "LLMSettings | None":
        """Read process settings first and fall back to the repo's local .env.

        ``prefix`` selects another provider block, e.g. ``BENCHMARK_LLM`` for ``BENCHMARK_LLM_API_KEY``.
        """
        file_values = dotenv_values(env_file, interpolate=False)

        def value(name: str, default: str = "") -> str:
            return (os.environ.get(name, file_values.get(name)) or default).strip()

        key, model = value(f"{prefix}_API_KEY"), value(f"{prefix}_MODEL")
        if not key and not model:
            return None
        if not key or not model:
            raise LLMError("incomplete_configuration")
        try:
            base_url = value(f"{prefix}_BASE_URL", DEFAULT_BASE_URL)
            url = httpx.URL(base_url)
            if url.scheme not in ("https", "http") or not url.host or url.userinfo or url.query or url.fragment:
                raise LLMError("invalid_base_url")
            is_metered = url.host in METERED_HOSTS
            default_timeout = "45" if is_metered else "20"
            default_retries = "4" if is_metered else "2"
            default_retry_wait = "65" if is_metered else str(MAX_BACKOFF_SECONDS)
            settings = cls(
                model=model,
                api_key=key,
                base_url=base_url,
                timeout_seconds=value("LLM_TIMEOUT_SECONDS", default_timeout),
                max_retries=value("LLM_MAX_RETRIES", default_retries),
                max_retry_wait_seconds=value("LLM_MAX_RETRY_WAIT_SECONDS", default_retry_wait),
            )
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


_STRIPPED_SCHEMA_KEYS = frozenset({
    "title",
    "description",
    "default",
    "additionalProperties",
    "minLength",
    "maxLength",
    "minimum",
    "maximum",
    "exclusiveMinimum",
    "exclusiveMaximum",
    "minItems",
    "pattern",
    "format",
    "discriminator",
})


def _strip_schema_metadata(node: object) -> object:
    if isinstance(node, dict):
        any_of = node.get("anyOf")
        if isinstance(any_of, list):
            if len(any_of) == 2 and {"type": "null"} in any_of:
                other = next(item for item in any_of if item != {"type": "null"})
                return _strip_schema_metadata(other)
            if all(isinstance(item, dict) and set(item.keys()) == {"type"} for item in any_of):
                return {"type": [item["type"] for item in any_of]}
        cleaned: dict[str, object] = {}
        for key, val in node.items():
            if key == "properties" and isinstance(val, dict):
                cleaned[key] = {prop: _strip_schema_metadata(sub) for prop, sub in val.items()}
            elif key in _STRIPPED_SCHEMA_KEYS:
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


# "\frac", "\times", "\right"... written with one backslash are valid JSON escapes (form feed, tab,
# carriage return), so the command would silently lose its first letter instead of failing.
_SWALLOWED_COMMAND_RE = re.compile(
    r"(?<!\\)((?:\\\\)*)\\(?=(?:frac|forall|beta|bar|begin|big|bigcap|bigcup|binom|times|text|tfrac|theta|triangle"
    r"|to|right|rightarrow|rho|neq|neg|notin|nmid)(?![A-Za-z]))"
)
# "\Delta", "\overline", "\{"... with one backslash are not JSON escapes at all, so the whole reply would be unreadable.
_INVALID_ESCAPE_RE = re.compile(r"(?<!\\)((?:\\\\)*)\\(?![\"\\/bfnrt]|u[0-9a-fA-F]{4})")
# Models sometimes write "$Ileft(...\right)$" or "$sqrt{...}$": the opening command has lost its backslash.
_MATH_SPAN_RE = re.compile(r"\$[^$\n]{1,400}\$")
_BARE_DELIMITER_RE = re.compile(r"(?<!\\)(?:left(?=\s*(?:[(\[|]|\\\\\{))|right(?=\s*(?:[)\]|]|\\\\\})))")
_BARE_MATH_CMD_RE = re.compile(
    r"(?<!\\)\b(?:sqrt(?=\s*[\[{])|(?:d|t)?frac(?=\s*\{)|(?:overline|bar|mathbb|binom)(?=\s*\{))"
)


def _repair_latex_commands(raw_json: str) -> str:
    """Restore LaTeX backslashes the model dropped or under-escaped inside raw JSON text."""
    text = _SWALLOWED_COMMAND_RE.sub(lambda m: m.group(1) + "\\\\", raw_json)
    text = _INVALID_ESCAPE_RE.sub(lambda m: m.group(1) + "\\\\", text)

    def _restore_in_math(span: re.Match[str]) -> str:
        fixed = _BARE_DELIMITER_RE.sub(lambda m: "\\\\" + m.group(0), span.group(0))
        return _BARE_MATH_CMD_RE.sub(lambda m: "\\\\" + m.group(0), fixed)

    return _MATH_SPAN_RE.sub(_restore_in_math, text)


def _extract_json_text(content: str | None) -> str:
    text = _repair_latex_commands((content or "").strip())
    if text.startswith("```"):
        lines = text.splitlines()
        if len(lines) >= 2 and lines[0].startswith("```") and lines[-1].strip() == "```":
            return "\n".join(lines[1:-1]).strip()
    if not text.startswith("{") and "{" in text and text.endswith(("}", "```")):
        # Without a forced JSON mode the model may add a sentence before the object.
        return text[text.index("{"):text.rindex("}") + 1]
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


def _schema_retry_note(hint: str) -> str:
    return f"Previous JSON failed schema validation ({hint}). Return one valid JSON object matching the schema."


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
        if self._http.base_url.host == "api.cerebras.ai":
            # Its forced JSON mode cannot write "\Delta" or "\overline" and emits control characters instead.
            del request["response_format"]
        is_groq_host = self._http.base_url.host == "api.groq.com"
        is_metered_host = self._http.base_url.host in METERED_HOSTS
        if is_metered_host and self.settings.model in GPT_OSS_MODELS:
            request["max_completion_tokens"] = GROQ_COMPLETION_LIMITS.get(operation, 1600)
            request["reasoning_effort"] = GPT_OSS_REASONING_EFFORT.get(operation, "low")
        elif self._http.base_url.host == "api.openai.com" and OPENAI_REASONING_MODEL_RE.match(self.settings.model):
            request["reasoning_effort"] = GPT_OSS_REASONING_EFFORT.get(operation, "low")
        groq_completion_cap = request.get("max_completion_tokens")
        completion_floor = GROQ_COMPLETION_FLOORS.get(operation, DEFAULT_COMPLETION_FLOOR)
        started = perf_counter()
        usage: dict[str, int | None] = dict.fromkeys(_Usage.model_fields)
        retries = 0
        error = None
        last_rate_limit_wait = None
        max_retry_wait = self.settings.max_retry_wait_seconds
        retry_note: str | None = None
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
                            {"role": "user", "content": retry_note},
                        ],
                    }
                    if retry_note
                    else request
                )
                retry_note = None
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
                        if choice.finish_reason == "length":
                            # Repeating the same request would be cut off at the same place.
                            retry_note = (
                                "The previous JSON was cut off at the output token limit. Return the complete JSON "
                                "object again but shorter: keep every required field, use concise sentences."
                            )
                        if choice.finish_reason not in ("stop", None):
                            raise ValueError("Incomplete structured output")
                        result = schema.model_validate_json(_extract_json_text(choice.message.content), strict=True)
                        error = None
                        return result

                    status = response.status_code
                    provider_code = _provider_code(response) if status in (400, 429) else None
                    # Groq answers 400 "blocked_api_access" once the monthly spend limit is reached.
                    exhausted_quota = (status, provider_code) in (
                        (429, "insufficient_quota"), (400, "blocked_api_access"),
                    )
                    json_validate_failed = status == 400 and provider_code == "json_validate_failed"
                    groq_413_stepdown = (
                        is_groq_host
                        and status == 413
                        and isinstance(groq_completion_cap, int)
                        and groq_completion_cap > completion_floor
                    )
                    can_retry = not exhausted_quota and (
                        json_validate_failed
                        or groq_413_stepdown
                        or status in (408, 429)
                        or 500 <= status <= 599
                    )
                    retry_after = _retry_after(response) if can_retry else None
                    if groq_413_stepdown:
                        groq_completion_cap = max(completion_floor, groq_completion_cap - 1200)
                        request["max_completion_tokens"] = groq_completion_cap
                    if json_validate_failed:
                        retry_note = _schema_retry_note(r"json_validate_failed; escape all LaTeX backslashes as \\")
                    if status == 429:
                        last_rate_limit_wait = retry_after
                    error = LLMError("insufficient_quota" if exhausted_quota else "api_error", status_code=status)
                except httpx.TimeoutException:
                    error = LLMError("timeout")
                except httpx.TransportError:
                    error = LLMError("network_error")
                except ValidationError as exc:
                    error = LLMError("invalid_response")
                    retry_note = _schema_retry_note(_format_validation_hint(exc))
                except ValueError:
                    error = LLMError("invalid_response")
                except LLMError as refusal:
                    error = refusal
                    can_retry = False

                if not can_retry or attempt == self.settings.max_retries:
                    raise error
                if retry_after is not None and retry_after > max_retry_wait:
                    if error.status_code == 429:
                        error = LLMError("rate_limit_wait_too_long", status_code=429)
                    raise error
                if is_groq_host and error.status_code == 413:
                    base_delay = min(max_retry_wait, 6.0 * (attempt + 1))
                elif is_metered_host and error.status_code == 429 and retry_after is None:
                    base_delay = min(max_retry_wait, 5.0 * (attempt + 1))
                else:
                    base_delay = min(MAX_BACKOFF_SECONDS, max_retry_wait, 0.5 * (2 ** attempt))
                sleep(max(base_delay, retry_after or 0))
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
