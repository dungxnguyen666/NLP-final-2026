"""Deterministic SymPy verification for whitelisted math problems (TV3 interface)."""

from __future__ import annotations

from .schemas import LessonPlan, MathVerificationResult, MathVerificationSpec


def verify_math(
    spec: MathVerificationSpec,
    *,
    timeout_ms: int = 1000,
) -> MathVerificationResult:
    """Verify a whitelisted math specification without executing arbitrary LLM expressions."""
    raise NotImplementedError("TV3 (feat/validators-math) implements verify_math.")


def verify_plan_math(
    plan: LessonPlan,
    *,
    timeout_ms: int = 1000,
) -> list[MathVerificationResult]:
    """Verify every tier task inside a lesson plan and classify UNSUPPORTED items explicitly."""
    raise NotImplementedError("TV3 (feat/validators-math) implements verify_plan_math.")
