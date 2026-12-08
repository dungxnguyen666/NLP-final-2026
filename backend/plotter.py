"""Deterministic Matplotlib plot renderer from verified math parameters (TV3 interface)."""

from __future__ import annotations

from pathlib import Path

from .schemas import MathVerificationSpec


def render_plot(
    spec: MathVerificationSpec,
    *,
    output_path: Path | None = None,
) -> bytes:
    """Render a PNG figure from validated mathematical parameters (never arbitrary LLM code)."""
    raise NotImplementedError("TV3 (feat/validators-math) implements render_plot.")
