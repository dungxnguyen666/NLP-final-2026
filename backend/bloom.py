"""Revised Bloom's Taxonomy (2001) <-> MOET 4-level helpers (deterministic, zero LLM)."""

from __future__ import annotations

from typing import Any

BLOOM_LEVEL_ORDER: tuple[str, ...] = (
    "remember",
    "understand",
    "apply",
    "analyze",
    "evaluate",
    "create",
)

BLOOM_METADATA: dict[str, dict[str, str]] = {
    "remember": {
        "vi": "Nhớ",
        "en": "Remember",
        "moet": "Nhận biết",
        "short_badge": "Nhận biết (Bloom 1 · Nhớ)",
        "tier_hint": "Nhận diện khái niệm, công thức, hệ số hoặc đọc trực tiếp dữ kiện.",
    },
    "understand": {
        "vi": "Hiểu",
        "en": "Understand",
        "moet": "Thông hiểu",
        "short_badge": "Thông hiểu (Bloom 2 · Hiểu)",
        "tier_hint": "Giải thích ý nghĩa và áp dụng trực tiếp công thức trong trường hợp quen thuộc.",
    },
    "apply": {
        "vi": "Vận dụng",
        "en": "Apply",
        "moet": "Vận dụng",
        "short_badge": "Vận dụng (Bloom 3 · Vận dụng)",
        "tier_hint": "Thực hiện bài toán nhiều bước hoặc mô hình hóa tình huống thực tiễn chuẩn SGK.",
    },
    "analyze": {
        "vi": "Phân tích",
        "en": "Analyze",
        "moet": "Vận dụng cao",
        "short_badge": "Vận dụng cao (Bloom 4 · Phân tích)",
        "tier_hint": "Phân tích điều kiện, so sánh cách giải hoặc liên kết nhiều tính chất trong bài.",
    },
    "evaluate": {
        "vi": "Đánh giá",
        "en": "Evaluate",
        "moet": "Vận dụng cao",
        "short_badge": "Vận dụng cao (Bloom 5 · Đánh giá)",
        "tier_hint": "Kiểm chứng tính hợp lý của kết quả, phát hiện lỗi sai và biện luận miền thực tế.",
    },
    "create": {
        "vi": "Sáng tạo",
        "en": "Create",
        "moet": "Vận dụng cao",
        "short_badge": "Vận dụng cao (Bloom 6 · Sáng tạo)",
        "tier_hint": "Đề xuất bài toán mới hoặc mở rộng mô hình toán học trong đúng phạm vi bài học.",
    },
}

DEFAULT_TIER_BLOOM: dict[str, str] = {
    "support": "understand",
    "standard": "apply",
    "extension": "analyze",
}

_TIER_DISPLAY_NAMES: dict[str, str] = {
    "support": "Mức A — Hỗ trợ",
    "standard": "Mức B — Tiêu chuẩn",
    "extension": "Mức C — Mở rộng",
}

_BLOOM_ALIASES: dict[str, str] = {
    "remember": "remember",
    "nho": "remember",
    "nhớ": "remember",
    "nhan biet": "remember",
    "nhận biết": "remember",
    "bloom 1": "remember",
    "b1": "remember",
    "1": "remember",
    "understand": "understand",
    "hieu": "understand",
    "hiểu": "understand",
    "thong hieu": "understand",
    "thông hiểu": "understand",
    "bloom 2": "understand",
    "b2": "understand",
    "2": "understand",
    "apply": "apply",
    "van dung": "apply",
    "vận dụng": "apply",
    "ap dung": "apply",
    "áp dụng": "apply",
    "bloom 3": "apply",
    "b3": "apply",
    "3": "apply",
    "analyze": "analyze",
    "analyse": "analyze",
    "phan tich": "analyze",
    "phân tích": "analyze",
    "van dung cao": "analyze",
    "vận dụng cao": "analyze",
    "bloom 4": "analyze",
    "b4": "analyze",
    "4": "analyze",
    "evaluate": "evaluate",
    "danh gia": "evaluate",
    "đánh giá": "evaluate",
    "bloom 5": "evaluate",
    "b5": "evaluate",
    "5": "evaluate",
    "create": "create",
    "sang tao": "create",
    "sáng tạo": "create",
    "bloom 6": "create",
    "b6": "create",
    "6": "create",
}


def normalize_bloom_level(value: Any) -> str | None:
    """Normalize English, uppercase, numeric, or Vietnamese/MOET Bloom labels to canonical key."""
    if value is None:
        return None
    if not isinstance(value, str):
        value = str(value)
    cleaned = " ".join(value.strip().casefold().split())
    if not cleaned:
        return None
    if cleaned in _BLOOM_ALIASES:
        return _BLOOM_ALIASES[cleaned]
    for prefix, canonical in _BLOOM_ALIASES.items():
        if len(prefix) > 2 and cleaned.startswith(prefix):
            return canonical
    # Return raw cleaned string so Pydantic validation reports an explicit invalid value
    return cleaned


def resolve_tier_bloom(task: Any) -> str:
    """Resolve the canonical Bloom level for a TierTask, defaulting by tier if unset."""
    raw = getattr(task, "bloom_level", None)
    if isinstance(raw, str) and raw in BLOOM_METADATA:
        return raw
    tier_name = getattr(task, "tier", "")
    return DEFAULT_TIER_BLOOM.get(tier_name, "understand")


def format_bloom_badge(level: str | None) -> str:
    """Return full MOET + Bloom badge, e.g. 'Thông hiểu (Bloom 2 · Hiểu)'."""
    canonical = level if (isinstance(level, str) and level in BLOOM_METADATA) else "understand"
    return BLOOM_METADATA[canonical]["short_badge"]


def format_moet_level(level: str | None) -> str:
    """Return the official 4-level MOET label ('Nhận biết' / 'Thông hiểu' / 'Vận dụng' / 'Vận dụng cao')."""
    canonical = level if (isinstance(level, str) and level in BLOOM_METADATA) else "understand"
    return BLOOM_METADATA[canonical]["moet"]


def _infer_objective_bloom(objective_text: str) -> str:
    text = objective_text.casefold()
    if any(kw in text for kw in ("sáng tạo", "thiết kế", "đề xuất bài toán", "mô hình mới")):
        return "create"
    if any(kw in text for kw in ("đánh giá", "biện luận", "phản biện", "kiểm chứng")):
        return "evaluate"
    if any(kw in text for kw in ("phân tích", "so sánh", "tổng hợp", "tối ưu", "mở rộng")):
        return "analyze"
    if any(kw in text for kw in ("vận dụng", "giải quyết", "mô hình hóa", "thực tiễn", "thực tế")):
        return "apply"
    if any(kw in text for kw in ("nhận biết", "nêu", "phát biểu", "kể tên")):
        return "remember"
    return "understand"


def build_bloom_matrix(plan: Any) -> list[dict[str, str]]:
    """Build deterministic 'Mục tiêu x Thang đo Bloom' matrix rows for Teacher editions."""
    rows: list[dict[str, str]] = []
    objectives = list(getattr(plan, "objectives", []) or [])
    activities = list(getattr(plan, "activities", []) or [])
    exit_ticket = list(getattr(plan, "exit_ticket", []) or [])

    tier_entries: list[tuple[str, str]] = []
    for act in activities:
        for task in getattr(act, "tiers", []) or []:
            tier_name = getattr(task, "tier", "")
            level = resolve_tier_bloom(task)
            label = f"{_TIER_DISPLAY_NAMES.get(tier_name, tier_name)} ({act.phase})"
            tier_entries.append((level, label))

    tier_by_moet: dict[str, list[str]] = {}
    for level, label in tier_entries:
        moet = format_moet_level(level)
        tier_by_moet.setdefault(moet, []).append(label)

    exit_by_moet: dict[str, list[str]] = {}
    for item in exit_ticket:
        level = getattr(item, "bloom_level", "understand")
        moet = format_moet_level(level)
        exit_by_moet.setdefault(moet, []).append(f"Exit Ticket {getattr(item, 'id', '')}".strip())

    for idx, obj in enumerate(objectives, start=1):
        inferred_level = _infer_objective_bloom(obj)
        moet = format_moet_level(inferred_level)
        linked_parts = [
            *tier_by_moet.get(moet, []),
            *exit_by_moet.get(moet, []),
        ]
        if not linked_parts:
            matched_acts = [
                f"HĐ {a_idx}: {act.phase}"
                for a_idx, act in enumerate(activities, start=1)
                if getattr(act, "objective_ids", None)
                and any(oid.endswith(f"O{idx}") or oid.endswith(f"OBJ_{idx}") for oid in act.objective_ids)
            ]
            linked_parts = matched_acts or [f"HĐ toàn tiết ({len(activities)} hoạt động)"]

        rows.append(
            {
                "objective": f"MT{idx}: {obj}",
                "moet_level": moet,
                "bloom_label": format_bloom_badge(inferred_level),
                "activities_or_tiers": "; ".join(dict.fromkeys(linked_parts)),
                "assessment_criteria": BLOOM_METADATA[inferred_level]["tier_hint"],
            }
        )

    if exit_ticket:
        et_levels = [format_bloom_badge(getattr(it, "bloom_level", "understand")) for it in exit_ticket]
        et_ids = ", ".join(getattr(it, "id", f"ET{i}") for i, it in enumerate(exit_ticket, start=1))
        rows.append(
            {
                "objective": f"Kiểm tra nhanh cuối giờ ({len(exit_ticket)} câu Exit Ticket)",
                "moet_level": " / ".join(dict.fromkeys(format_moet_level(getattr(it, "bloom_level", "understand")) for it in exit_ticket)),
                "bloom_label": "; ".join(dict.fromkeys(et_levels)),
                "activities_or_tiers": et_ids,
                "assessment_criteria": "Đo nhanh mức đạt chuẩn sau tiết dạy để điều chỉnh ôn tập buổi sau.",
            }
        )

    return rows


def build_bloom_rubric(plan: Any) -> list[dict[str, str]]:
    """Return a concise 3-level MOET/Bloom teacher grading rubric for differentiated tasks."""
    profile = getattr(plan, "profile", None)
    sup_pct = getattr(profile, "support_pct", 30) if profile else 30
    std_pct = getattr(profile, "standard_pct", 50) if profile else 50
    ext_pct = getattr(profile, "extension_pct", 20) if profile else 20

    return [
        {
            "level": "Cần hỗ trợ thêm (Mức A — Hỗ trợ)",
            "bloom_range": "Nhận biết → Thông hiểu cơ bản (Bloom 1–2)",
            "criteria": (
                "Nhận diện đúng công thức/dữ kiện khi có gợi ý từng bước; "
                "còn nhầm dấu hoặc thiếu bước kết luận. "
                f"Dự kiến theo hồ sơ lớp: ~{sup_pct}% học sinh."
            ),
            "next_step": "Ôn lại kiến thức tiên quyết và kèm ví dụ mẫu tương tự.",
        },
        {
            "level": "Đạt chuẩn tiết học (Mức B — Tiêu chuẩn)",
            "bloom_range": "Thông hiểu → Vận dụng (Bloom 2–3)",
            "criteria": (
                "Tự giải đúng các bước chuẩn SGK, trình bày rõ ký hiệu toán học "
                "và áp dụng được vào bài toán quen thuộc/thực tiễn cơ bản. "
                f"Dự kiến theo hồ sơ lớp: ~{std_pct}% học sinh."
            ),
            "next_step": "Củng cố tốc độ làm bài và thử sức thêm 1 câu Phân tích.",
        },
        {
            "level": "Đạt tốt / Vượt chuẩn (Mức C — Mở rộng)",
            "bloom_range": "Phân tích → Đánh giá / Sáng tạo (Bloom 4–6)",
            "criteria": (
                "Phân tích được điều kiện bài toán, kiểm chứng tính hợp lý của kết quả "
                "hoặc mở rộng mô hình trong đúng phạm vi Toán 10. "
                f"Dự kiến theo hồ sơ lớp: ~{ext_pct}% học sinh."
            ),
            "next_step": "Giao câu hỏi mở rộng/dự án nhỏ hoặc hỗ trợ bạn cùng bàn.",
        },
    ]
