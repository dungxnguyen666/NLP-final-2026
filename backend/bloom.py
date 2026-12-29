"""Revised Bloom's Taxonomy (2001) <-> MOET 4-level helpers (deterministic, zero LLM)."""

from __future__ import annotations

from functools import lru_cache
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

BLOOM_MOET_NOTE = (
    "Công văn 7991/BGDĐT-GDTrH dùng 3 mức Biết, Hiểu, Vận dụng. "
    "\"Vận dụng cao\" là mức mở rộng của nhóm cho Bloom 4–6, không phải mức chính thức."
)

# Bloom level of every syllabus objective, assigned by hand from the most demanding verb in its text.
# Proposed by the project team; a Math teacher should confirm it. Kept out of syllabus_index.json because that
# file is part of the dataset hash, and changing it would invalidate the FAISS index.
OBJECTIVE_BLOOM: dict[str, str] = {
    "B01_O1": "understand", "B01_O2": "apply", "B01_O3": "understand",
    "B02_O1": "understand", "B02_O2": "apply", "B02_O3": "apply",
    "C01_O1": "apply", "C01_O2": "apply",
    "B03_O1": "understand", "B03_O2": "apply", "B03_O3": "apply",
    "B04_O1": "apply", "B04_O2": "apply",
    "C02_O1": "apply",
    "B12_O1": "understand", "B12_O2": "apply",
    "B13_O1": "apply", "B13_O2": "analyze",
    "B14_O1": "apply", "B14_O2": "apply",
    "C05_O1": "analyze",
    "B15_O1": "remember", "B15_O2": "understand", "B15_O3": "apply",
    "B16_O1": "understand", "B16_O2": "apply", "B16_O3": "understand", "B16_O4": "apply",
    "B17_O1": "understand", "B17_O2": "apply",
    "B18_O1": "apply", "B18_O2": "apply",
    "C06_O1": "apply",
    "B23_O1": "apply",
    "B24_O1": "apply", "B24_O2": "analyze",
    "B25_O1": "apply", "B25_O2": "apply",
    "C08_O1": "apply",
    "B26_O1": "understand", "B26_O2": "apply",
    "B27_O1": "apply", "B27_O2": "apply",
    "C09_O1": "apply",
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
    # Longest first, so "vận dụng cao (Bloom 4)" is not read as plain "vận dụng".
    for prefix in sorted(_BLOOM_ALIASES, key=len, reverse=True):
        if len(prefix) > 2 and cleaned.startswith(prefix):
            return _BLOOM_ALIASES[prefix]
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
    """Return the Vietnamese level: the 3 official ones, or 'Vận dụng cao' for Bloom 4–6 (see BLOOM_MOET_NOTE)."""
    canonical = level if (isinstance(level, str) and level in BLOOM_METADATA) else "understand"
    return BLOOM_METADATA[canonical]["moet"]


@lru_cache(maxsize=1)
def _syllabus_objective_ids() -> dict[tuple[str, str], str]:
    # Imported here because schemas.py imports this module.
    from .ingest import DEFAULT_SYLLABUS_PATH, load_syllabus

    try:
        syllabus = load_syllabus(DEFAULT_SYLLABUS_PATH)
    except (OSError, ValueError):
        return {}
    return {
        (lesson_id, " ".join(objective.text.split())): objective.id
        for lesson_id, entry in syllabus.items()
        for objective in entry.objectives
    }


def _infer_objective_bloom(objective_text: str) -> str:
    """Guess from keywords; only for objectives a teacher typed, which OBJECTIVE_BLOOM cannot cover."""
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

    lesson_id = getattr(plan, "lesson_id", None) or ""

    for idx, obj in enumerate(objectives, start=1):
        objective_id = _syllabus_objective_ids().get((lesson_id, " ".join(obj.split())))
        level = OBJECTIVE_BLOOM.get(objective_id or "") or _infer_objective_bloom(obj)
        # Teacher-written objectives get generated IDs that end with their position in the list.
        accepted_ids = {objective_id} if objective_id else {f"{lesson_id}_CUSTOM_{idx}", f"{lesson_id}_OBJ_{idx}"}
        linked = []
        for a_idx, act in enumerate(activities, start=1):
            if not accepted_ids.intersection(getattr(act, "objective_ids", None) or []):
                continue
            tiers = [
                _TIER_DISPLAY_NAMES.get(task.tier, task.tier).split(" — ")[0]
                for task in getattr(act, "tiers", []) or []
            ]
            linked.append(f"HĐ {a_idx}: {act.phase}" + (f" ({', '.join(tiers)})" if tiers else ""))

        rows.append(
            {
                "objective": f"MT{idx}: {obj}",
                "moet_level": format_moet_level(level),
                "bloom_level": level,
                "bloom_label": format_bloom_badge(level),
                "activities_or_tiers": "; ".join(linked) or "Chưa có hoạt động nào gắn mục tiêu này",
                "assessment_criteria": BLOOM_METADATA[level]["tier_hint"],
            }
        )

    if exit_ticket:
        et_levels = [format_bloom_badge(getattr(it, "bloom_level", "understand")) for it in exit_ticket]
        et_ids = ", ".join(getattr(it, "id", f"ET{i}") for i, it in enumerate(exit_ticket, start=1))
        rows.append(
            {
                "objective": f"Kiểm tra nhanh cuối giờ ({len(exit_ticket)} câu Exit Ticket)",
                "moet_level": " / ".join(dict.fromkeys(format_moet_level(getattr(it, "bloom_level", "understand")) for it in exit_ticket)),
                "bloom_level": "",
                "bloom_label": "; ".join(dict.fromkeys(et_levels)),
                "activities_or_tiers": et_ids,
                "assessment_criteria": "Đo nhanh mức đạt chuẩn sau tiết dạy để điều chỉnh ôn tập buổi sau.",
            }
        )

    return rows


def group_objectives_by_level(plan: Any) -> list[tuple[str, list[str]]]:
    """Group the plan's objectives under names such as "Thông hiểu (Bậc 2)", lowest level first."""
    steps = {"remember": "Bậc 1", "understand": "Bậc 2", "apply": "Bậc 3"}
    levels: dict[str, list[str]] = {}
    for objective, row in zip(plan.objectives, build_bloom_matrix(plan)):
        level = row["bloom_level"]
        levels.setdefault(f"{format_moet_level(level)} ({steps.get(level, 'Bậc 4+')})", []).append(objective)
    return sorted(levels.items(), key=lambda item: item[0].split("Bậc ")[1])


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
