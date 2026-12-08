"""Shared structured LLM client protocol (TV2 interface)."""

from __future__ import annotations

from typing import Protocol, TypeVar, runtime_checkable

from pydantic import BaseModel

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
