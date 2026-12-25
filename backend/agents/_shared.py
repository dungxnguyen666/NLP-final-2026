"""Shared structured LLM calls and source scoping for lesson agents."""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import closing, contextmanager, nullcontext
from contextvars import ContextVar
from typing import TypeVar

from pydantic import BaseModel

from ..llm_client import StructuredLLMClient, get_llm_client
from ..schemas import RetrievedContext, TextbookChunk

PROMPT_VERSION_TAG = "v12"
_DATASET_HASH: ContextVar[str | None] = ContextVar("_dataset_hash", default=None)
_TEACHER_REQUEST: ContextVar[str | None] = ContextVar("_teacher_request", default=None)

Result = TypeVar("Result", bound=BaseModel)


@contextmanager
def dataset_hash_context(value: str | None) -> Iterator[None]:
    """Bind a dataset hash for all agent LLM calls within the active workflow."""
    token = _DATASET_HASH.set(value or None)
    try:
        yield
    finally:
        _DATASET_HASH.reset(token)


@contextmanager
def teacher_request_context(value: str | None) -> Iterator[None]:
    """Bind the normalized teacher request for Curriculum and Designer agents."""
    token = _TEACHER_REQUEST.set((value or "").strip() or None)
    try:
        yield
    finally:
        _TEACHER_REQUEST.reset(token)


def current_teacher_request() -> str | None:
    """Return the active teacher natural request if supplied."""
    return _TEACHER_REQUEST.get()


def _compact_chunk(chunk: TextbookChunk, *, max_content_chars: int | None = None) -> dict[str, object]:
    content = chunk.content_md
    if max_content_chars is not None and len(content) > max_content_chars:
        content = content[:max_content_chars].rstrip() + "…"
    return {
        "chunk_id": chunk.chunk_id,
        "lesson_id": chunk.lesson_id,
        "volume": chunk.volume,
        "chapter": chunk.chapter,
        "block_type": chunk.block_type,
        "printed_page": chunk.printed_page,
        "content_md": content,
    }


def compact_context_payload(
    context: RetrievedContext,
    *,
    max_content_chars: int | None = None,
) -> dict[str, object]:
    """Serialize scoped RetrievedContext without boilerplate metadata to reduce prompt tokens."""
    scoped = scope_context(context)
    payload: dict[str, object] = {
        "lesson_id": scoped.lesson_id,
        "allowed_lesson_ids": list(scoped.allowed_lesson_ids),
        "current_lesson_chunks": [
            _compact_chunk(chunk, max_content_chars=max_content_chars)
            for chunk in scoped.current_lesson_chunks
        ],
        "background_chunks": [
            _compact_chunk(chunk, max_content_chars=max_content_chars)
            for chunk in scoped.background_chunks
        ],
    }
    if scoped.scope_note:
        payload["scope_note"] = scoped.scope_note
    if scoped.truncated:
        payload["truncated"] = True
    return payload


def complete(
    llm: StructuredLLMClient | None,
    *,
    prompt: str,
    payload: dict,
    schema: type[Result],
    operation: str,
) -> Result:
    if llm is None:
        client_context = closing(get_llm_client())
    else:
        client_context = nullcontext(llm)
    with client_context as client:
        return client.complete(
            system_prompt=prompt,
            user_prompt=json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
            schema=schema,
            operation=operation,
            prompt_version=f"{operation}-{PROMPT_VERSION_TAG}",
            dataset_hash=_DATASET_HASH.get(),
        )


def scope_context(
    context: RetrievedContext, allowed_chunks: set[str] | None = None,
) -> RetrievedContext:
    allowed_lessons = set(context.allowed_lesson_ids)
    if allowed_chunks is None:
        allowed_chunks = context.all_chunk_ids()
    return context.model_copy(update={
        "current_lesson_chunks": [
            chunk for chunk in context.current_lesson_chunks
            if chunk.lesson_id == context.lesson_id and chunk.chunk_id in allowed_chunks
        ],
        "background_chunks": [
            chunk for chunk in context.background_chunks
            if chunk.lesson_id in allowed_lessons and chunk.chunk_id in allowed_chunks
        ],
    })
