"""Deterministic Matplotlib plot renderer from verified math parameters (TV3)."""

from __future__ import annotations

import io
import math
from collections import Counter
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")

import numpy as np
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from matplotlib.gridspec import GridSpec
from matplotlib.lines import Line2D
from matplotlib.patches import Patch
from matplotlib.ticker import MaxNLocator
from sympy import Rational, simplify, sqrt

from .schemas import (
    BinomialTermSpec,
    ClassicalProbabilitySpec,
    CombinatoricsSpec,
    FiniteSetSpec,
    LinearInequalityPointSpec,
    MathVerificationSpec,
    NumberLike,
    NumericExpressionSpec,
    QuadraticRootsSpec,
    QuadraticVertexSpec,
    SampleStatsSpec,
    _parse_rational,
)

_PNG_HEADER = b"\x89PNG\r\n\x1a\n"
_DEFAULT_DPI = 150
_RC_PARAMS = {
    "font.family": "DejaVu Sans",
    "axes.unicode_minus": False,
}


def _to_rational(value: NumberLike) -> Rational:
    """Convert any validated NumberLike value into an exact SymPy Rational."""
    frac = _parse_rational(value)
    return Rational(frac.numerator, frac.denominator)


def _to_finite_float(value: Any, name: str = "tham số") -> float:
    """Convert a numeric or SymPy value to float and enforce math.isfinite."""
    try:
        result = float(value)
    except (OverflowError, TypeError, ValueError) as exc:
        raise ValueError(
            f"Giá trị {name} không thể chuyển sang số thực hữu hạn: {value!r}."
        ) from exc
    if not math.isfinite(result):
        raise ValueError(f"Giá trị {name} vượt ngưỡng hữu hạn (NaN/Inf): {value!r}.")
    return result


def _ensure_finite_bounds(values: list[float] | tuple[float, ...], context: str) -> None:
    """Ensure every computed plot bound or derived coordinate is finite before rendering."""
    for val in values:
        if not math.isfinite(val):
            raise ValueError(f"Biên vẽ đồ thị ({context}) vượt ngưỡng hữu hạn (NaN/Inf).")


def _format_rational(value: Rational) -> str:
    return str(simplify(value))


def _format_quadratic_poly(a: Rational, b: Rational, c: Rational) -> str:
    """Format a*x^2 + b*x + c cleanly for chart titles."""
    terms: list[str] = []

    def _add_term(coeff: Rational, var_part: str) -> None:
        if coeff == 0:
            return
        sign = "-" if coeff < 0 else "+"
        abs_c = abs(coeff)
        if not var_part:
            body = str(abs_c)
        elif abs_c == 1:
            body = var_part
        elif abs_c.q != 1:
            body = f"({abs_c}){var_part}"
        else:
            body = f"{abs_c}{var_part}"

        if not terms:
            terms.append(f"-{body}" if sign == "-" else body)
        else:
            terms.append(f" {sign} {body}")

    _add_term(a, "x²")
    _add_term(b, "x")
    _add_term(c, "")
    return "".join(terms) if terms else "0"


def _format_linear_2var(a: Rational, b: Rational) -> str:
    """Format a*x + b*y cleanly for chart titles."""
    terms: list[str] = []
    for coeff, var in ((a, "x"), (b, "y")):
        if coeff == 0:
            continue
        sign = "-" if coeff < 0 else "+"
        abs_c = abs(coeff)
        if abs_c == 1:
            body = var
        elif abs_c.q != 1:
            body = f"({abs_c}){var}"
        else:
            body = f"{abs_c}{var}"
        if not terms:
            terms.append(f"-{body}" if sign == "-" else body)
        else:
            terms.append(f" {sign} {body}")
    return "".join(terms) if terms else "0"


def _figure_to_png_bytes(
    fig: Figure,
    *,
    output_path: Path | None = None,
    dpi: int = _DEFAULT_DPI,
) -> bytes:
    """Render an OO Matplotlib Figure into PNG bytes and optionally write it to disk."""
    buf = io.BytesIO()
    try:
        FigureCanvasAgg(fig)
        fig.savefig(buf, format="png", dpi=dpi, bbox_inches="tight", facecolor="white")
    finally:
        fig.clear()

    data = buf.getvalue()
    if not data.startswith(_PNG_HEADER):
        raise RuntimeError("Generated output is not a valid PNG image.")

    if output_path is not None:
        target = Path(output_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)

    return data


def _setup_cartesian_axes(ax: Any, x_min: float, x_max: float, y_min: float, y_max: float) -> None:
    """Style a clean Cartesian plane with Ox, Oy lines and subtle grid."""
    _ensure_finite_bounds((x_min, x_max, y_min, y_max), "hệ trục tọa độ Oxy")
    ax.set_xlim(x_min, x_max)
    ax.set_ylim(y_min, y_max)
    ax.grid(True, linestyle=":", linewidth=0.7, alpha=0.55, color="#94a3b8")
    ax.axhline(0.0, color="#334155", linewidth=1.1, zorder=2)
    ax.axvline(0.0, color="#334155", linewidth=1.1, zorder=2)

    x_span = x_max - x_min
    y_span = y_max - y_min
    if x_min < 0 < x_max:
        ax.text(
            x_max - 0.02 * x_span,
            0.02 * y_span if y_min <= 0 <= y_max else y_min + 0.03 * y_span,
            "x",
            fontsize=10,
            fontweight="bold",
            color="#1e293b",
            ha="right",
            va="bottom",
        )
    if y_min < 0 < y_max:
        ax.text(
            0.02 * x_span if x_min <= 0 <= x_max else x_min + 0.03 * x_span,
            y_max - 0.02 * y_span,
            "y",
            fontsize=10,
            fontweight="bold",
            color="#1e293b",
            ha="left",
            va="top",
        )
    ax.set_xlabel("Trục hoành Ox", fontsize=9.5, color="#334155")
    ax.set_ylabel("Trục tung Oy", fontsize=9.5, color="#334155")


def _plot_quadratic(
    spec: QuadraticVertexSpec | QuadraticRootsSpec,
    *,
    output_path: Path | None = None,
) -> bytes:
    """Plot y = a*x^2 + b*x + c with symmetry axis, vertex, and real roots."""
    a = _to_rational(spec.a)
    b = _to_rational(spec.b)
    c = _to_rational(spec.c)
    if a == 0:
        raise ValueError("Hệ số a phải khác 0 để vẽ đồ thị hàm số bậc hai.")

    x_v = simplify(-b / (2 * a))
    y_v = simplify(a * x_v**2 + b * x_v + c)
    delta = simplify(b**2 - 4 * a * c)

    a_f = _to_finite_float(a, "a")
    b_f = _to_finite_float(b, "b")
    c_f = _to_finite_float(c, "c")
    xv_f = _to_finite_float(x_v, "hoành độ đỉnh")
    yv_f = _to_finite_float(y_v, "tung độ đỉnh")

    real_roots: list[tuple[Any, float]] = []
    if delta == 0:
        real_roots.append((x_v, xv_f))
    elif delta > 0:
        r1 = simplify((-b - sqrt(delta)) / (2 * a))
        r2 = simplify((-b + sqrt(delta)) / (2 * a))
        pair = sorted(
            [(r1, _to_finite_float(r1, "nghiệm x1")), (r2, _to_finite_float(r2, "nghiệm x2"))],
            key=lambda item: item[1],
        )
        real_roots.extend(pair)

    root_dist = max((abs(r_f - xv_f) for _, r_f in real_roots), default=0.0)
    half_span = max(3.0, root_dist * 1.6 + 1.0)
    if abs(xv_f) <= 10.0:
        half_span = max(half_span, abs(xv_f) + 1.0)

    x_min = xv_f - half_span
    x_max = xv_f + half_span
    _ensure_finite_bounds((root_dist, half_span, x_min, x_max), "trục Ox hàm số bậc hai")
    xs = np.linspace(x_min, x_max, 400)
    with np.errstate(over="ignore", invalid="ignore"):
        ys = a_f * xs**2 + b_f * xs + c_f
    if not np.all(np.isfinite(ys)):
        raise ValueError("Giá trị y của đồ thị hàm số bậc hai vượt ngưỡng hữu hạn (overflow/Inf).")

    y_candidates = [float(np.min(ys)), float(np.max(ys)), yv_f, 0.0]
    y_low = min(y_candidates)
    y_high = max(y_candidates)
    y_pad = max(1.0, 0.14 * (y_high - y_low))
    y_min = y_low - y_pad
    y_max = y_high + y_pad
    _ensure_finite_bounds((y_low, y_high, y_pad, y_min, y_max), "trục Oy hàm số bậc hai")

    poly_label = _format_quadratic_poly(a, b, c)

    with matplotlib.rc_context(_RC_PARAMS):
        fig = Figure(figsize=(7.2, 5.2), dpi=_DEFAULT_DPI)
        ax = fig.add_subplot(111)
        _setup_cartesian_axes(ax, x_min, x_max, y_min, y_max)

        ax.plot(
            xs,
            ys,
            color="#1d4ed8",
            linewidth=2.3,
            label=f"y = {poly_label}",
            zorder=3,
        )
        ax.axvline(
            xv_f,
            color="#64748b",
            linestyle="--",
            linewidth=1.3,
            label=f"Trục đối xứng x = {_format_rational(x_v)}",
            zorder=2.5,
        )

        ax.scatter([xv_f], [yv_f], color="#dc2626", s=65, zorder=5, label=f"Đỉnh I({_format_rational(x_v)}; {_format_rational(y_v)})")
        vertex_offset = (10, -16) if a_f > 0 else (10, 12)
        ax.annotate(
            f"I({_format_rational(x_v)}; {_format_rational(y_v)})",
            xy=(xv_f, yv_f),
            xytext=vertex_offset,
            textcoords="offset points",
            fontsize=9.5,
            fontweight="bold",
            color="#b91c1c",
            bbox={"boxstyle": "round,pad=0.2", "facecolor": "white", "edgecolor": "#fecaca", "alpha": 0.9},
            zorder=6,
        )

        if isinstance(spec, QuadraticRootsSpec):
            if real_roots:
                root_xs = [r_f for _, r_f in real_roots]
                ax.scatter(
                    root_xs,
                    [0.0] * len(root_xs),
                    color="#059669",
                    s=60,
                    marker="o",
                    zorder=5,
                    label="Giao điểm với Ox",
                )
                for idx, (r_sym, r_f) in enumerate(real_roots):
                    name = "x₀" if len(real_roots) == 1 else f"x{idx + 1}"
                    y_off = 12 if (abs(r_f - xv_f) > 0.2 or abs(yv_f) > 0.4) else 18
                    x_off = -24 if (len(real_roots) == 2 and idx == 0) else 8
                    ax.annotate(
                        f"{name} = {simplify(r_sym)}",
                        xy=(r_f, 0.0),
                        xytext=(x_off, y_off),
                        textcoords="offset points",
                        fontsize=9,
                        fontweight="bold",
                        color="#047857",
                        bbox={"boxstyle": "round,pad=0.18", "facecolor": "white", "edgecolor": "#a7f3d0", "alpha": 0.9},
                        zorder=6,
                    )
            else:
                ax.text(
                    0.03,
                    0.05,
                    f"Δ = {_format_rational(delta)} < 0: Phương trình vô nghiệm thực (không cắt Ox)",
                    transform=ax.transAxes,
                    fontsize=9,
                    color="#b45309",
                    bbox={"boxstyle": "round,pad=0.3", "facecolor": "#fffbeb", "edgecolor": "#fcd34d"},
                    zorder=6,
                )

        direction_note = "bề lõm quay lên (a > 0)" if a_f > 0 else "bề lõm quay xuống (a < 0)"
        ax.set_title(
            f"Đồ thị hàm số bậc hai: y = {poly_label}\n({direction_note})",
            fontsize=11.5,
            fontweight="bold",
            color="#0f172a",
            pad=10,
        )
        ax.legend(loc="upper right", fontsize=8.5, framealpha=0.92)
        fig.tight_layout()
        return _figure_to_png_bytes(fig, output_path=output_path)


def _parse_numeric_set_elements(items: list[int | str], set_name: str) -> list[Rational]:
    """Validate and convert FiniteSetSpec elements to exact Rationals for number-line plotting."""
    parsed: list[Rational] = []
    seen: set[Rational] = set()
    for item in items:
        if isinstance(item, bool):
            raise ValueError(
                f"Tập {set_name} chứa giá trị boolean {item!r}, không thể biểu diễn trên trục số thực."
            )
        if not isinstance(item, (int, str)):
            raise ValueError(
                f"Tập {set_name} chứa phần tử không hợp lệ {item!r} để biểu diễn trên trục số thực."
            )
        try:
            val = _to_rational(item)
        except ValueError as exc:
            raise ValueError(
                f"Tập {set_name} chứa phần tử phi số {item!r}; trục số thực chỉ hỗ trợ phần tử số."
            ) from exc
        if val not in seen:
            seen.add(val)
            parsed.append(val)
    return sorted(parsed)


def _plot_finite_set(spec: FiniteSetSpec, *, output_path: Path | None = None) -> bytes:
    """Plot 3 aligned number-line rows for A, B, and A <op> B."""
    set_a = _parse_numeric_set_elements(spec.set_a, "A")
    set_b = _parse_numeric_set_elements(spec.set_b, "B")
    _parse_numeric_set_elements(spec.expected_set, "expected_set")

    set_a_s = set(set_a)
    set_b_s = set(set_b)
    if spec.operation == "union":
        result_vals = sorted(set_a_s | set_b_s)
        op_label = "A ∪ B"
    elif spec.operation == "intersection":
        result_vals = sorted(set_a_s & set_b_s)
        op_label = "A ∩ B"
    elif spec.operation == "difference":
        result_vals = sorted(set_a_s - set_b_s)
        op_label = "A \\ B"
    else:
        raise ValueError(f"Phép toán tập hợp không được hỗ trợ: {spec.operation!r}.")

    all_vals = sorted(set_a_s | set_b_s | set(result_vals))
    all_vals_f = [_to_finite_float(v, "phần tử tập hợp") for v in all_vals]
    if all_vals_f:
        min_x = all_vals_f[0]
        max_x = all_vals_f[-1]
        span = max(2.0, max_x - min_x)
        pad = max(1.0, 0.2 * span)
        x_min = min_x - pad
        x_max = max_x + pad
        _ensure_finite_bounds((min_x, max_x, span, pad, x_min, x_max), "trục số tập hợp")
    else:
        x_min, x_max = -2.0, 2.0

    rows: list[tuple[str, list[Rational], str, float]] = [
        ("Tập A", set_a, "#2563eb", 2.0),
        ("Tập B", set_b, "#0d9488", 1.0),
        (f"Kết quả {op_label}", result_vals, "#dc2626", 0.0),
    ]

    with matplotlib.rc_context(_RC_PARAMS):
        fig = Figure(figsize=(8.0, 4.2), dpi=_DEFAULT_DPI)
        ax = fig.add_subplot(111)
        ax.set_xlim(x_min, x_max)
        ax.set_ylim(-0.7, 2.75)

        for val in all_vals:
            ax.axvline(float(val), color="#cbd5e1", linestyle=":", linewidth=0.9, zorder=1)

        for row_label, vals, color, y_pos in rows:
            ax.annotate(
                "",
                xy=(x_max - 0.02 * (x_max - x_min), y_pos),
                xytext=(x_min + 0.02 * (x_max - x_min), y_pos),
                arrowprops={"arrowstyle": "->", "color": "#475569", "lw": 1.3},
                zorder=2,
            )
            ax.text(
                x_min - 0.03 * (x_max - x_min),
                y_pos,
                row_label,
                ha="right",
                va="center",
                fontsize=10,
                fontweight="bold",
                color=color,
            )
            if vals:
                xs_row = [float(v) for v in vals]
                ax.scatter(xs_row, [y_pos] * len(xs_row), color=color, s=70, zorder=4)
                for v, x_f in zip(vals, xs_row):
                    ax.text(
                        x_f,
                        y_pos + 0.16,
                        _format_rational(v),
                        ha="center",
                        va="bottom",
                        fontsize=9.5,
                        fontweight="bold",
                        color=color,
                    )
            else:
                ax.text(
                    0.5 * (x_min + x_max),
                    y_pos + 0.14,
                    "∅ (Tập rỗng)",
                    ha="center",
                    va="bottom",
                    fontsize=9.5,
                    style="italic",
                    color=color,
                )

        ax.set_yticks([])
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)
        ax.spines["left"].set_visible(False)
        ax.set_xlabel("Trục số thực ℝ", fontsize=9.5, color="#334155")
        ax.set_title(
            f"Biểu diễn phép toán tập hợp trên trục số: {op_label}",
            fontsize=11.5,
            fontweight="bold",
            color="#0f172a",
            pad=12,
        )
        fig.tight_layout()
        return _figure_to_png_bytes(fig, output_path=output_path)


def _parse_interval_bound(value: Any, *, is_start: bool) -> Rational | None:
    """Parse an interval endpoint; return None for -inf (start) or +inf (end)."""
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError("Mút khoảng không thể là giá trị boolean.")
    if isinstance(value, float):
        if math.isnan(value):
            raise ValueError("Mút khoảng không thể là NaN.")
        if math.isinf(value):
            if is_start and value < 0:
                return None
            if not is_start and value > 0:
                return None
            raise ValueError("Dấu vô cực không hợp lệ ở đầu khoảng.")
    if isinstance(value, str):
        cleaned = value.strip().lower()
        if cleaned in ("-inf", "-infinity", "-oo", "-∞"):
            if is_start:
                return None
            raise ValueError("Đầu phải của khoảng không thể là -∞.")
        if cleaned in ("inf", "+inf", "infinity", "+infinity", "oo", "+oo", "∞", "+∞"):
            if not is_start:
                return None
            raise ValueError("Đầu trái của khoảng không thể là +∞.")
    return _to_rational(value)


def _format_interval_label(
    start: Rational | None,
    end: Rational | None,
    left_closed: bool,
    right_closed: bool,
) -> str:
    left_bracket = "[" if (start is not None and left_closed) else "("
    right_bracket = "]" if (end is not None and right_closed) else ")"
    left_str = "-∞" if start is None else _format_rational(start)
    right_str = "+∞" if end is None else _format_rational(end)
    return f"{left_bracket}{left_str}; {right_str}{right_bracket}"


def render_number_line_interval(
    intervals: list[dict[str, Any]],
    *,
    title: str = "Biểu diễn khoảng, đoạn trên trục số",
    output_path: Path | None = None,
) -> bytes:
    """Render one or more real intervals (open, closed, half-open, infinite) on aligned number lines."""
    if not isinstance(intervals, list) or not intervals:
        raise ValueError("Tham số 'intervals' phải là danh sách khác rỗng các khoảng/đoạn.")

    parsed_items: list[dict[str, Any]] = []
    finite_bounds: list[Rational] = []
    palette = ["#2563eb", "#0d9488", "#dc2626", "#7c3aed", "#d97706"]

    for idx, entry in enumerate(intervals):
        if not isinstance(entry, dict):
            raise ValueError(f"Phần tử intervals[{idx}] phải là dict.")
        start = _parse_interval_bound(entry.get("start"), is_start=True)
        end = _parse_interval_bound(entry.get("end"), is_start=False)
        left_closed = bool(entry.get("left_closed", False)) if start is not None else False
        right_closed = bool(entry.get("right_closed", False)) if end is not None else False

        if start is not None and end is not None:
            if start > end:
                raise ValueError(f"Khoảng không hợp lệ tại vị trí {idx}: start ({start}) > end ({end}).")
            if start == end and not (left_closed and right_closed):
                raise ValueError(
                    f"Khoảng rỗng tại vị trí {idx}: [{start}; {end}] cần cả hai mút đóng khi start == end."
                )

        if start is not None:
            finite_bounds.append(start)
        if end is not None:
            finite_bounds.append(end)

        label = entry.get("label")
        if not isinstance(label, str) or not label.strip():
            label = _format_interval_label(start, end, left_closed, right_closed)
        color = entry.get("color")
        if not isinstance(color, str) or not color.strip():
            color = palette[idx % len(palette)]

        parsed_items.append(
            {
                "start": start,
                "end": end,
                "left_closed": left_closed,
                "right_closed": right_closed,
                "label": label.strip(),
                "color": color.strip(),
            }
        )

    finite_bounds_f = [_to_finite_float(bound, "mút khoảng") for bound in finite_bounds]
    if finite_bounds_f:
        min_b = min(finite_bounds_f)
        max_b = max(finite_bounds_f)
        span = max(2.0, max_b - min_b)
        pad = max(1.5, 0.35 * span)
        x_min = min_b - pad
        x_max = max_b + pad
        _ensure_finite_bounds((min_b, max_b, span, pad, x_min, x_max), "trục số khoảng/đoạn")
    else:
        x_min, x_max = -4.0, 4.0

    n_rows = len(parsed_items)
    row_height = max(2.8, 1.35 * n_rows + 1.2)

    with matplotlib.rc_context(_RC_PARAMS):
        fig = Figure(figsize=(8.2, row_height), dpi=_DEFAULT_DPI)
        ax = fig.add_subplot(111)
        ax.set_xlim(x_min, x_max)
        ax.set_ylim(-0.65, n_rows - 0.25)

        for bound in sorted(set(finite_bounds)):
            ax.axvline(float(bound), color="#cbd5e1", linestyle=":", linewidth=0.9, zorder=1)

        left_ray_end = x_min + 0.05 * (x_max - x_min)
        right_ray_end = x_max - 0.05 * (x_max - x_min)

        for idx, item in enumerate(parsed_items):
            y_pos = float(n_rows - 1 - idx)
            color = item["color"]
            start = item["start"]
            end = item["end"]

            ax.plot(
                [x_min + 0.01 * (x_max - x_min), x_max - 0.01 * (x_max - x_min)],
                [y_pos, y_pos],
                color="#94a3b8",
                linewidth=1.1,
                zorder=1.5,
            )

            seg_x0 = float(start) if start is not None else left_ray_end
            seg_x1 = float(end) if end is not None else right_ray_end
            ax.plot([seg_x0, seg_x1], [y_pos, y_pos], color=color, linewidth=4.2, solid_capstyle="butt", zorder=3)

            if start is None:
                ax.annotate(
                    "",
                    xy=(x_min + 0.01 * (x_max - x_min), y_pos),
                    xytext=(left_ray_end, y_pos),
                    arrowprops={"arrowstyle": "->", "color": color, "lw": 2.4},
                    zorder=4,
                )
                ax.text(
                    x_min + 0.02 * (x_max - x_min),
                    y_pos + 0.18,
                    "-∞",
                    ha="left",
                    va="bottom",
                    fontsize=9.5,
                    fontweight="bold",
                    color=color,
                )
            else:
                sx = float(start)
                ax.scatter(
                    [sx],
                    [y_pos],
                    s=75,
                    facecolor=color if item["left_closed"] else "white",
                    edgecolor=color,
                    linewidth=2.0,
                    zorder=5,
                )
                ax.text(
                    sx,
                    y_pos - 0.2,
                    _format_rational(start),
                    ha="center",
                    va="top",
                    fontsize=9.5,
                    fontweight="bold",
                    color="#1e293b",
                )

            if end is None:
                ax.annotate(
                    "",
                    xy=(x_max - 0.01 * (x_max - x_min), y_pos),
                    xytext=(right_ray_end, y_pos),
                    arrowprops={"arrowstyle": "->", "color": color, "lw": 2.4},
                    zorder=4,
                )
                ax.text(
                    x_max - 0.02 * (x_max - x_min),
                    y_pos + 0.18,
                    "+∞",
                    ha="right",
                    va="bottom",
                    fontsize=9.5,
                    fontweight="bold",
                    color=color,
                )
            else:
                ex = float(end)
                ax.scatter(
                    [ex],
                    [y_pos],
                    s=75,
                    facecolor=color if item["right_closed"] else "white",
                    edgecolor=color,
                    linewidth=2.0,
                    zorder=5,
                )
                if start is None or ex != float(start):
                    ax.text(
                        ex,
                        y_pos - 0.2,
                        _format_rational(end),
                        ha="center",
                        va="top",
                        fontsize=9.5,
                        fontweight="bold",
                        color="#1e293b",
                    )

            ax.text(
                x_min - 0.02 * (x_max - x_min),
                y_pos,
                item["label"],
                ha="right",
                va="center",
                fontsize=10,
                fontweight="bold",
                color=color,
            )

        ax.set_yticks([])
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)
        ax.spines["left"].set_visible(False)
        ax.set_xlabel("Trục số thực ℝ", fontsize=9.5, color="#334155")
        ax.set_title(title, fontsize=11.5, fontweight="bold", color="#0f172a", pad=12)
        fig.tight_layout()
        return _figure_to_png_bytes(fig, output_path=output_path)


def _plot_sample_stats(spec: SampleStatsSpec, *, output_path: Path | None = None) -> bytes:
    """Plot a 2-panel statistical chart: frequency bar/histogram + horizontal boxplot + mean/median marker."""
    if not spec.values:
        raise ValueError("SampleStatsSpec phải có ít nhất một giá trị dữ liệu.")

    vals_r = [_to_rational(v) for v in spec.values]
    vals_f = [_to_finite_float(v, "giá trị mẫu số liệu") for v in vals_r]

    if spec.metric == "mean":
        stat_r = simplify(sum(vals_r, Rational(0)) / Rational(len(vals_r)))
        metric_name = "Trung bình cộng"
    elif spec.metric == "median":
        ordered = sorted(vals_r)
        m = len(ordered)
        mid = m // 2
        if m % 2 == 1:
            stat_r = ordered[mid]
        else:
            stat_r = simplify((ordered[mid - 1] + ordered[mid]) / Rational(2))
        metric_name = "Trung vị"
    else:
        raise ValueError(f"Chỉ số thống kê không được hỗ trợ: {spec.metric!r}.")

    stat_f = _to_finite_float(stat_r, metric_name)
    _ensure_finite_bounds(
        (min(vals_f), max(vals_f), max(vals_f) - min(vals_f), stat_f),
        "biểu đồ thống kê",
    )
    stat_str = _format_rational(stat_r)
    distinct_vals = sorted(set(vals_r))

    with matplotlib.rc_context(_RC_PARAMS):
        fig = Figure(figsize=(7.6, 5.4), dpi=_DEFAULT_DPI)
        gs = GridSpec(2, 1, figure=fig, height_ratios=[3.1, 1.3], hspace=0.28)
        ax_top = fig.add_subplot(gs[0])
        ax_bot = fig.add_subplot(gs[1], sharex=ax_top)

        if len(distinct_vals) <= 15:
            counts = Counter(vals_r)
            xs_bar = [float(v) for v in distinct_vals]
            ys_bar = [counts[v] for v in distinct_vals]
            if len(xs_bar) > 1:
                min_gap = min(xs_bar[i + 1] - xs_bar[i] for i in range(len(xs_bar) - 1))
                bar_width = min(0.75, 0.72 * min_gap)
            else:
                bar_width = 0.6

            bars = ax_top.bar(
                xs_bar,
                ys_bar,
                width=bar_width,
                color="#3b82f6",
                edgecolor="#1d4ed8",
                alpha=0.85,
                zorder=3,
                label="Tần số",
            )
            for rect, count in zip(bars, ys_bar):
                ax_top.text(
                    rect.get_x() + rect.get_width() / 2.0,
                    rect.get_height() + 0.08,
                    str(count),
                    ha="center",
                    va="bottom",
                    fontsize=9,
                    fontweight="bold",
                    color="#1e3a8a",
                )
            ax_top.set_ylim(0, max(ys_bar) * 1.22 + 0.3)
        else:
            ax_top.hist(
                vals_f,
                bins="auto",
                color="#3b82f6",
                edgecolor="#1d4ed8",
                alpha=0.85,
                zorder=3,
                label="Tần số",
            )

        ax_top.yaxis.set_major_locator(MaxNLocator(integer=True))
        ax_top.grid(True, axis="y", linestyle=":", linewidth=0.7, alpha=0.6)
        ax_top.set_ylabel("Tần số", fontsize=9.5, color="#334155")

        ax_bot.boxplot(
            vals_f,
            orientation="horizontal",
            widths=0.52,
            patch_artist=True,
            boxprops={"facecolor": "#bfdbfe", "edgecolor": "#1d4ed8", "linewidth": 1.4},
            medianprops={"color": "#0f766e", "linewidth": 2.0},
            whiskerprops={"color": "#1d4ed8", "linewidth": 1.3},
            capprops={"color": "#1d4ed8", "linewidth": 1.3},
            flierprops={"marker": "o", "markerfacecolor": "#f59e0b", "markersize": 5},
        )
        ax_bot.set_yticks([1])
        ax_bot.set_yticklabels(["Phân bố"], fontsize=9.5, color="#334155")
        ax_bot.set_xlabel("Giá trị mẫu số liệu", fontsize=9.5, color="#334155")
        ax_bot.grid(True, axis="x", linestyle=":", linewidth=0.7, alpha=0.6)

        for axis in (ax_top, ax_bot):
            axis.axvline(
                stat_f,
                color="#dc2626",
                linestyle="--",
                linewidth=1.9,
                zorder=5,
                label=f"{metric_name} = {stat_str}",
            )

        x_lo, x_hi = ax_top.get_xlim()
        if x_hi - x_lo < 1.0:
            center = 0.5 * (x_lo + x_hi)
            ax_top.set_xlim(center - 1.0, center + 1.0)

        ax_top.legend(loc="upper right", fontsize=9, framealpha=0.92)
        ax_top.set_title(
            f"Biểu đồ tần số và hộp (Boxplot) — {metric_name} = {stat_str}",
            fontsize=11.5,
            fontweight="bold",
            color="#0f172a",
            pad=10,
        )
        fig.subplots_adjust(left=0.12, right=0.96, top=0.90, bottom=0.12)
        return _figure_to_png_bytes(fig, output_path=output_path)


def _plot_linear_inequality(
    spec: LinearInequalityPointSpec,
    *,
    output_path: Path | None = None,
) -> bytes:
    """Plot half-plane solution region of a*x + b*y <rel> c and test point M(x0; y0)."""
    a = _to_rational(spec.a)
    b = _to_rational(spec.b)
    c = _to_rational(spec.c)
    px = _to_rational(spec.x)
    py = _to_rational(spec.y)

    if a == 0 and b == 0:
        raise ValueError("Hệ số a và b không được đồng thời bằng 0 khi vẽ miền nghiệm bất phương trình.")
    if spec.relation not in ("<", "<=", ">", ">="):
        raise ValueError(f"Dấu bất phương trình không hợp lệ: {spec.relation!r}.")

    lhs = simplify(a * px + b * py)
    if spec.relation == "<":
        in_region = bool(lhs < c)
    elif spec.relation == "<=":
        in_region = bool(lhs <= c)
    elif spec.relation == ">":
        in_region = bool(lhs > c)
    else:
        in_region = bool(lhs >= c)

    a_f = _to_finite_float(a, "a")
    b_f = _to_finite_float(b, "b")
    c_f = _to_finite_float(c, "c")
    px_f = _to_finite_float(px, "x")
    py_f = _to_finite_float(py, "y")

    try:
        denom = a_f * a_f + b_f * b_f
    except OverflowError as exc:
        raise ValueError("Tham số a, b vượt ngưỡng tính toán hữu hạn cho đường bờ bất phương trình.") from exc
    if not math.isfinite(denom) or denom <= 0.0:
        raise ValueError("Tham số a, b vượt ngưỡng tính toán hữu hạn cho đường bờ bất phương trình.")
    shift = (a_f * px_f + b_f * py_f - c_f) / denom
    proj_x = px_f - a_f * shift
    proj_y = py_f - b_f * shift
    _ensure_finite_bounds((shift, proj_x, proj_y), "hình chiếu miền nghiệm bất phương trình")

    anchor_xs = [px_f, proj_x, 0.0]
    anchor_ys = [py_f, proj_y, 0.0]
    base_scale = max(abs(px_f - proj_x), abs(py_f - proj_y), abs(px_f), abs(py_f), 3.0)
    _ensure_finite_bounds((base_scale,), "tỉ lệ trục miền nghiệm")

    if a_f != 0:
        x_int = c_f / a_f
        if math.isfinite(x_int) and abs(x_int - px_f) <= max(20.0, 4.0 * base_scale):
            anchor_xs.append(x_int)
            anchor_ys.append(0.0)
    if b_f != 0:
        y_int = c_f / b_f
        if math.isfinite(y_int) and abs(y_int - py_f) <= max(20.0, 4.0 * base_scale):
            anchor_xs.append(0.0)
            anchor_ys.append(y_int)

    span_x = max(anchor_xs) - min(anchor_xs)
    span_y = max(anchor_ys) - min(anchor_ys)
    pad_x = max(1.5, 0.25 * max(span_x, 4.0))
    pad_y = max(1.5, 0.25 * max(span_y, 4.0))
    x_min = min(anchor_xs) - pad_x
    x_max = max(anchor_xs) + pad_x
    y_min = min(anchor_ys) - pad_y
    y_max = max(anchor_ys) + pad_y
    _ensure_finite_bounds(
        (span_x, span_y, pad_x, pad_y, x_min, x_max, y_min, y_max),
        "miền nghiệm bất phương trình",
    )

    grid_x = np.linspace(x_min, x_max, 240)
    grid_y = np.linspace(y_min, y_max, 240)
    gx, gy = np.meshgrid(grid_x, grid_y)
    with np.errstate(over="ignore", invalid="ignore"):
        g_val = a_f * gx + b_f * gy - c_f
    if not np.all(np.isfinite(g_val)):
        raise ValueError("Lưới tính miền nghiệm bất phương trình vượt ngưỡng hữu hạn (overflow/Inf).")

    if spec.relation in ("<", "<="):
        mask = (g_val <= 0.0).astype(float)
    else:
        mask = (g_val >= 0.0).astype(float)

    is_inclusive = spec.relation in ("<=", ">=")
    line_style = "-" if is_inclusive else "--"
    boundary_desc = "nét liền (bao gồm đường bờ)" if is_inclusive else "nét đứt (không gồm đường bờ)"
    ineq_str = f"{_format_linear_2var(a, b)} {spec.relation} {_format_rational(c)}"
    line_str = f"{_format_linear_2var(a, b)} = {_format_rational(c)}"

    with matplotlib.rc_context(_RC_PARAMS):
        fig = Figure(figsize=(7.2, 5.4), dpi=_DEFAULT_DPI)
        ax = fig.add_subplot(111)
        _setup_cartesian_axes(ax, x_min, x_max, y_min, y_max)

        ax.contourf(
            gx,
            gy,
            mask,
            levels=[0.5, 1.5],
            colors=["#bfdbfe"],
            alpha=0.55,
            zorder=1.5,
        )

        if b_f == 0:
            x_line = c_f / a_f
            _ensure_finite_bounds((x_line,), "đường bờ đứng bất phương trình")
            ax.axvline(x_line, color="#1d4ed8", linestyle=line_style, linewidth=2.2, zorder=3.5)
        elif a_f == 0:
            y_line = c_f / b_f
            _ensure_finite_bounds((y_line,), "đường bờ ngang bất phương trình")
            ax.axhline(y_line, color="#1d4ed8", linestyle=line_style, linewidth=2.2, zorder=3.5)
        else:
            xs_line = np.array([x_min, x_max])
            with np.errstate(over="ignore", invalid="ignore"):
                ys_line = (c_f - a_f * xs_line) / b_f
            if not np.all(np.isfinite(ys_line)):
                raise ValueError("Đường bờ bất phương trình vượt ngưỡng hữu hạn (overflow/Inf).")
            ax.plot(xs_line, ys_line, color="#1d4ed8", linestyle=line_style, linewidth=2.2, zorder=3.5)

        point_color = "#059669" if in_region else "#dc2626"
        point_marker = "o" if in_region else "X"
        point_status = "thuộc miền nghiệm" if in_region else "không thuộc miền nghiệm"
        point_label = f"M({_format_rational(px)}; {_format_rational(py)}) ({point_status})"

        ax.scatter(
            [px_f],
            [py_f],
            color=point_color,
            marker=point_marker,
            s=85,
            zorder=5,
        )
        ax.annotate(
            f"M({_format_rational(px)}; {_format_rational(py)})",
            xy=(px_f, py_f),
            xytext=(10, 10),
            textcoords="offset points",
            fontsize=9.5,
            fontweight="bold",
            color=point_color,
            bbox={"boxstyle": "round,pad=0.2", "facecolor": "white", "edgecolor": point_color, "alpha": 0.9},
            zorder=6,
        )

        handles = [
            Patch(facecolor="#bfdbfe", edgecolor="#93c5fd", alpha=0.7, label=f"Miền nghiệm: {ineq_str}"),
            Line2D([0], [0], color="#1d4ed8", linestyle=line_style, lw=2.2, label=f"Đường bờ {line_str} ({boundary_desc})"),
            Line2D([0], [0], color="w", marker=point_marker, markerfacecolor=point_color, markersize=9, label=point_label),
        ]
        ax.legend(handles=handles, loc="upper right", fontsize=8.5, framealpha=0.92)
        ax.set_title(
            f"Miền nghiệm bất phương trình: {ineq_str}",
            fontsize=11.5,
            fontweight="bold",
            color="#0f172a",
            pad=10,
        )
        fig.tight_layout()
        return _figure_to_png_bytes(fig, output_path=output_path)


def render_plot(
    spec: MathVerificationSpec,
    *,
    output_path: Path | None = None,
) -> bytes:
    """Render a PNG figure from validated mathematical parameters (never arbitrary LLM code)."""
    if isinstance(spec, (QuadraticVertexSpec, QuadraticRootsSpec)):
        return _plot_quadratic(spec, output_path=output_path)
    if isinstance(spec, FiniteSetSpec):
        return _plot_finite_set(spec, output_path=output_path)
    if isinstance(spec, SampleStatsSpec):
        return _plot_sample_stats(spec, output_path=output_path)
    if isinstance(spec, LinearInequalityPointSpec):
        return _plot_linear_inequality(spec, output_path=output_path)

    if isinstance(
        spec,
        (
            CombinatoricsSpec,
            NumericExpressionSpec,
            BinomialTermSpec,
            ClassicalProbabilitySpec,
        ),
    ):
        raise ValueError(
            f"Không hỗ trợ vẽ đồ thị cho dạng toán '{spec.problem_type}' (ngoài 4 nhóm biểu đồ Toán 10 V4.0)."
        )

    raise ValueError(
        f"Đối tượng '{type(spec).__name__}' không nằm trong danh sách MathVerificationSpec hỗ trợ vẽ đồ thị."
    )
