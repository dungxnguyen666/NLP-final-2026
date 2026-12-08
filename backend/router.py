"""Request routing for chat, lesson creation, and editing (TV2 interface)."""

from __future__ import annotations

from .llm_client import StructuredLLMClient
from .schemas import LessonPlan, RouteDecision, RoutingRequest


def route_request(
    request: RoutingRequest,
    plan: LessonPlan | None = None,
    *,
    llm: StructuredLLMClient | None = None,
) -> RouteDecision:
    """Route a teacher request to qa, create, edit_activity, replan, or clarify."""
    raise NotImplementedError("TV2 (feat/agents-graph) implements route_request.")
