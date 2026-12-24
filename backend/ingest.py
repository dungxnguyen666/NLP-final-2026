"""Offline textbook ingestion, semantic chunking, corpus validation, and FAISS indexing (TV1)."""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import math
import os
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from time import sleep
from typing import Any, Protocol, Sequence, runtime_checkable

import faiss
import pymupdf
import httpx
import numpy as np
import yaml
from dotenv import dotenv_values

from .schemas import SCHEMA_VERSION, BlockType, LessonSyllabus, TextbookChunk

logger = logging.getLogger(__name__)
REPO_ROOT = Path(__file__).resolve().parents[1]
ENV_FILE = REPO_ROOT / ".env"
DEFAULT_OPENAI_EMBEDDING_MODEL = "text-embedding-3-large"
DEFAULT_OPENAI_BASE_URL = "https://api.openai.com/v1"
DEFAULT_DATA_DIR = REPO_ROOT / "data"
DEFAULT_MARKDOWN_DIR = DEFAULT_DATA_DIR / "cleaned_markdown"
DEFAULT_ASSETS_DIR = DEFAULT_DATA_DIR / "assets"
DEFAULT_CHUNKS_PATH = DEFAULT_DATA_DIR / "chunks.jsonl"
DEFAULT_SYLLABUS_PATH = DEFAULT_DATA_DIR / "syllabus_index.json"
DEFAULT_INDEX_DIR = REPO_ROOT / "indexes"

FAISS_INDEX_FILENAME = "chunks.faiss"
ID_MAP_FILENAME = "chunk_id_map.json"
MANIFEST_FILENAME = "index_manifest.json"

REQUIRED_CORE_LESSONS: tuple[str, ...] = (
    "B01",
    "B02",
    "B03",
    "B04",
    "B12",
    "B13",
    "B14",
    "B15",
    "B16",
    "B17",
    "B18",
    "B23",
    "B24",
    "B25",
    "B26",
    "B27",
)
FORBIDDEN_GEOMETRY_CHAPTERS: frozenset[str] = frozenset({"III", "IV", "VII"})
SUPPORTED_CHAPTERS: frozenset[str] = frozenset({"I", "II", "V", "VI", "VIII", "IX"})

CHUNK_ID_REGEX = re.compile(r"^T[12]_(?:B\d{2}|C\d{2})_[A-Z]+\d{2}$")
BLOCK_HEADER_REGEX = re.compile(r"^##\s+(?:\[(?P<chunk_id>[^\]]+)\]\s+)?(?P<meta>.+)$")
FRONTMATTER_REGEX = re.compile(r"^---\s*\n(?P<yaml>.*?)\n---\s*\n?", re.DOTALL)
WORD_TOKEN_REGEX = re.compile(r"[0-9a-zA-ZÀ-ỹ_]+|[+\-*/^=<>!]+|\\[a-zA-Z]+")

BLOCK_TYPE_CODES: dict[BlockType, str] = {
    "definition": "DEF",
    "theorem": "THM",
    "worked_example": "EX",
    "activity": "ACT",
    "exercise": "EXR",
    "table": "TBL",
    "figure": "FIG",
    "review_note": "REV",
}


# ---------------------------------------------------------------------------
# 1. Step 0 Locked Bridge Loaders (DO NOT alter parameter signatures)
# ---------------------------------------------------------------------------


def load_chunks(path: Path | str) -> list[TextbookChunk]:
    """Load validated textbook chunks from a JSONL file."""
    file_path = Path(path)
    if not file_path.is_file():
        raise FileNotFoundError(f"Chunks file not found: {file_path}")

    chunks: list[TextbookChunk] = []
    seen_ids: set[str] = set()
    for line_no, raw_line in enumerate(file_path.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            continue
        chunk = TextbookChunk.model_validate_json(line)
        if chunk.chunk_id in seen_ids:
            raise ValueError(f"Duplicate chunk_id '{chunk.chunk_id}' at line {line_no} in {file_path}")
        seen_ids.add(chunk.chunk_id)
        chunks.append(chunk)
    return chunks


def load_syllabus(path: Path | str) -> dict[str, LessonSyllabus]:
    """Load validated syllabus entries keyed by lesson_id from JSON (preserving curriculum order)."""
    file_path = Path(path)
    if not file_path.is_file():
        raise FileNotFoundError(f"Syllabus file not found: {file_path}")

    payload = json.loads(file_path.read_text(encoding="utf-8"))
    if isinstance(payload, dict):
        raw_items = list(payload.values())
    elif isinstance(payload, list):
        raw_items = payload
    else:
        raise ValueError(f"Syllabus JSON must be a list or mapping, got {type(payload).__name__}")

    syllabus: dict[str, LessonSyllabus] = {}
    for item in raw_items:
        entry = LessonSyllabus.model_validate(item)
        if entry.lesson_id in syllabus:
            raise ValueError(f"Duplicate lesson_id '{entry.lesson_id}' in {file_path}")
        syllabus[entry.lesson_id] = entry
    return syllabus


# ---------------------------------------------------------------------------
# 2. PDF Extraction & Cleaned Markdown Semantic Chunking
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PageExtractionReport:
    pdf_page_index: int
    printed_page: int
    needs_manual_review: bool
    review_reasons: tuple[str, ...]
    extracted_assets: tuple[str, ...]


def _detect_page_formula_or_layout_risk(text: str, image_count: int) -> list[str]:
    reasons: list[str] = []
    if not text.strip():
        reasons.append("empty_text_layer")
    if "\ufffd" in text:
        reasons.append("replacement_char_detected")
    private_use_count = sum(1 for ch in text if "\ue000" <= ch <= "\uf8ff")
    if private_use_count >= 3:
        reasons.append(f"font_private_use_glyphs({private_use_count})")
    if image_count > 0:
        reasons.append(f"embedded_images({image_count})")
    return reasons


def _infer_block_type_from_heading(paragraph: str) -> BlockType:
    lowered = paragraph.strip().lower()
    if lowered.startswith(("định nghĩa", "khái niệm", "mệnh đề chứa biến")):
        return "definition"
    if lowered.startswith(("định lí", "tính chất", "quy tắc", "công thức", "nhận xét")):
        return "theorem"
    if lowered.startswith("ví dụ"):
        return "worked_example"
    if lowered.startswith(("hoạt động", "thực hành", "khám phá", "vận dụng")):
        return "activity"
    if lowered.startswith(("bài tập", "luyện tập", "câu ")):
        return "exercise"
    if lowered.startswith(("bảng ", "|")):
        return "table"
    if lowered.startswith("hình "):
        return "figure"
    return "review_note"


def extract_pdf_to_markdown(
    pdf_path: Path | str,
    output_md_path: Path | str,
    *,
    volume: int,
    chapter: str,
    lesson_id: str,
    lesson_order: int,
    title: str,
    start_pdf_page: int = 0,
    end_pdf_page: int | None = None,
    printed_page_offset: int = 1,
    assets_dir: Path | str | None = None,
    min_image_px: int = 96,
) -> list[PageExtractionReport]:
    """Extract a lesson page range from a textbook PDF using PyMuPDF into reviewable Markdown."""
    if chapter in FORBIDDEN_GEOMETRY_CHAPTERS:
        raise ValueError(f"Chapter '{chapter}' belongs to excluded Geometry scope (III, IV, VII).")

    src_pdf = Path(pdf_path)
    out_md = Path(output_md_path)
    out_md.parent.mkdir(parents=True, exist_ok=True)
    target_assets_dir = Path(assets_dir) if assets_dir is not None else None
    if target_assets_dir is not None:
        target_assets_dir.mkdir(parents=True, exist_ok=True)

    reports: list[PageExtractionReport] = []
    counters: dict[str, int] = {}
    lesson_prefix = lesson_id.split("_")[0]

    lines = [
        "---",
        f'edition: "Toán 10 - Kết nối tri thức với cuộc sống (Tập {volume})"',
        f"volume: {volume}",
        f'chapter: "{chapter}"',
        f'lesson_id: "{lesson_id}"',
        f"lesson_order: {lesson_order}",
        f'title: "{title}"',
        'review_state: "draft"',
        "---",
        "",
    ]

    with pymupdf.open(src_pdf) as doc:
        last_page = (len(doc) - 1) if end_pdf_page is None else min(end_pdf_page, len(doc) - 1)
        if start_pdf_page < 0 or start_pdf_page > last_page:
            raise ValueError(f"Invalid PDF page range [{start_pdf_page}, {last_page}] for {src_pdf}.")

        for page_idx in range(start_pdf_page, last_page + 1):
            page = doc[page_idx]
            printed_page = max(1, page_idx + printed_page_offset)
            raw_text = page.get_text("text") or ""
            images = page.get_images(full=True)
            saved_assets: list[str] = []

            if target_assets_dir is not None and images:
                for img_pos, img_info in enumerate(images, start=1):
                    xref = img_info[0]
                    pix = pymupdf.Pixmap(doc, xref)
                    try:
                        if pix.width >= min_image_px and pix.height >= min_image_px:
                            if pix.n - pix.alpha > 3:
                                pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
                            asset_name = f"T{volume}_{lesson_prefix}_P{printed_page:03d}_IMG{img_pos:02d}.png"
                            pix.save(target_assets_dir / asset_name)
                            saved_assets.append(asset_name)
                    finally:
                        pix = None

            reasons = _detect_page_formula_or_layout_risk(raw_text, len(images))
            reports.append(
                PageExtractionReport(
                    pdf_page_index=page_idx,
                    printed_page=printed_page,
                    needs_manual_review=bool(reasons),
                    review_reasons=tuple(reasons),
                    extracted_assets=tuple(saved_assets),
                )
            )

            paragraphs = [
                re.sub(r"[ \t]+", " ", block.strip())
                for block in re.split(r"\n\s*\n", raw_text)
                if block.strip()
            ]
            if not paragraphs and saved_assets:
                paragraphs = [f"Hình minh họa trang {printed_page} (cần rà soát alt-text thủ công)."]

            for p_idx, paragraph in enumerate(paragraphs):
                block_type: BlockType = (
                    "figure" if (saved_assets and p_idx == len(paragraphs) - 1 and paragraph.startswith("Hình"))
                    else _infer_block_type_from_heading(paragraph)
                )
                code = BLOCK_TYPE_CODES[block_type]
                counters[code] = counters.get(code, 0) + 1
                chunk_id = f"T{volume}_{lesson_prefix}_{code}{counters[code]:02d}"
                meta_parts = [
                    f"block_type={block_type}",
                    f"printed_page={printed_page}",
                    f"pdf_page_index={page_idx}",
                ]
                if saved_assets and p_idx == 0:
                    meta_parts.append(f"assets={','.join(saved_assets)}")
                lines.append(f"## [{chunk_id}] " + " | ".join(meta_parts))
                lines.append(paragraph)
                lines.append("")

    out_md.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    return reports


def _split_oversized_text(content: str, max_chars: int) -> list[str]:
    """Split an oversized semantic block cleanly on paragraph/sentence boundaries."""
    if len(content) <= max_chars:
        return [content]

    units = [part.strip() for part in re.split(r"(?:\n\s*\n|(?<=[.?!;])\s+)", content) if part.strip()]
    pieces: list[str] = []
    current = ""
    for unit in units:
        candidate = f"{current} {unit}".strip() if current else unit
        if current and len(candidate) > max_chars:
            pieces.append(current)
            current = unit
        else:
            current = candidate
    if current:
        pieces.append(current)
    return pieces or [content]


def parse_markdown_file(
    md_path: Path | str,
    *,
    max_chunk_chars: int = 1600,
) -> list[TextbookChunk]:
    """Parse one cleaned Markdown lesson file into validated TextbookChunk objects."""
    path = Path(md_path)
    raw_text = path.read_text(encoding="utf-8")
    fm_match = FRONTMATTER_REGEX.match(raw_text)
    if not fm_match:
        raise ValueError(f"Markdown file '{path}' is missing YAML frontmatter.")

    frontmatter = yaml.safe_load(fm_match.group("yaml")) or {}
    volume = int(frontmatter["volume"])
    chapter = str(frontmatter["chapter"]).strip()
    lesson_id = str(frontmatter["lesson_id"]).strip()
    lesson_order = int(frontmatter["lesson_order"])
    lesson_prefix = lesson_id.split("_")[0]

    if chapter in FORBIDDEN_GEOMETRY_CHAPTERS:
        raise ValueError(f"Excluded Geometry chapter '{chapter}' encountered in {path}.")

    body = raw_text[fm_match.end() :]
    raw_blocks: list[tuple[str | None, dict[str, str], str]] = []
    current_id: str | None = None
    current_meta: dict[str, str] | None = None
    buffer: list[str] = []

    for line in body.splitlines():
        header_match = BLOCK_HEADER_REGEX.match(line.strip())
        if header_match:
            if current_meta is not None:
                content = "\n".join(buffer).strip()
                if content:
                    raw_blocks.append((current_id, current_meta, content))
            current_id = header_match.group("chunk_id")
            meta_dict: dict[str, str] = {}
            for part in header_match.group("meta").split("|"):
                if "=" in part:
                    key, val = part.split("=", 1)
                    meta_dict[key.strip()] = val.strip()
            current_meta = meta_dict
            buffer = []
        elif current_meta is not None:
            buffer.append(line)

    if current_meta is not None:
        content = "\n".join(buffer).strip()
        if content:
            raw_blocks.append((current_id, current_meta, content))

    counters: dict[str, int] = {}
    used_ids: set[str] = set()
    chunks: list[TextbookChunk] = []

    def next_generated_id(code: str) -> str:
        while True:
            counters[code] = counters.get(code, 0) + 1
            candidate = f"T{volume}_{lesson_prefix}_{code}{counters[code]:02d}"
            if candidate not in used_ids:
                used_ids.add(candidate)
                return candidate

    for explicit_id, meta, content in raw_blocks:
        block_type_str = meta.get("block_type", "review_note")
        code = BLOCK_TYPE_CODES.get(block_type_str, "REV")  # type: ignore[arg-type]
        printed_page = int(meta["printed_page"]) if meta.get("printed_page") else None
        pdf_page_index = int(meta["pdf_page_index"]) if meta.get("pdf_page_index") else None
        assets = [item.strip() for item in meta.get("assets", "").split(",") if item.strip()]
        base_links = [item.strip() for item in meta.get("linked", "").split(",") if item.strip()]

        # Never split a worked_example unless it exceeds 1.5x max_chunk_chars
        effective_limit = int(max_chunk_chars * 1.5) if block_type_str == "worked_example" else max_chunk_chars
        pieces = _split_oversized_text(content, max_chars=effective_limit)

        if len(pieces) == 1:
            if explicit_id:
                chunk_id = explicit_id.strip()
                used_ids.add(chunk_id)
                tail_digits = re.search(r"(\d+)$", chunk_id)
                if tail_digits:
                    counters[code] = max(counters.get(code, 0), int(tail_digits.group(1)))
            else:
                chunk_id = next_generated_id(code)

            chunks.append(
                TextbookChunk(
                    chunk_id=chunk_id,
                    volume=volume,  # type: ignore[arg-type]
                    chapter=chapter,
                    lesson_id=lesson_id,
                    lesson_order=lesson_order,
                    block_type=block_type_str,  # type: ignore[arg-type]
                    printed_page=printed_page,
                    pdf_page_index=pdf_page_index,
                    content_md=pieces[0],
                    asset_ids=assets,
                    linked_chunk_ids=base_links,
                )
            )
        else:
            part_ids: list[str] = []
            for idx in range(len(pieces)):
                if idx == 0 and explicit_id and explicit_id.strip() not in used_ids:
                    cid = explicit_id.strip()
                    used_ids.add(cid)
                    tail_digits = re.search(r"(\d+)$", cid)
                    if tail_digits:
                        counters[code] = max(counters.get(code, 0), int(tail_digits.group(1)))
                else:
                    cid = next_generated_id(code)
                part_ids.append(cid)

            for idx, piece in enumerate(pieces):
                sibling_links = [pid for pid in part_ids if pid != part_ids[idx]]
                merged_links = list(dict.fromkeys([*base_links, *sibling_links]))
                chunks.append(
                    TextbookChunk(
                        chunk_id=part_ids[idx],
                        volume=volume,  # type: ignore[arg-type]
                        chapter=chapter,
                        lesson_id=lesson_id,
                        lesson_order=lesson_order,
                        block_type=block_type_str,  # type: ignore[arg-type]
                        printed_page=printed_page,
                        pdf_page_index=pdf_page_index,
                        content_md=piece,
                        asset_ids=assets if idx == 0 else [],
                        linked_chunk_ids=merged_links,
                    )
                )

    return chunks


def build_chunks_from_markdown(
    markdown_dir: Path | str = DEFAULT_MARKDOWN_DIR,
    output_jsonl_path: Path | str = DEFAULT_CHUNKS_PATH,
    *,
    syllabus_path: Path | str | None = DEFAULT_SYLLABUS_PATH,
    max_chunk_chars: int = 1600,
) -> list[TextbookChunk]:
    """Compile all cleaned Markdown files under T1/ and T2/ into data/chunks.jsonl."""
    md_root = Path(markdown_dir)
    md_files = sorted(md_root.rglob("*.md"))
    if not md_files:
        raise FileNotFoundError(f"No cleaned Markdown files found under {md_root}")

    lesson_chunks: dict[str, list[TextbookChunk]] = {}
    for md_file in md_files:
        parsed = parse_markdown_file(md_file, max_chunk_chars=max_chunk_chars)
        for chunk in parsed:
            lesson_chunks.setdefault(chunk.lesson_id, []).append(chunk)

    ordered_chunks: list[TextbookChunk] = []
    if syllabus_path is not None and Path(syllabus_path).is_file():
        syllabus = load_syllabus(syllabus_path)
        for lesson_id in syllabus:
            ordered_chunks.extend(lesson_chunks.pop(lesson_id, []))
    for remaining_id in sorted(lesson_chunks):
        ordered_chunks.extend(lesson_chunks[remaining_id])

    out_path = Path(output_jsonl_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    serialized = "\n".join(chunk.model_dump_json() for chunk in ordered_chunks) + "\n"
    out_path.write_text(serialized, encoding="utf-8")
    return ordered_chunks


# ---------------------------------------------------------------------------
# 3. Whole-Corpus Integrity & Scope Validation
# ---------------------------------------------------------------------------


def validate_corpus(
    chunks: Sequence[TextbookChunk],
    syllabus: dict[str, LessonSyllabus],
    *,
    assets_dir: Path | str | None = DEFAULT_ASSETS_DIR,
    require_full_16_lessons: bool = True,
) -> list[str]:
    """Validate chunk IDs, page metadata, assets, linked chunks, and 6-chapter scope rules."""
    errors: list[str] = []
    lesson_positions = {lesson_id: idx for idx, lesson_id in enumerate(syllabus)}

    if require_full_16_lessons:
        missing_core = [lid for lid in REQUIRED_CORE_LESSONS if lid not in syllabus]
        if missing_core:
            errors.append(f"Missing required core lessons in syllabus: {missing_core}")

        core_entries = [syllabus[lid] for lid in REQUIRED_CORE_LESSONS if lid in syllabus]
        algebra_count = sum(1 for entry in core_entries if entry.track == "algebra")
        stats_count = sum(1 for entry in core_entries if entry.track == "statistics")
        prob_count = sum(1 for entry in core_entries if entry.track == "probability")
        if (algebra_count, stats_count, prob_count) != (11, 3, 2):
            errors.append(
                f"Core track counts must be (11 algebra, 3 statistics, 2 probability), "
                f"got ({algebra_count}, {stats_count}, {prob_count})."
            )

    for lesson_id, entry in syllabus.items():
        if entry.chapter in FORBIDDEN_GEOMETRY_CHAPTERS:
            errors.append(f"Syllabus entry '{lesson_id}' uses excluded Geometry chapter '{entry.chapter}'.")
        if entry.chapter not in SUPPORTED_CHAPTERS:
            errors.append(f"Syllabus entry '{lesson_id}' uses unsupported chapter '{entry.chapter}'.")
        if not entry.objectives:
            errors.append(f"Syllabus entry '{lesson_id}' has no objectives.")

        cur_pos = lesson_positions[lesson_id]
        for prereq in entry.prerequisite_lessons:
            if prereq not in syllabus:
                errors.append(f"Lesson '{lesson_id}' references unknown prerequisite '{prereq}'.")
            elif lesson_positions[prereq] >= cur_pos:
                errors.append(
                    f"Lesson '{lesson_id}' references non-prior prerequisite '{prereq}' (cyclic or future leak)."
                )

    chunk_by_id: dict[str, TextbookChunk] = {}
    chunks_per_lesson: dict[str, int] = {}
    assets_root = Path(assets_dir) if assets_dir is not None else None

    for chunk in chunks:
        if chunk.chunk_id in chunk_by_id:
            errors.append(f"Duplicate chunk_id '{chunk.chunk_id}'.")
        chunk_by_id[chunk.chunk_id] = chunk
        chunks_per_lesson[chunk.lesson_id] = chunks_per_lesson.get(chunk.lesson_id, 0) + 1

        if not CHUNK_ID_REGEX.match(chunk.chunk_id):
            errors.append(f"Chunk ID '{chunk.chunk_id}' does not match canonical pattern.")
        if chunk.chapter in FORBIDDEN_GEOMETRY_CHAPTERS:
            errors.append(f"Chunk '{chunk.chunk_id}' belongs to excluded Geometry chapter '{chunk.chapter}'.")
        if chunk.printed_page is None or chunk.pdf_page_index is None:
            errors.append(f"Chunk '{chunk.chunk_id}' is missing printed_page or pdf_page_index.")

        if chunk.lesson_id not in syllabus:
            errors.append(f"Chunk '{chunk.chunk_id}' references unknown lesson_id '{chunk.lesson_id}'.")
        else:
            syl = syllabus[chunk.lesson_id]
            if (chunk.volume, chunk.chapter, chunk.lesson_order) != (syl.volume, syl.chapter, syl.lesson_order):
                errors.append(
                    f"Chunk '{chunk.chunk_id}' metadata {(chunk.volume, chunk.chapter, chunk.lesson_order)} "
                    f"mismatches syllabus {(syl.volume, syl.chapter, syl.lesson_order)}."
                )

        if assets_root is not None:
            for asset_id in chunk.asset_ids:
                if not (assets_root / asset_id).is_file():
                    errors.append(f"Chunk '{chunk.chunk_id}' references missing asset '{asset_id}'.")

    for chunk in chunks:
        for linked_id in chunk.linked_chunk_ids:
            if linked_id not in chunk_by_id:
                errors.append(f"Chunk '{chunk.chunk_id}' references missing linked_chunk_id '{linked_id}'.")

    if require_full_16_lessons:
        empty_lessons = [lid for lid in syllabus if chunks_per_lesson.get(lid, 0) == 0]
        if empty_lessons:
            errors.append(f"Syllabus lessons without any textbook chunks: {empty_lessons}")

    return errors


# ---------------------------------------------------------------------------
# 4. Dataset Hash, Multilingual / Offline Embedders & FAISS Index Store
# ---------------------------------------------------------------------------


def compute_dataset_hash(
    chunks_path: Path | str = DEFAULT_CHUNKS_PATH,
    syllabus_path: Path | str = DEFAULT_SYLLABUS_PATH,
) -> str:
    """Compute a deterministic SHA-256 hash over chunks.jsonl and syllabus_index.json."""
    digest = hashlib.sha256()
    for label, file_path in (("chunks", Path(chunks_path)), ("syllabus", Path(syllabus_path))):
        digest.update(f"=={label}==\n".encode("utf-8"))
        normalized = file_path.read_text(encoding="utf-8").replace("\r\n", "\n").strip()
        digest.update(normalized.encode("utf-8"))
        digest.update(b"\n")
    return digest.hexdigest()


_MATH_CANONICAL_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\\delta\b|\bdelta\b|b\^2\s*-\s*4ac"), "m:delta"),
    (re.compile(r"\\omega\b|\bomega\b"), "m:omega"),
    (re.compile(r"\\forall\b|với mọi|voi moi"), "m:forall"),
    (re.compile(r"\\exists\b|tồn tại|ton tai"), "m:exists"),
    (re.compile(r"\\leq?\b|<=|≤"), "m:le"),
    (re.compile(r"\\geq?\b|>=|≥"), "m:ge"),
    (re.compile(r"\\neq?\b|!=|≠"), "m:neq"),
    (re.compile(r"\\cup\b"), "m:cup"),
    (re.compile(r"\\cap\b"), "m:cap"),
    (re.compile(r"\\subset(?:eq)?\b"), "m:subset"),
    (re.compile(r"\\in\b"), "m:in"),
    (re.compile(r"\bc[_^]?\{?[a-z0-9]+\}?[_^]?\{?[a-z0-9]+\}?"), "m:comb_c"),
    (re.compile(r"\ba[_^]?\{?[a-z0-9]+\}?[_^]?\{?[a-z0-9]+\}?"), "m:perm_a"),
    (re.compile(r"\bp_\{?n\}?\b"), "m:perm_p"),
    (re.compile(r"\bq_?[123]\b"), "m:quartile"),
    (re.compile(r"\\(?:bar|overline)\{?a\}?|bar\(a\)|biến cố đối|bien co doi"), "m:complement"),
    (re.compile(r"(?<!\d)1[.,]5(?!\d)"), "m:1_5"),
    (re.compile(r"n\(a\)\s*/\s*n\("), "m:classical_prob"),
    (re.compile(r"[-−]b\s*/\s*\(?2a\)?"), "m:vertex_x"),
)


def _extract_math_canonical_tokens(lowered_text: str) -> list[str]:
    """Emit additive canonical math tokens bridging LaTeX notation and Vietnamese prose."""
    tokens: list[str] = []
    for pattern, canonical in _MATH_CANONICAL_PATTERNS:
        if pattern.search(lowered_text):
            tokens.append(canonical)
    return tokens


def normalize_vietnamese_tokens(text: str) -> list[str]:
    """Tokenize Vietnamese + LaTeX math preserving raw, ASCII-folded, and canonical math stems."""
    lowered = text.lower()
    raw_tokens = WORD_TOKEN_REGEX.findall(lowered)
    folded_text = "".join(
        ch for ch in unicodedata.normalize("NFD", lowered.replace("đ", "d")) if unicodedata.category(ch) != "Mn"
    )
    folded_tokens = WORD_TOKEN_REGEX.findall(folded_text)
    math_tokens = _extract_math_canonical_tokens(lowered)
    return [*raw_tokens, *(f"f:{tok}" for tok in folded_tokens), *math_tokens]


@runtime_checkable
class TextEmbedder(Protocol):
    """Protocol for producing L2-normalized float32 embeddings for FAISS IndexFlatIP."""

    @property
    def model_name(self) -> str: ...

    @property
    def dimension(self) -> int: ...

    def encode(self, texts: Sequence[str]) -> np.ndarray: ...


class DeterministicTextEmbedder:
    """Offline multilingual + math feature-hashing embedder (L2-normalized for cosine FAISS)."""

    def __init__(self, dimension: int = 384) -> None:
        if dimension <= 0:
            raise ValueError("Embedding dimension must be positive.")
        self._dimension = dimension

    @property
    def model_name(self) -> str:
        return f"deterministic-vn-math-v1-{self._dimension}d"

    @property
    def dimension(self) -> int:
        return self._dimension

    def encode(self, texts: Sequence[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, self._dimension), dtype=np.float32)

        matrix = np.zeros((len(texts), self._dimension), dtype=np.float32)
        for row_idx, text in enumerate(texts):
            tokens = normalize_vietnamese_tokens(text)
            features: list[tuple[str, float]] = []

            # Unigrams (high weight) + bigrams (phrase precision: e.g. "trục đối xứng", "tam thức bậc hai")
            for idx, tok in enumerate(tokens):
                weight = 1.6 if not tok.startswith("f:") else 1.1
                features.append((f"u:{tok}", weight))
                if idx + 1 < len(tokens) and (tok.startswith("f:") == tokens[idx + 1].startswith("f:")):
                    features.append((f"b:{tok}_{tokens[idx + 1]}", 1.9))

            # Character 4-grams for formula fragments & morphological robustness
            compact = re.sub(r"\s+", " ", text.lower()).strip()
            for pos in range(max(0, len(compact) - 3)):
                features.append((f"c:{compact[pos : pos + 4]}", 0.35))

            if not features:
                features.append(("__empty__", 1.0))

            tf_counts: dict[str, float] = {}
            for feat, weight in features:
                tf_counts[feat] = tf_counts.get(feat, 0.0) + weight

            for feat, score in tf_counts.items():
                h = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
                val = int.from_bytes(h, "little")
                bucket = val % self._dimension
                sign = 1.0 if ((val >> 63) & 1) == 0 else -1.0
                matrix[row_idx, bucket] += sign * (1.0 + math.log1p(score))

        faiss.normalize_L2(matrix)
        return matrix


def _read_env_value(name: str, default: str = "", *, env_file: Path = ENV_FILE) -> str:
    """Read process environment first and fall back to local .env settings."""
    if name in os.environ:
        raw = os.environ.get(name)
        return (raw or default).strip()
    if env_file.is_file():
        file_values = dotenv_values(env_file, interpolate=False)
        if name in file_values and file_values[name] is not None:
            return str(file_values[name]).strip()
    return default.strip()


class OpenAICompatibleEmbedder:
    """HTTP client embedder for OpenAI /embeddings and OpenAI-compatible endpoints."""

    def __init__(
        self,
        *,
        model: str | None = None,
        api_key: str | None = None,
        base_url: str | None = None,
        dimensions: int | None = None,
        timeout_seconds: float = 30.0,
        batch_size: int = 64,
        max_retries: int = 2,
        env_file: Path = ENV_FILE,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if batch_size <= 0:
            raise ValueError("batch_size must be positive.")
        if max_retries < 0:
            raise ValueError("max_retries must be non-negative.")

        self._model = (model or _read_env_value("EMBEDDING_MODEL", DEFAULT_OPENAI_EMBEDDING_MODEL, env_file=env_file)).strip()
        self._base_url = (base_url or _read_env_value("EMBEDDING_BASE_URL", DEFAULT_OPENAI_BASE_URL, env_file=env_file)).rstrip("/")
        llm_base = _read_env_value("LLM_BASE_URL", "", env_file=env_file).rstrip("/")
        resolved_key = (
            api_key
            or _read_env_value("EMBEDDING_API_KEY", env_file=env_file)
            or _read_env_value("OPENAI_API_KEY", env_file=env_file)
        )
        # Only reuse LLM_API_KEY when LLM_BASE_URL points to the exact same endpoint host/prefix
        if not resolved_key and llm_base and llm_base == self._base_url:
            resolved_key = _read_env_value("LLM_API_KEY", env_file=env_file)
        self._api_key = resolved_key.strip()

        if dimensions is None:
            raw_dim = _read_env_value("EMBEDDING_DIMENSIONS", env_file=env_file)
            if raw_dim:
                try:
                    parsed_dim = int(raw_dim)
                except ValueError as exc:
                    raise ValueError(f"Invalid EMBEDDING_DIMENSIONS: {raw_dim!r}") from exc
                if parsed_dim <= 0:
                    raise ValueError("EMBEDDING_DIMENSIONS must be positive.")
                dimensions = parsed_dim
        elif dimensions <= 0:
            raise ValueError("dimensions must be positive.")

        self._dimensions = dimensions
        self._timeout = timeout_seconds
        self._batch_size = batch_size
        self._max_retries = max_retries
        self._transport = transport
        self._dimension = dimensions or 0

    @property
    def model_name(self) -> str:
        return f"{self._model}-{self._dimensions}d" if self._dimensions is not None else self._model

    @property
    def dimension(self) -> int:
        return self._dimension

    @staticmethod
    def _retry_after_seconds(resp: httpx.Response) -> float | None:
        raw = resp.headers.get("Retry-After")
        if not raw:
            return None
        try:
            delay = float(raw)
        except ValueError:
            return None
        return max(0.0, delay) if math.isfinite(delay) and delay <= 30.0 else None

    @staticmethod
    def _error_code(resp: httpx.Response) -> str | None:
        try:
            return resp.json().get("error", {}).get("code")
        except (ValueError, AttributeError, TypeError):
            return None

    def _embed_batch(self, client: httpx.Client, batch: list[str]) -> list[list[float]]:
        payload: dict[str, Any] = {"model": self._model, "input": batch}
        if self._dimensions is not None:
            payload["dimensions"] = self._dimensions

        last_exc: Exception | None = None
        for attempt in range(self._max_retries + 1):
            retry_after: float | None = None
            can_retry = False
            try:
                resp = client.post(f"{self._base_url}/embeddings", json=payload)
                if resp.is_success:
                    body = resp.json()
                    rows = sorted(body["data"], key=lambda item: item["index"])
                    if len(rows) != len(batch):
                        raise RuntimeError(
                            f"Embedding endpoint returned {len(rows)} vectors for batch of {len(batch)}."
                        )
                    return [row["embedding"] for row in rows]

                status = resp.status_code
                quota_exhausted = status == 429 and self._error_code(resp) == "insufficient_quota"
                can_retry = not quota_exhausted and (status in (408, 429) or 500 <= status <= 599)
                retry_after = self._retry_after_seconds(resp) if can_retry else None
                last_exc = RuntimeError(f"Embedding API failed with HTTP {status} ({self._model}).")
            except (httpx.TimeoutException, httpx.TransportError, ValueError, KeyError, TypeError) as exc:
                last_exc = exc
                can_retry = isinstance(exc, (httpx.TimeoutException, httpx.TransportError))

            if not can_retry or attempt == self._max_retries:
                assert last_exc is not None
                raise last_exc
            delay = min(8.0, 0.5 * (2 ** attempt))
            sleep(max(delay, retry_after or 0.0))

        assert last_exc is not None
        raise last_exc

    def encode(self, texts: Sequence[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, max(1, self._dimension)), dtype=np.float32)
        if not self._base_url or not self._api_key:
            raise RuntimeError(
                "OpenAICompatibleEmbedder requires EMBEDDING_API_KEY (or OPENAI_API_KEY) and EMBEDDING_BASE_URL."
            )

        items = list(texts)
        vectors: list[list[float]] = []
        headers = {"Authorization": f"Bearer {self._api_key}", "Content-Type": "application/json"}
        with httpx.Client(headers=headers, timeout=self._timeout, transport=self._transport) as client:
            for start in range(0, len(items), self._batch_size):
                batch = items[start : start + self._batch_size]
                vectors.extend(self._embed_batch(client, batch))

        matrix = np.asarray(vectors, dtype=np.float32)
        self._dimension = int(matrix.shape[1])
        faiss.normalize_L2(matrix)
        return matrix


def create_default_embedder(*, env_file: Path = ENV_FILE) -> TextEmbedder:
    """Return OpenAI API embedder when enabled/keyed, otherwise deterministic offline embedder."""
    backend = _read_env_value("EMBEDDING_BACKEND", "auto", env_file=env_file).lower()
    if backend == "deterministic":
        return DeterministicTextEmbedder()
    if backend in ("openai", "api"):
        return OpenAICompatibleEmbedder(env_file=env_file)
    if backend in ("auto", ""):
        if _read_env_value("EMBEDDING_API_KEY", env_file=env_file) or _read_env_value("OPENAI_API_KEY", env_file=env_file):
            return OpenAICompatibleEmbedder(env_file=env_file)
        return DeterministicTextEmbedder()
    raise ValueError(f"Unsupported EMBEDDING_BACKEND: {backend!r}")


@dataclass(frozen=True)
class FAISSIndexBundle:
    index: Any
    chunk_ids: tuple[str, ...]
    manifest: dict[str, Any]


def format_chunk_for_embedding(chunk: TextbookChunk, lesson_title: str = "") -> str:
    """Combine lesson metadata and markdown content for higher dense retrieval recall."""
    prefix = f"Tập {chunk.volume} Chương {chunk.chapter} {chunk.lesson_id}"
    if lesson_title:
        prefix = f"{prefix} {lesson_title}"
    return f"{prefix} [{chunk.block_type}]: {chunk.content_md}"


def build_faiss_index(
    chunks: Sequence[TextbookChunk],
    *,
    syllabus: dict[str, LessonSyllabus] | None = None,
    index_dir: Path | str = DEFAULT_INDEX_DIR,
    embedder: TextEmbedder | None = None,
    dataset_hash: str = "",
) -> FAISSIndexBundle:
    """Embed textbook chunks, build an exact inner-product FAISS index, and persist manifest."""
    if not chunks:
        raise ValueError("Cannot build FAISS index over an empty chunk sequence.")

    active_embedder = embedder or create_default_embedder()
    texts = [
        format_chunk_for_embedding(
            chunk,
            lesson_title=syllabus[chunk.lesson_id].title if (syllabus and chunk.lesson_id in syllabus) else "",
        )
        for chunk in chunks
    ]
    vectors = np.ascontiguousarray(active_embedder.encode(texts), dtype=np.float32)
    dim = int(vectors.shape[1])

    index = faiss.IndexFlatIP(dim)
    index.add(vectors)

    out_dir = Path(index_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / FAISS_INDEX_FILENAME).write_bytes(faiss.serialize_index(index).tobytes())

    chunk_ids = tuple(chunk.chunk_id for chunk in chunks)
    (out_dir / ID_MAP_FILENAME).write_text(
        json.dumps(list(chunk_ids), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    lesson_ids = {chunk.lesson_id for chunk in chunks}
    core_count = sum(1 for lid in lesson_ids if lid in REQUIRED_CORE_LESSONS)
    manifest: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "dataset_hash": dataset_hash,
        "embedding_model": active_embedder.model_name,
        "dimension": dim,
        "chunk_count": len(chunk_ids),
        "lesson_count": len(lesson_ids),
        "core_lesson_count": core_count,
        "review_section_count": len(lesson_ids) - core_count,
    }
    (out_dir / MANIFEST_FILENAME).write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return FAISSIndexBundle(index=index, chunk_ids=chunk_ids, manifest=manifest)


def load_faiss_index(index_dir: Path | str = DEFAULT_INDEX_DIR) -> FAISSIndexBundle:
    """Load persisted FAISS index, chunk ID mapping, and manifest from disk."""
    in_dir = Path(index_dir)
    faiss_path = in_dir / FAISS_INDEX_FILENAME
    id_map_path = in_dir / ID_MAP_FILENAME
    manifest_path = in_dir / MANIFEST_FILENAME
    if not (faiss_path.is_file() and id_map_path.is_file() and manifest_path.is_file()):
        raise FileNotFoundError(f"Incomplete FAISS index artifacts in {in_dir}")

    index = faiss.deserialize_index(np.frombuffer(faiss_path.read_bytes(), dtype=np.uint8))
    chunk_ids = tuple(json.loads(id_map_path.read_text(encoding="utf-8")))
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if index.ntotal != len(chunk_ids):
        raise ValueError(f"FAISS index vector count ({index.ntotal}) != chunk_id_map length ({len(chunk_ids)}).")
    return FAISSIndexBundle(index=index, chunk_ids=chunk_ids, manifest=manifest)


# ---------------------------------------------------------------------------
# 5. CLI Entry Point (python -m backend.ingest)
# ---------------------------------------------------------------------------


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="TV1 Offline Data Ingestion & FAISS Index Builder")
    parser.add_argument("--markdown-dir", type=Path, default=DEFAULT_MARKDOWN_DIR)
    parser.add_argument("--chunks-path", type=Path, default=DEFAULT_CHUNKS_PATH)
    parser.add_argument("--syllabus-path", type=Path, default=DEFAULT_SYLLABUS_PATH)
    parser.add_argument("--assets-dir", type=Path, default=DEFAULT_ASSETS_DIR)
    parser.add_argument("--index-dir", type=Path, default=DEFAULT_INDEX_DIR)
    parser.add_argument("--build-chunks", action="store_true", help="Compile cleaned Markdown into chunks.jsonl")
    parser.add_argument("--validate", action="store_true", help="Validate chunks, syllabus, assets, and scope rules")
    parser.add_argument("--build-index", action="store_true", help="Build FAISS index and manifest")
    parser.add_argument("--all", action="store_true", help="Run build-chunks, validate, and build-index")
    args = parser.parse_args(list(argv) if argv is not None else None)

    run_all = args.all or not (args.build_chunks or args.validate or args.build_index)

    if run_all or args.build_chunks:
        built = build_chunks_from_markdown(
            args.markdown_dir,
            args.chunks_path,
            syllabus_path=args.syllabus_path,
        )
        print(f"[ingest] Built {len(built)} chunks -> {args.chunks_path}")

    syllabus = load_syllabus(args.syllabus_path)
    chunks = load_chunks(args.chunks_path)

    if run_all or args.validate:
        errors = validate_corpus(chunks, syllabus, assets_dir=args.assets_dir, require_full_16_lessons=True)
        if errors:
            for err in errors:
                print(f"[ingest][ERROR] {err}")
            return 1
        print(f"[ingest] Validated {len(chunks)} chunks across {len(syllabus)} lessons/reviews: 0 errors.")

    if run_all or args.build_index:
        ds_hash = compute_dataset_hash(args.chunks_path, args.syllabus_path)
        bundle = build_faiss_index(
            chunks,
            syllabus=syllabus,
            index_dir=args.index_dir,
            dataset_hash=ds_hash,
        )
        print(
            f"[ingest] Built FAISS index ({bundle.manifest['chunk_count']} vectors, "
            f"dim={bundle.manifest['dimension']}, sha256={ds_hash[:12]}...) -> {args.index_dir}"
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
