"""Shared structured LLM calls and source scoping for lesson agents."""

import json
from contextlib import closing, nullcontext
from typing import TypeVar

from pydantic import BaseModel

from ..llm_client import LLMClient, LLMError, LLMSettings, StructuredLLMClient
from ..schemas import RetrievedContext

Result = TypeVar("Result", bound=BaseModel)


def complete(
    llm: StructuredLLMClient | None,
    *,
    prompt: str,
    payload: dict,
    schema: type[Result],
    operation: str,
) -> Result:
    if llm is None:
        settings = LLMSettings.from_env()
        if settings is None:
            raise LLMError("missing_configuration")
        client_context = closing(LLMClient(settings))
    else:
        client_context = nullcontext(llm)
    with client_context as client:
        return client.complete(
            system_prompt=prompt,
            user_prompt=json.dumps(payload, ensure_ascii=False),
            schema=schema,
            operation=operation,
            prompt_version=f"{operation}-v1",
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
