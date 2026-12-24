"""Lesson-scoped two-tier retrieval, metadata pre-filtering, and RAG metrics (TV1)."""

from __future__ import annotations

import argparse
import json
import logging
import math
import os
import re
import time
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock
from typing import Any

import faiss
import numpy as np

from .ingest import (
    DEFAULT_CHUNKS_PATH,
    DEFAULT_DATA_DIR,
    DEFAULT_INDEX_DIR,
    DEFAULT_SYLLABUS_PATH,
    DeterministicTextEmbedder,
    FAISSIndexBundle,
    OpenAICompatibleEmbedder,
    TextEmbedder,
    _read_env_value,
    build_faiss_index,
    compute_dataset_hash,
    create_default_embedder,
    format_chunk_for_embedding,
    load_chunks,
    load_faiss_index,
    load_syllabus,
    normalize_vietnamese_tokens,
)
from .schemas import BlockType, ClassroomProfile, LessonSyllabus, RetrievedContext, TextbookChunk

logger = logging.getLogger(__name__)

# Decided by the Week 3 Pilot Decision Gate (overridable via ENABLE_HYBRID_RRF env var).
DEFAULT_ENABLE_HYBRID_RRF: bool = True
DEFAULT_TEST_CASES_PATH: Path = DEFAULT_DATA_DIR / "test_cases.jsonl"

TIER1_BLOCK_PRIORITY: dict[BlockType, int] = {
    "definition": 0,
    "theorem": 1,
    "worked_example": 2,
    "activity": 3,
    "table": 4,
    "figure": 4,
    "exercise": 5,
    "review_note": 5,
}


def is_review_lesson_id(lesson_id: str) -> bool:
    """Return True if a lesson_id denotes a chapter review / practice synthesis section."""
    upper = lesson_id.upper()
    return upper.startswith("C") or upper.endswith("_REV") or "REV" in upper


def estimate_tokens(text: str) -> int:
    """Deterministic token estimator tuned for Vietnamese prose mixed with LaTeX formulas."""
    stripped = text.strip()
    if not stripped:
        return 0
    char_based = math.ceil(len(stripped) / 3.6)
    word_based = int(len(re.findall(r"\S+", stripped)) * 1.35)
    return max(1, char_based, word_based)


def estimate_chunks_tokens(chunks: Sequence[TextbookChunk]) -> int:
    """Sum estimated tokens across a sequence of textbook chunks."""
    return sum(estimate_tokens(chunk.content_md) for chunk in chunks)


def _ordered_syllabus_ids(
    syllabus: Mapping[str, LessonSyllabus],
    teaching_order: Sequence[str] | None = None,
) -> list[str]:
    if teaching_order is not None:
        ordered: list[str] = []
        seen: set[str] = set()
        for lid in teaching_order:
            if lid in syllabus and lid not in seen:
                ordered.append(lid)
                seen.add(lid)
        return ordered

    indexed = list(enumerate(syllabus.items()))
    indexed.sort(key=lambda item: (item[1][1].lesson_order, is_review_lesson_id(item[1][0]), item[0]))
    return [item[1][0] for item in indexed]


def _extract_teacher_declared_prior_lessons(
    profile: ClassroomProfile | None,
    syllabus: Mapping[str, LessonSyllabus],
    taught_so_far: Sequence[str],
) -> set[str]:
    """Match teacher-declared learning gaps to already-taught lessons only (never future lessons)."""
    if profile is None or not profile.effective_learning_gaps:
        return set()

    gap_text = " ".join(profile.effective_learning_gaps).lower()
    gap_tokens = set(normalize_vietnamese_tokens(gap_text))
    matched: set[str] = set()

    for lid in taught_so_far:
        entry = syllabus[lid]
        if lid.lower() in gap_text:
            matched.add(lid)
            continue
        num_match = re.fullmatch(r"B0*(\d+)", lid.upper())
        if num_match and re.search(rf"\bbài\s*0*{num_match.group(1)}\b", gap_text):
            matched.add(lid)
            continue
        title_tokens = {tok for tok in normalize_vietnamese_tokens(entry.title) if len(tok) > 2}
        if title_tokens and len(title_tokens & gap_tokens) >= max(2, math.ceil(len(title_tokens) * 0.6)):
            matched.add(lid)

    return matched


# ---------------------------------------------------------------------------
# 1. Step 0 Locked Bridge Functions (DO NOT alter parameter signatures)
# ---------------------------------------------------------------------------


def resolve_allowed_lessons(
    syllabus: Mapping[str, LessonSyllabus],
    lesson_id: str,
    teaching_order: Sequence[str] | None = None,
) -> list[str]:
    """Return lesson IDs allowed for background retrieval without leaking future lessons."""
    if lesson_id not in syllabus:
        raise KeyError(f"Unknown lesson_id '{lesson_id}' in syllabus.")

    ordered = _ordered_syllabus_ids(syllabus, teaching_order)
    if lesson_id not in ordered:
        raise ValueError(f"Lesson '{lesson_id}' is missing from the provided teaching_order.")

    cutoff = ordered.index(lesson_id)
    taught_so_far = ordered[: cutoff + 1]
    taught_set = set(taught_so_far)

    target = syllabus[lesson_id]
    allowed_set: set[str] = {lesson_id}

    # Direct prerequisites strictly restricted to lessons already taught
    for prereq_id in target.prerequisite_lessons:
        if prereq_id in taught_set:
            allowed_set.add(prereq_id)

    # Prior lessons within the same chapter already taught (essential for chapter review & intra-chapter flow)
    for prior_id in taught_so_far:
        if syllabus[prior_id].chapter == target.chapter:
            allowed_set.add(prior_id)

    return [lid for lid in taught_so_far if lid in allowed_set]


# ---------------------------------------------------------------------------
# 2. BM25 + RRF Hybrid Fallback (P2 conditional upgrade)
# ---------------------------------------------------------------------------


def _bm25_scores(
    query: str,
    candidates: Sequence[TextbookChunk],
    *,
    syllabus: Mapping[str, LessonSyllabus] | None = None,
    precomputed_doc_stats: Mapping[str, tuple[dict[str, int], int]] | None = None,
    k1: float = 1.5,
    b: float = 0.75,
) -> list[float]:
    if not candidates:
        return []
    query_terms = normalize_vietnamese_tokens(query)
    if not query_terms:
        return [0.0] * len(candidates)

    if precomputed_doc_stats is not None:
        doc_tf_maps = [precomputed_doc_stats[c.chunk_id][0] for c in candidates]
        doc_lens = [precomputed_doc_stats[c.chunk_id][1] for c in candidates]
    else:
        if syllabus is not None:
            doc_texts = [
                format_chunk_for_embedding(
                    chunk,
                    lesson_title=syllabus[chunk.lesson_id].title if chunk.lesson_id in syllabus else "",
                )
                for chunk in candidates
            ]
        else:
            doc_texts = [chunk.content_md for chunk in candidates]
        doc_tf_maps = []
        doc_lens = []
        for text in doc_texts:
            toks = normalize_vietnamese_tokens(text)
            tf_map: dict[str, int] = {}
            for tok in toks:
                tf_map[tok] = tf_map.get(tok, 0) + 1
            doc_tf_maps.append(tf_map)
            doc_lens.append(max(1, len(toks)))

    avg_dl = sum(doc_lens) / len(doc_lens)
    n_docs = len(candidates)

    unique_q_terms = list(dict.fromkeys(query_terms))
    q_weights = {t: query_terms.count(t) for t in unique_q_terms}
    idf_map: dict[str, float] = {}
    for q_term in unique_q_terms:
        doc_freq = sum(1 for tf_map in doc_tf_maps if q_term in tf_map)
        idf_map[q_term] = math.log(1.0 + (n_docs - doc_freq + 0.5) / (doc_freq + 0.5))

    scores: list[float] = []
    for tf_map, dl in zip(doc_tf_maps, doc_lens):
        score = 0.0
        for q_term in unique_q_terms:
            tf = tf_map.get(q_term, 0)
            if tf == 0:
                continue
            denom = tf + k1 * (1.0 - b + b * (dl / avg_dl))
            score += q_weights[q_term] * idf_map[q_term] * (tf * (k1 + 1.0)) / denom
        scores.append(score)
    return scores


def _reciprocal_rank_fusion(
    dense_ranked_ids: Sequence[str],
    lexical_ranked_ids: Sequence[str],
    *,
    rrf_k: int = 60,
) -> list[str]:
    fused: dict[str, float] = {}
    for rank, cid in enumerate(dense_ranked_ids, start=1):
        fused[cid] = fused.get(cid, 0.0) + 1.0 / (rrf_k + rank)
    for rank, cid in enumerate(lexical_ranked_ids, start=1):
        fused[cid] = fused.get(cid, 0.0) + 1.0 / (rrf_k + rank)
    return [cid for cid, _ in sorted(fused.items(), key=lambda item: (-item[1], item[0]))]


# ---------------------------------------------------------------------------
# 3. ScopedRetriever Engine & Version-Keyed Resource Cache
# ---------------------------------------------------------------------------


@dataclass
class _CorpusResources:
    dataset_hash: str
    chunks: tuple[TextbookChunk, ...]
    chunk_by_id: dict[str, TextbookChunk]
    row_by_chunk_id: dict[str, int]
    bm25_doc_stats: dict[str, tuple[dict[str, int], int]]
    syllabus: dict[str, LessonSyllabus]
    embedder: TextEmbedder
    faiss_bundle: FAISSIndexBundle


class ScopedRetriever:
    """Two-tier Structured Scoped RAG engine with metadata pre-filtering and versioned index cache."""

    def __init__(
        self,
        *,
        chunks_path: Path | str = DEFAULT_CHUNKS_PATH,
        syllabus_path: Path | str = DEFAULT_SYLLABUS_PATH,
        index_dir: Path | str | None = DEFAULT_INDEX_DIR,
        embedder: TextEmbedder | None = None,
        top_k_background: int = 4,
        tier1_budget_ratio: float = 0.75,
        enable_hybrid_rrf: bool | None = None,
        teaching_order: Sequence[str] | None = None,
    ) -> None:
        self.chunks_path = Path(chunks_path)
        self.syllabus_path = Path(syllabus_path)
        self.index_dir = Path(index_dir) if index_dir is not None else None
        self._embedder = embedder or create_default_embedder()
        self.top_k_background = max(1, top_k_background)
        self.tier1_budget_ratio = min(0.95, max(0.4, tier1_budget_ratio))
        if enable_hybrid_rrf is not None:
            self.enable_hybrid_rrf = enable_hybrid_rrf
        else:
            raw_hybrid = _read_env_value("ENABLE_HYBRID_RRF", "").lower()
            if raw_hybrid in ("1", "true", "yes"):
                self.enable_hybrid_rrf = True
            elif raw_hybrid in ("0", "false", "no"):
                self.enable_hybrid_rrf = False
            else:
                self.enable_hybrid_rrf = DEFAULT_ENABLE_HYBRID_RRF
        self.teaching_order = tuple(teaching_order) if teaching_order is not None else None

        self._lock = RLock()
        self._cached_resources: _CorpusResources | None = None
        self._query_vec_cache: dict[tuple[str, str, str], np.ndarray] = {}

    def _get_resources(self) -> _CorpusResources:
        current_hash = compute_dataset_hash(self.chunks_path, self.syllabus_path)
        with self._lock:
            if (
                self._cached_resources is not None
                and self._cached_resources.dataset_hash == current_hash
                and self._cached_resources.embedder.model_name == self._embedder.model_name
            ):
                return self._cached_resources

            chunks = tuple(load_chunks(self.chunks_path))
            syllabus = load_syllabus(self.syllabus_path)
            chunk_by_id = {chunk.chunk_id: chunk for chunk in chunks}

            bundle: FAISSIndexBundle | None = None
            persisted_model_mismatch = False
            if self.index_dir is not None:
                try:
                    loaded = load_faiss_index(self.index_dir)
                    same_corpus = (
                        loaded.manifest.get("dataset_hash") == current_hash
                        and loaded.chunk_ids == tuple(c.chunk_id for c in chunks)
                    )
                    if same_corpus and loaded.manifest.get("embedding_model") == self._embedder.model_name:
                        bundle = loaded
                    elif same_corpus:
                        persisted_model_mismatch = True
                        logger.warning(
                            "Persisted FAISS index uses '%s' while active embedder is '%s'; "
                            "building in-memory index without overwriting disk index. "
                            "Run `python -m backend.ingest --build-index` to persist.",
                            loaded.manifest.get("embedding_model"),
                            self._embedder.model_name,
                        )
                except (FileNotFoundError, ValueError):
                    bundle = None

            if bundle is None:
                if self.index_dir is not None and not persisted_model_mismatch:
                    bundle = build_faiss_index(
                        chunks,
                        syllabus=syllabus,
                        index_dir=self.index_dir,
                        embedder=self._embedder,
                        dataset_hash=current_hash,
                    )
                else:
                    # Pure in-memory FAISS index (ephemeral tests or preserving a persisted index of another model)
                    vectors = np.ascontiguousarray(
                        self._embedder.encode(
                            [
                                format_chunk_for_embedding(
                                    c,
                                    lesson_title=syllabus[c.lesson_id].title if c.lesson_id in syllabus else "",
                                )
                                for c in chunks
                            ]
                        ),
                        dtype=np.float32,
                    )
                    mem_index = faiss.IndexFlatIP(int(vectors.shape[1]))
                    mem_index.add(vectors)
                    bundle = FAISSIndexBundle(
                        index=mem_index,
                        chunk_ids=tuple(c.chunk_id for c in chunks),
                        manifest={
                            "dataset_hash": current_hash,
                            "embedding_model": self._embedder.model_name,
                            "dimension": int(vectors.shape[1]),
                            "chunk_count": len(chunks),
                        },
                    )

            row_by_chunk_id = {cid: idx for idx, cid in enumerate(bundle.chunk_ids)}
            bm25_doc_stats: dict[str, tuple[dict[str, int], int]] = {}
            for chunk in chunks:
                doc_text = format_chunk_for_embedding(
                    chunk,
                    lesson_title=syllabus[chunk.lesson_id].title if chunk.lesson_id in syllabus else "",
                )
                toks = normalize_vietnamese_tokens(doc_text)
                tf_map: dict[str, int] = {}
                for tok in toks:
                    tf_map[tok] = tf_map.get(tok, 0) + 1
                bm25_doc_stats[chunk.chunk_id] = (tf_map, max(1, len(toks)))

            self._query_vec_cache.clear()
            self._cached_resources = _CorpusResources(
                dataset_hash=current_hash,
                chunks=chunks,
                chunk_by_id=chunk_by_id,
                row_by_chunk_id=row_by_chunk_id,
                bm25_doc_stats=bm25_doc_stats,
                syllabus=syllabus,
                embedder=self._embedder,
                faiss_bundle=bundle,
            )
            return self._cached_resources

    @property
    def dataset_hash(self) -> str:
        return self._get_resources().dataset_hash

    def _encode_query(self, res: _CorpusResources, query: str) -> np.ndarray:
        cache_key = (res.dataset_hash, res.embedder.model_name, query)
        with self._lock:
            cached = self._query_vec_cache.get(cache_key)
            if cached is not None:
                return cached
        vec = np.ascontiguousarray(res.embedder.encode([query]), dtype=np.float32)
        with self._lock:
            if len(self._query_vec_cache) >= 256:
                self._query_vec_cache.clear()
            self._query_vec_cache[cache_key] = vec
        return vec

    def search_chunks(
        self,
        query: str,
        *,
        allowed_lesson_ids: Sequence[str] | None = None,
        exclude_lesson_ids: Sequence[str] | None = None,
        top_k: int = 5,
    ) -> list[TextbookChunk]:
        """Metadata-prefiltered dense FAISS search (with optional P2 BM25+RRF fusion)."""
        res = self._get_resources()
        allowed_set = set(allowed_lesson_ids) if allowed_lesson_ids is not None else None
        excluded_set = set(exclude_lesson_ids) if exclude_lesson_ids is not None else set()

        candidates = [
            chunk
            for chunk in res.chunks
            if (allowed_set is None or chunk.lesson_id in allowed_set) and chunk.lesson_id not in excluded_set
        ]
        if not candidates or top_k <= 0:
            return []

        if not query.strip():
            return list(candidates[:top_k])

        q_vec = self._encode_query(res, query)
        candidate_rows = np.asarray([res.row_by_chunk_id[c.chunk_id] for c in candidates], dtype=np.int64)

        # Pre-filter strictly BEFORE ranking using FAISS IDSelectorBatch
        selector = faiss.IDSelectorBatch(candidate_rows)
        params = faiss.SearchParameters(sel=selector)
        search_k = min(len(candidates), max(top_k * 3, top_k))
        scores, indices = res.faiss_bundle.index.search(q_vec, search_k, params=params)

        allowed_row_set = set(int(r) for r in candidate_rows)
        dense_ranked_ids: list[str] = []
        for idx_val, score_val in zip(indices[0], scores[0]):
            row_int = int(idx_val)
            if row_int < 0 or row_int not in allowed_row_set or score_val <= -1e8:
                continue
            dense_ranked_ids.append(res.faiss_bundle.chunk_ids[row_int])

        if self.enable_hybrid_rrf:
            bm25 = _bm25_scores(
                query,
                candidates,
                syllabus=res.syllabus,
                precomputed_doc_stats=res.bm25_doc_stats,
            )
            lexical_pairs = sorted(
                zip((c.chunk_id for c in candidates), bm25),
                key=lambda item: (-item[1], item[0]),
            )
            lexical_ranked_ids = [cid for cid, sc in lexical_pairs if sc > 0]
            final_ids = _reciprocal_rank_fusion(dense_ranked_ids, lexical_ranked_ids)
        else:
            final_ids = dense_ranked_ids

        # Deduplicate while preserving rank order
        selected: list[TextbookChunk] = []
        seen_ids: set[str] = set()
        seen_text_hashes: set[str] = set()
        for cid in final_ids:
            if cid in seen_ids:
                continue
            chunk = res.chunk_by_id[cid]
            norm_key = re.sub(r"\s+", " ", chunk.content_md.strip().lower())
            if norm_key in seen_text_hashes:
                continue
            seen_ids.add(cid)
            seen_text_hashes.add(norm_key)
            selected.append(chunk)
            if len(selected) >= top_k:
                break
        return selected

    def _pack_tier1_chunks(
        self,
        lesson_chunks: Sequence[TextbookChunk],
        budget: int,
    ) -> tuple[list[TextbookChunk], bool, str]:
        """Pack current-lesson chunks prioritizing definitions/theorems/worked_examples without splitting linked examples."""
        total_tokens = estimate_chunks_tokens(lesson_chunks)
        if total_tokens <= budget:
            return list(lesson_chunks), False, f"Tầng 1 nạp đủ {len(lesson_chunks)}/{len(lesson_chunks)} mục bài học."

        by_id = {c.chunk_id: c for c in lesson_chunks}
        order_index = {c.chunk_id: idx for idx, c in enumerate(lesson_chunks)}

        # Group linked worked_example chunks into atomic units so examples are never cut mid-solution
        units: list[list[TextbookChunk]] = []
        visited: set[str] = set()
        for chunk in lesson_chunks:
            if chunk.chunk_id in visited:
                continue
            if chunk.block_type == "worked_example" and chunk.linked_chunk_ids:
                group = [chunk]
                visited.add(chunk.chunk_id)
                for linked_id in chunk.linked_chunk_ids:
                    sibling = by_id.get(linked_id)
                    if sibling is not None and sibling.block_type == "worked_example" and sibling.chunk_id not in visited:
                        group.append(sibling)
                        visited.add(sibling.chunk_id)
                group.sort(key=lambda c: order_index[c.chunk_id])
                units.append(group)
            else:
                visited.add(chunk.chunk_id)
                units.append([chunk])

        units.sort(
            key=lambda grp: (
                min(TIER1_BLOCK_PRIORITY.get(c.block_type, 9) for c in grp),
                order_index[grp[0].chunk_id],
            )
        )

        chosen_ids: set[str] = set()
        used_tokens = 0
        for grp in units:
            grp_tokens = estimate_chunks_tokens(grp)
            if used_tokens + grp_tokens <= budget:
                for c in grp:
                    chosen_ids.add(c.chunk_id)
                used_tokens += grp_tokens

        # Guarantee at least the highest-priority single chunk if budget is tiny
        if not chosen_ids and lesson_chunks:
            best = min(lesson_chunks, key=lambda c: (TIER1_BLOCK_PRIORITY.get(c.block_type, 9), order_index[c.chunk_id]))
            chosen_ids.add(best.chunk_id)

        packed = [c for c in lesson_chunks if c.chunk_id in chosen_ids]
        kept_types = sorted({c.block_type for c in packed})
        note = (
            f"Tầng 1 cắt gọn theo token_budget: giữ {len(packed)}/{len(lesson_chunks)} mục "
            f"({', '.join(kept_types)}); lược {len(lesson_chunks) - len(packed)} mục."
        )
        return packed, True, note

    def retrieve(
        self,
        lesson_id: str,
        profile: ClassroomProfile | None = None,
        *,
        token_budget: int = 4000,
    ) -> RetrievedContext:
        if token_budget <= 0:
            raise ValueError("token_budget must be greater than 0.")

        res = self._get_resources()
        if lesson_id not in res.syllabus:
            raise KeyError(f"Unknown lesson_id '{lesson_id}' in syllabus.")

        ordered = _ordered_syllabus_ids(res.syllabus, self.teaching_order)
        cutoff = ordered.index(lesson_id)
        taught_so_far = ordered[: cutoff + 1]

        base_allowed = resolve_allowed_lessons(res.syllabus, lesson_id, self.teaching_order)
        teacher_prior = _extract_teacher_declared_prior_lessons(profile, res.syllabus, taught_so_far)
        allowed_set = set(base_allowed) | teacher_prior
        allowed_lesson_ids = [lid for lid in taught_so_far if lid in allowed_set]

        target_syllabus = res.syllabus[lesson_id]
        lesson_chunks = [c for c in res.chunks if c.lesson_id == lesson_id]

        # Build Tier 2 background query from teacher learning gaps + confirmed prerequisite concepts
        query_parts: list[str] = []
        if profile is not None and profile.effective_learning_gaps:
            query_parts.extend(profile.effective_learning_gaps)
        if target_syllabus.prerequisite_concepts:
            query_parts.extend(target_syllabus.prerequisite_concepts)
        background_query = "; ".join(dict.fromkeys(part.strip() for part in query_parts if part.strip()))

        has_prior_allowed = any(lid != lesson_id for lid in allowed_lesson_ids)
        tier1_cap = (
            max(1, int(token_budget * self.tier1_budget_ratio))
            if (has_prior_allowed and background_query)
            else token_budget
        )

        current_packed, truncated, tier1_note = self._pack_tier1_chunks(lesson_chunks, tier1_cap)
        used_tokens = estimate_chunks_tokens(current_packed)
        remaining_budget = max(0, token_budget - used_tokens)

        background_chunks: list[TextbookChunk] = []
        if has_prior_allowed and background_query and remaining_budget > 0:
            raw_bg = self.search_chunks(
                background_query,
                allowed_lesson_ids=allowed_lesson_ids,
                exclude_lesson_ids=[lesson_id],
                top_k=self.top_k_background,
            )
            tier1_ids = {c.chunk_id for c in current_packed}
            for cand in raw_bg:
                if cand.chunk_id in tier1_ids:
                    continue
                cand_tokens = estimate_tokens(cand.content_md)
                if cand_tokens <= remaining_budget:
                    background_chunks.append(cand)
                    remaining_budget -= cand_tokens

        # If Tier 1 was truncated because of the Tier 2 reserve, reclaim unused Tier 2 tokens for Tier 1
        if truncated and remaining_budget > 0:
            reclaimed_cap = token_budget - estimate_chunks_tokens(background_chunks)
            current_packed, truncated, tier1_note = self._pack_tier1_chunks(lesson_chunks, reclaimed_cap)

        scope_notes = [tier1_note]
        if background_chunks:
            bg_lessons = sorted({c.lesson_id for c in background_chunks})
            scope_notes.append(f"Tầng 2 nạp {len(background_chunks)} mục kiến thức nền từ {', '.join(bg_lessons)}.")

        # Note prerequisite concepts outside the 6 chapters (e.g. THCS) without fabricating textbook chunks
        external_concepts = [
            concept
            for concept in target_syllabus.prerequisite_concepts
            if not target_syllabus.prerequisite_lessons
            or any(kw in concept.lower() for kw in ("thcs", "oxy", "phương trình bậc hai một ẩn", "tập hợp số"))
        ]
        if external_concepts:
            scope_notes.append(
                "Ghi chú kiến thức nền ngoài 6 chương đã xác nhận (không tự tạo chunk SGK): "
                + "; ".join(external_concepts)
                + "."
            )

        return RetrievedContext(
            lesson_id=lesson_id,
            current_lesson_chunks=current_packed,
            background_chunks=background_chunks,
            allowed_lesson_ids=allowed_lesson_ids,
            token_budget=token_budget,
            truncated=truncated,
            scope_note=" ".join(scope_notes),
        )


_DEFAULT_RETRIEVER_LOCK = RLock()
_ACTIVE_RETRIEVER: ScopedRetriever | None = None


def get_default_retriever() -> ScopedRetriever:
    """Return the active module-level ScopedRetriever instance."""
    global _ACTIVE_RETRIEVER
    with _DEFAULT_RETRIEVER_LOCK:
        if _ACTIVE_RETRIEVER is None:
            _ACTIVE_RETRIEVER = ScopedRetriever()
        return _ACTIVE_RETRIEVER


def configure_default_retriever(retriever: ScopedRetriever | None) -> None:
    """Override or reset the module-level ScopedRetriever (for tests and CLI integration)."""
    global _ACTIVE_RETRIEVER
    with _DEFAULT_RETRIEVER_LOCK:
        _ACTIVE_RETRIEVER = retriever


@contextmanager
def retriever_override(retriever: ScopedRetriever) -> Iterator[ScopedRetriever]:
    """Temporarily install a custom ScopedRetriever while preserving exact Step 0 function signatures."""
    global _ACTIVE_RETRIEVER
    with _DEFAULT_RETRIEVER_LOCK:
        previous = _ACTIVE_RETRIEVER
        _ACTIVE_RETRIEVER = retriever
    try:
        yield retriever
    finally:
        with _DEFAULT_RETRIEVER_LOCK:
            _ACTIVE_RETRIEVER = previous


def retrieve_context(
    lesson_id: str,
    profile: ClassroomProfile | None = None,
    *,
    token_budget: int = 4000,
) -> RetrievedContext:
    """Retrieve two-tier scoped textbook context (full lesson + background dense search)."""
    return get_default_retriever().retrieve(lesson_id, profile, token_budget=token_budget)


def full_scope_context(
    lesson_id: str,
    profile: ClassroomProfile | None = None,
    *,
    syllabus: Mapping[str, LessonSyllabus],
    chunks: Sequence[TextbookChunk],
    teaching_order: Sequence[str] | None = None,
) -> RetrievedContext:
    """Return every chunk a lesson may cite, without searching or calling an embedding model.

    Validators use this when the question is "is this citation legitimate?" rather than "was this chunk
    retrieved?": after a manual edit, and to judge all benchmark baselines against the same sources.
    """
    allowed = set(resolve_allowed_lessons(syllabus, lesson_id, teaching_order))
    ordered = _ordered_syllabus_ids(syllabus, teaching_order)
    taught_so_far = ordered[: ordered.index(lesson_id) + 1]
    allowed |= _extract_teacher_declared_prior_lessons(profile, syllabus, taught_so_far)
    return RetrievedContext(
        lesson_id=lesson_id,
        current_lesson_chunks=[chunk for chunk in chunks if chunk.lesson_id == lesson_id],
        background_chunks=[
            chunk for chunk in chunks if chunk.lesson_id in allowed and chunk.lesson_id != lesson_id
        ],
        allowed_lesson_ids=[lid for lid in taught_so_far if lid in allowed],
        scope_note="Toàn bộ nguồn SGK được phép trích cho bài học.",
    )


# ---------------------------------------------------------------------------
# 4. Quantitative RAG Evaluation, Smoke Audit, Pilot Ablation & Decision Gate
# ---------------------------------------------------------------------------


def _percentile(values: Sequence[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    rank = (pct / 100.0) * (len(ordered) - 1)
    lo = int(math.floor(rank))
    hi = int(math.ceil(rank))
    if lo == hi:
        return ordered[lo]
    frac = rank - lo
    return ordered[lo] * (1.0 - frac) + ordered[hi] * frac


@dataclass(frozen=True)
class RetrievalEvalCase:
    query: str
    gold_chunk_ids: tuple[str, ...] = ()
    lesson_id: str | None = None
    gold_lesson_ids: tuple[str, ...] = ()
    case_id: str = ""
    exclude_current_lesson: bool = False


@dataclass(frozen=True)
class RetrievalEvalReport:
    case_count: int
    k: int
    recall_at_k: float
    scope_leakage_rate: float
    recall_at_1: float = 0.0
    recall_at_3: float = 0.0
    recall_at_5: float = 0.0
    mrr: float = 0.0
    hit_rate_at_k: float = 0.0
    latency_p50_ms: float = 0.0
    latency_p95_ms: float = 0.0
    missed_queries: tuple[str, ...] = ()


def _score_case_at_m(
    hits: Sequence[TextbookChunk],
    case: RetrievalEvalCase,
    m: int,
) -> float:
    top_m = hits[:m]
    if case.gold_chunk_ids:
        gold_set = set(case.gold_chunk_ids)
        hit_ids = {c.chunk_id for c in top_m}
        return len(hit_ids & gold_set) / len(gold_set)
    if case.gold_lesson_ids:
        gold_lessons = set(case.gold_lesson_ids)
        return 1.0 if any(c.lesson_id in gold_lessons for c in top_m) else 0.0
    return 1.0


def _first_match_rank(hits: Sequence[TextbookChunk], case: RetrievalEvalCase) -> int | None:
    if case.gold_chunk_ids:
        gold_set = set(case.gold_chunk_ids)
        for rank, chunk in enumerate(hits, start=1):
            if chunk.chunk_id in gold_set:
                return rank
        return None
    if case.gold_lesson_ids:
        gold_lessons = set(case.gold_lesson_ids)
        for rank, chunk in enumerate(hits, start=1):
            if chunk.lesson_id in gold_lessons:
                return rank
        return None
    return 1


def evaluate_retrieval(
    cases: Sequence[RetrievalEvalCase],
    *,
    retriever: ScopedRetriever | None = None,
    k: int = 5,
) -> RetrievalEvalReport:
    """Measure Recall@1/3/5, MRR, Hit@k, latency p50/p95, and Scope Leakage Rate."""
    if not cases:
        return RetrievalEvalReport(case_count=0, k=k, recall_at_k=0.0, scope_leakage_rate=0.0)

    engine = retriever or get_default_retriever()
    res = engine._get_resources()
    search_k = max(k, 5)
    recall_k_sum = 0.0
    recall_1_sum = 0.0
    recall_3_sum = 0.0
    recall_5_sum = 0.0
    mrr_sum = 0.0
    hit_k_sum = 0.0
    leaked_chunks = 0
    total_retrieved_chunks = 0
    latencies_ms: list[float] = []
    missed: list[str] = []

    for case in cases:
        allowed_ids: list[str] | None = None
        if case.lesson_id is not None:
            allowed_ids = resolve_allowed_lessons(res.syllabus, case.lesson_id, engine.teaching_order)
        exclude_ids = [case.lesson_id] if (case.exclude_current_lesson and case.lesson_id is not None) else None

        start_ns = time.perf_counter_ns()
        hits = engine.search_chunks(
            case.query,
            allowed_lesson_ids=allowed_ids,
            exclude_lesson_ids=exclude_ids,
            top_k=search_k,
        )
        elapsed_ms = (time.perf_counter_ns() - start_ns) / 1_000_000.0
        latencies_ms.append(elapsed_ms)

        hits_k = hits[:k]
        r_k = _score_case_at_m(hits, case, k)
        recall_k_sum += r_k
        recall_1_sum += _score_case_at_m(hits, case, 1)
        recall_3_sum += _score_case_at_m(hits, case, 3)
        recall_5_sum += _score_case_at_m(hits, case, 5)

        first_rank = _first_match_rank(hits_k, case)
        if first_rank is not None:
            mrr_sum += 1.0 / first_rank
            hit_k_sum += 1.0
        else:
            label = f"{case.case_id}: {case.query}" if case.case_id else case.query
            missed.append(label)

        if allowed_ids is not None:
            allowed_set = set(allowed_ids)
            total_retrieved_chunks += len(hits_k)
            leaked_chunks += sum(
                1
                for c in hits_k
                if c.lesson_id not in allowed_set or (exclude_ids is not None and c.lesson_id in exclude_ids)
            )

    n = len(cases)
    leakage_rate = (leaked_chunks / total_retrieved_chunks) if total_retrieved_chunks > 0 else 0.0
    return RetrievalEvalReport(
        case_count=n,
        k=k,
        recall_at_k=recall_k_sum / n,
        scope_leakage_rate=leakage_rate,
        recall_at_1=recall_1_sum / n,
        recall_at_3=recall_3_sum / n,
        recall_at_5=recall_5_sum / n,
        mrr=mrr_sum / n,
        hit_rate_at_k=hit_k_sum / n,
        latency_p50_ms=_percentile(latencies_ms, 50.0),
        latency_p95_ms=_percentile(latencies_ms, 95.0),
        missed_queries=tuple(missed),
    )


# ---------------------------------------------------------------------------
# 5. Week 3 Smoke Audit, 4-Suite Pilot Ablation, Decision Gate & CLI
# ---------------------------------------------------------------------------


GOLD_24_RETRIEVAL_CASES: tuple[RetrievalEvalCase, ...] = (
    # Chapter I (TV1)
    RetrievalEvalCase("Mệnh đề kéo theo P => Q sai trong trường hợp nào?", ("T1_B01_THM01",), "B01", case_id="GOLD_CH1_01"),
    RetrievalEvalCase("Phủ định của mệnh đề với mọi và tồn tại", ("T1_B01_DEF05",), "B01", case_id="GOLD_CH1_02"),
    RetrievalEvalCase("Định nghĩa phép giao, phép hợp, phép hiệu và phần bù hai tập hợp", ("T1_B02_DEF02",), "B02", case_id="GOLD_CH1_03"),
    RetrievalEvalCase("Công thức tính số phần tử của hợp hai tập hợp hữu hạn", ("T1_B02_THM01",), "B02", case_id="GOLD_CH1_04"),
    # Chapter II
    RetrievalEvalCase("Dạng tổng quát của bất phương trình bậc nhất hai ẩn", ("T1_B03_DEF01",), "B03", case_id="GOLD_CH2_01"),
    RetrievalEvalCase("Quy tắc biểu diễn miền nghiệm của bất phương trình ax + by <= c", ("T1_B03_THM01",), "B03", case_id="GOLD_CH2_02"),
    RetrievalEvalCase("Miền nghiệm của hệ bất phương trình bậc nhất hai ẩn", ("T1_B04_DEF01",), "B04", case_id="GOLD_CH2_03"),
    RetrievalEvalCase("Giá trị lớn nhất biểu thức F(x, y) = px + qy trên miền đa giác", ("T1_B04_THM01",), "B04", case_id="GOLD_CH2_04"),
    # Chapter V (Statistics)
    RetrievalEvalCase("Sai số tuyệt đối, độ chính xác và sai số tương đối của số gần đúng", ("T1_B12_DEF01",), "B12", case_id="GOLD_CH5_01"),
    RetrievalEvalCase("Quy tắc quy tròn số gần đúng theo độ chính xác d", ("T1_B12_THM01",), "B12", case_id="GOLD_CH5_02"),
    RetrievalEvalCase("Cách xác định tứ phân vị Q1 Q2 Q3 của mẫu số liệu", ("T1_B13_DEF02",), "B13", case_id="GOLD_CH5_03"),
    RetrievalEvalCase("Công thức tính phương sai, độ lệch chuẩn và giá trị ngoại lệ", ("T1_B14_DEF01",), "B14", case_id="GOLD_CH5_04"),
    # Chapter VI
    RetrievalEvalCase("Tập xác định, hàm số đồng biến và nghịch biến trên khoảng", ("T2_B15_THM01",), "B15", case_id="GOLD_CH6_01"),
    RetrievalEvalCase("Tọa độ đỉnh và trục đối xứng của đồ thị hàm số bậc hai parabol", ("T2_B16_THM01",), "B16", case_id="GOLD_CH6_02"),
    RetrievalEvalCase("Định lí về dấu của tam thức bậc hai theo biệt thức Delta", ("T2_B17_THM01",), "B17", case_id="GOLD_CH6_03"),
    RetrievalEvalCase("Giải phương trình chứa căn quy về phương trình bậc hai và thử lại nghiệm", ("T2_B18_THM01",), "B18", case_id="GOLD_CH6_04"),
    # Chapter VIII (Combinatorics)
    RetrievalEvalCase("Phát biểu quy tắc cộng và quy tắc nhân", ("T2_B23_DEF01",), "B23", case_id="GOLD_CH8_01"),
    RetrievalEvalCase("Công thức tính số hoán vị và số chỉnh hợp chập k của n", ("T2_B24_DEF01",), "B24", case_id="GOLD_CH8_02"),
    RetrievalEvalCase("Định nghĩa và công thức số tổ hợp chập k của n phần tử", ("T2_B24_DEF02",), "B24", case_id="GOLD_CH8_03"),
    RetrievalEvalCase("Công thức khai triển nhị thức Newton bậc 4 và bậc 5", ("T2_B25_THM01",), "B25", case_id="GOLD_CH8_04"),
    # Chapter IX (Probability)
    RetrievalEvalCase("Không gian mẫu Omega, biến cố và biến cố đối", ("T2_B26_DEF01",), "B26", case_id="GOLD_CH9_01"),
    RetrievalEvalCase("Định nghĩa cổ điển của xác suất P(A) = n(A)/n(Omega)", ("T2_B26_THM01",), "B26", case_id="GOLD_CH9_02"),
    RetrievalEvalCase("Quy trình tính xác suất bằng tổ hợp và sơ đồ hình cây", ("T2_B27_THM01",), "B27", case_id="GOLD_CH9_03"),
    RetrievalEvalCase("Ví dụ lấy ngẫu nhiên bi đỏ bi xanh dùng biến cố đối ít nhất một", ("T2_B27_EX01",), "B27", case_id="GOLD_CH9_04"),
)

# 18 LaTeX/formula-heavy queries spanning all 6 supported chapters
FORMULA_TERMINOLOGY_18_CASES: tuple[RetrievalEvalCase, ...] = (
    # Chapter I
    RetrievalEvalCase(r"$P \Rightarrow Q$", ("T1_B01_THM01",), case_id="FORM_CH1_01"),
    RetrievalEvalCase(r"$\forall x \in \mathbb{R}$ và $\exists x$", ("T1_B01_DEF05",), case_id="FORM_CH1_02"),
    RetrievalEvalCase(r"$n(A \cup B) = n(A) + n(B) - n(A \cap B)$", ("T1_B02_THM01",), case_id="FORM_CH1_03"),
    # Chapter II
    RetrievalEvalCase(r"$ax + by \le c$ nửa mặt phẳng bờ đường thẳng", ("T1_B03_THM01",), case_id="FORM_CH2_01"),
    RetrievalEvalCase(r"$F(x; y) = ax + by$ đạt giá trị lớn nhất tại đỉnh đa giác", ("T1_B04_THM01",), case_id="FORM_CH2_02"),
    RetrievalEvalCase(r"$\overline{P}$ phủ định mệnh đề", ("T1_B01_DEF03",), case_id="FORM_CH1_04"),
    # Chapter V
    RetrievalEvalCase(r"$\Delta_a = |a - \bar{a}|$ sai số tuyệt đối", ("T1_B12_DEF01",), case_id="FORM_CH5_01"),
    RetrievalEvalCase(r"$Q_1, Q_2, Q_3$ tứ phân vị", ("T1_B13_DEF02",), case_id="FORM_CH5_02"),
    RetrievalEvalCase(r"$Q_3 + 1,5 \Delta_Q$ số liệu bất thường biểu đồ hộp", ("T1_B14_THM01",), case_id="FORM_CH5_03"),
    # Chapter VI
    RetrievalEvalCase(r"$I(-b/(2a); -\Delta/(4a))$ trục đối xứng $x = -b/(2a)$", ("T2_B16_THM01",), case_id="FORM_CH6_01"),
    RetrievalEvalCase(r"$\Delta < 0$ dấu tam thức bậc hai $f(x) = ax^2 + bx + c$", ("T2_B17_THM01",), case_id="FORM_CH6_02"),
    RetrievalEvalCase(r"$\sqrt{P(x)} = L(x)$ bình phương thử lại nghiệm", ("T2_B18_THM02",), case_id="FORM_CH6_03"),
    # Chapter VIII
    RetrievalEvalCase(r"$P_n = n!$ hoán vị và chỉnh hợp $A_n^k$", ("T2_B24_DEF01",), case_id="FORM_CH8_01"),
    RetrievalEvalCase(r"$C_n^k$ tổ hợp không phân biệt thứ tự", ("T2_B24_DEF02",), case_id="FORM_CH8_02"),
    RetrievalEvalCase(r"$(a + b)^4 = C_4^0 a^4 + C_4^1 a^3 b$", ("T2_B25_THM01",), case_id="FORM_CH8_03"),
    # Chapter IX
    RetrievalEvalCase(r"$\Omega$ không gian mẫu phép thử ngẫu nhiên", ("T2_B26_DEF01",), case_id="FORM_CH9_01"),
    RetrievalEvalCase(r"$P(A) = n(A)/n(\Omega)$ xác suất cổ điển", ("T2_B26_THM01",), case_id="FORM_CH9_02"),
    RetrievalEvalCase(r"biến cố đối $P(\overline{A}) = 1 - P(A)$ lấy bi đỏ bi xanh", ("T2_B27_EX01",), case_id="FORM_CH9_03"),
)

# 18 Tier-2 background retrieval queries across lessons with prerequisites (including Pilot B12, B16)
TIER2_LEARNING_GAP_18_CASES: tuple[RetrievalEvalCase, ...] = (
    RetrievalEvalCase("Mệnh đề chứa biến và kí hiệu logic phủ định", lesson_id="B02", gold_lesson_ids=("B01",), case_id="T2_B02_01", exclude_current_lesson=True),
    RetrievalEvalCase("Mệnh đề kéo theo P => Q và điều kiện cần đủ", lesson_id="C01_REV", gold_lesson_ids=("B01",), case_id="T2_C01_01", exclude_current_lesson=True),
    RetrievalEvalCase("Phép giao hợp hiệu khoảng đoạn trên trục số", lesson_id="C01_REV", gold_lesson_ids=("B02",), case_id="T2_C01_02", exclude_current_lesson=True),
    RetrievalEvalCase("Khoảng đoạn trên trục số và kí hiệu tập con R", lesson_id="B03", gold_lesson_ids=("B02",), case_id="T2_B03_01", exclude_current_lesson=True),
    RetrievalEvalCase("Biểu diễn miền nghiệm của bất phương trình ax + by <= c", lesson_id="B04", gold_lesson_ids=("B03",), case_id="T2_B04_01", exclude_current_lesson=True),
    RetrievalEvalCase("Giá trị lớn nhất biểu thức F(x; y) trên miền đa giác", lesson_id="C02_REV", gold_lesson_ids=("B04",), case_id="T2_C02_01", exclude_current_lesson=True),
    RetrievalEvalCase("Các tập con của R khoảng đoạn trên trục số", lesson_id="B12", gold_lesson_ids=("B02",), case_id="T2_B12_01", exclude_current_lesson=True),
    RetrievalEvalCase("Quy tắc quy tròn số gần đúng và sai số tuyệt đối", lesson_id="B13", gold_lesson_ids=("B12",), case_id="T2_B13_01", exclude_current_lesson=True),
    RetrievalEvalCase("Số trung bình trung vị và tứ phân vị Q1 Q2 Q3", lesson_id="B14", gold_lesson_ids=("B13",), case_id="T2_B14_01", exclude_current_lesson=True),
    RetrievalEvalCase("Biểu đồ hộp và phát hiện số liệu bất thường", lesson_id="C05_REV", gold_lesson_ids=("B14",), case_id="T2_C05_01", exclude_current_lesson=True),
    RetrievalEvalCase("Tập hợp điểm và khoảng đoạn tập xác định trên R", lesson_id="B15", gold_lesson_ids=("B02",), case_id="T2_B15_01", exclude_current_lesson=True),
    RetrievalEvalCase("Hàm số đồng biến nghịch biến trên khoảng từ đồ thị", lesson_id="B16", gold_lesson_ids=("B15",), case_id="T2_B16_01", exclude_current_lesson=True),
    RetrievalEvalCase("Tọa độ đỉnh và trục đối xứng của parabol", lesson_id="B17", gold_lesson_ids=("B16",), case_id="T2_B17_01", exclude_current_lesson=True),
    RetrievalEvalCase("Định lí về dấu của tam thức bậc hai theo biệt thức Delta", lesson_id="B18", gold_lesson_ids=("B17",), case_id="T2_B18_01", exclude_current_lesson=True),
    RetrievalEvalCase("Quy tắc cộng và quy tắc nhân sơ đồ hình cây", lesson_id="B24", gold_lesson_ids=("B23",), case_id="T2_B24_01", exclude_current_lesson=True),
    RetrievalEvalCase("Công thức hoán vị chỉnh hợp và tổ hợp C_n^k", lesson_id="B25", gold_lesson_ids=("B24",), case_id="T2_B25_01", exclude_current_lesson=True),
    RetrievalEvalCase("Tổ hợp chập k của n phần tử không phân biệt thứ tự", lesson_id="B26", gold_lesson_ids=("B24",), case_id="T2_B26_01", exclude_current_lesson=True),
    RetrievalEvalCase("Định nghĩa cổ điển của xác suất P(A) = n(A)/n(Omega)", lesson_id="B27", gold_lesson_ids=("B26",), case_id="T2_B27_01", exclude_current_lesson=True),
)


def _load_test_cases_jsonl(test_cases_path: Path | str = DEFAULT_TEST_CASES_PATH) -> dict[str, list[dict[str, Any]]]:
    grouped: dict[str, list[dict[str, Any]]] = {
        "profiles": [],
        "qa": [],
    }
    path = Path(test_cases_path)
    if not path.is_file():
        return grouped
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line:
            continue
        row = json.loads(line)
        ctype = row.get("case_type")
        if ctype == "classroom_profile":
            grouped["profiles"].append(row)
        elif ctype == "qa":
            grouped["qa"].append(row)
    return grouped


def load_benchmark_profiles(
    test_cases_path: Path | str = DEFAULT_TEST_CASES_PATH,
) -> dict[str, ClassroomProfile]:
    """Load the 6 standardized classroom profiles (A, B, C, A_90, B_90, C_90) from test_cases.jsonl."""
    grouped = _load_test_cases_jsonl(test_cases_path)
    profiles: dict[str, ClassroomProfile] = {}
    for row in grouped["profiles"]:
        pid = str(row["profile_id"])
        profiles[pid] = ClassroomProfile.model_validate(row["profile"])
    return profiles


def build_week3_retrieval_suites(
    test_cases_path: Path | str = DEFAULT_TEST_CASES_PATH,
) -> dict[str, tuple[RetrievalEvalCase, ...]]:
    """Build the 6 named suites covering all 4 Week 3 Pilot evaluation categories."""
    grouped = _load_test_cases_jsonl(test_cases_path)
    qa_in_scope = [row for row in grouped["qa"] if row.get("qa_type") == "in_scope"]

    qa_scoped_cases = tuple(
        RetrievalEvalCase(
            query=str(row["question"]),
            lesson_id=row.get("scoped_lesson_id") or row.get("lesson_id"),
            gold_lesson_ids=tuple(row.get("expected_source_lesson_ids") or ()),
            case_id=str(row["case_id"]),
        )
        for row in qa_in_scope
    )
    qa_global_cases = tuple(
        RetrievalEvalCase(
            query=str(row["question"]),
            lesson_id=None,
            gold_lesson_ids=tuple(row.get("expected_source_lesson_ids") or ()),
            case_id=str(row["case_id"]),
        )
        for row in qa_in_scope
    )
    gold_global_cases = tuple(
        RetrievalEvalCase(
            query=case.query,
            gold_chunk_ids=case.gold_chunk_ids,
            lesson_id=None,
            case_id=case.case_id,
        )
        for case in GOLD_24_RETRIEVAL_CASES
    )

    return {
        "gold_24_scoped": GOLD_24_RETRIEVAL_CASES,
        "gold_24_global": gold_global_cases,
        "qa_24_in_scope_scoped": qa_scoped_cases,
        "qa_24_in_scope_global": qa_global_cases,
        "formula_terminology_global": FORMULA_TERMINOLOGY_18_CASES,
        "tier2_learning_gaps": TIER2_LEARNING_GAP_18_CASES,
    }


@dataclass(frozen=True)
class SmokeRetrievalRow:
    lesson_id: str
    profile_id: str
    current_count: int
    background_count: int
    total_tokens: int
    token_budget: int
    truncated: bool
    scope_leaked_chunks: int
    duplicate_ids: int
    has_prereq_hit: bool
    latency_ms: float


@dataclass(frozen=True)
class SmokeRetrievalSummary:
    lesson_count: int
    profile_count: int
    total_runs: int
    total_leaked_chunks: int
    total_duplicates: int
    over_budget_runs: int
    empty_current_runs: int
    prereq_runs_checked: int
    prereq_hits: int
    tight_budget_failures: int
    latency_p50_ms: float
    latency_p95_ms: float
    rows: tuple[SmokeRetrievalRow, ...]


def run_smoke_retrieval_audit(
    retriever: ScopedRetriever | None = None,
    profiles: Mapping[str, ClassroomProfile] | None = None,
    *,
    token_budget: int = 4000,
    tight_budgets: Sequence[int] = (220, 500),
    test_cases_path: Path | str = DEFAULT_TEST_CASES_PATH,
) -> SmokeRetrievalSummary:
    """Run full 22-entry x N-profile smoke retrieval and tight-budget stress audit."""
    engine = retriever or get_default_retriever()
    res = engine._get_resources()
    active_profiles = dict(profiles) if profiles is not None else load_benchmark_profiles(test_cases_path)

    rows: list[SmokeRetrievalRow] = []
    latencies: list[float] = []
    total_leaked = 0
    total_dups = 0
    over_budget = 0
    empty_current = 0
    prereq_checked = 0
    prereq_hits = 0

    for lesson_id, entry in res.syllabus.items():
        for profile_id, profile in active_profiles.items():
            start_ns = time.perf_counter_ns()
            ctx = engine.retrieve(lesson_id, profile, token_budget=token_budget)
            elapsed_ms = (time.perf_counter_ns() - start_ns) / 1_000_000.0
            latencies.append(elapsed_ms)

            all_chunks = ctx.all_chunks()
            all_ids = [c.chunk_id for c in all_chunks]
            dup_count = len(all_ids) - len(set(all_ids))
            allowed_set = set(ctx.allowed_lesson_ids)
            leaked = sum(1 for c in all_chunks if c.lesson_id not in allowed_set)
            tokens = estimate_chunks_tokens(all_chunks)
            has_bg = len(ctx.background_chunks) >= 1

            total_leaked += leaked
            total_dups += dup_count
            if tokens > token_budget:
                over_budget += 1
            if len(ctx.current_lesson_chunks) == 0:
                empty_current += 1
            if entry.prerequisite_lessons and profile.effective_learning_gaps:
                prereq_checked += 1
                if has_bg:
                    prereq_hits += 1

            rows.append(
                SmokeRetrievalRow(
                    lesson_id=lesson_id,
                    profile_id=profile_id,
                    current_count=len(ctx.current_lesson_chunks),
                    background_count=len(ctx.background_chunks),
                    total_tokens=tokens,
                    token_budget=token_budget,
                    truncated=ctx.truncated,
                    scope_leaked_chunks=leaked,
                    duplicate_ids=dup_count,
                    has_prereq_hit=has_bg,
                    latency_ms=elapsed_ms,
                )
            )

    tight_failures = 0
    sample_profile = next(iter(active_profiles.values()), None)
    for budget in tight_budgets:
        for lesson_id in ("B01", "B03", "B16"):
            if lesson_id not in res.syllabus:
                continue
            ctx = engine.retrieve(lesson_id, sample_profile, token_budget=budget)
            if not ctx.current_lesson_chunks:
                tight_failures += 1
            if len(ctx.current_lesson_chunks) > 1 and estimate_chunks_tokens(ctx.all_chunks()) > budget:
                tight_failures += 1

    return SmokeRetrievalSummary(
        lesson_count=len(res.syllabus),
        profile_count=len(active_profiles),
        total_runs=len(rows),
        total_leaked_chunks=total_leaked,
        total_duplicates=total_dups,
        over_budget_runs=over_budget,
        empty_current_runs=empty_current,
        prereq_runs_checked=prereq_checked,
        prereq_hits=prereq_hits,
        tight_budget_failures=tight_failures,
        latency_p50_ms=_percentile(latencies, 50.0),
        latency_p95_ms=_percentile(latencies, 95.0),
        rows=tuple(rows),
    )


@dataclass(frozen=True)
class HybridDecisionGateConfig:
    max_scope_leakage: float = 0.0
    max_suite_regression: float = 0.01
    min_macro_gain: float = 0.02
    allow_zero_regression_miss_fix: bool = True
    max_latency_p95_overhead_ms: float = 15.0


@dataclass(frozen=True)
class SuiteComparison:
    suite_name: str
    dense: RetrievalEvalReport
    hybrid: RetrievalEvalReport
    delta_recall_at_1: float
    delta_recall_at_3: float
    delta_recall_at_5: float
    delta_mrr: float
    p95_overhead_ms: float
    fixed_misses: tuple[str, ...]
    new_misses: tuple[str, ...]


@dataclass(frozen=True)
class HybridDecisionVerdict:
    enable_hybrid_rrf: bool
    passed_zero_leakage: bool
    passed_no_regression: bool
    passed_quality_gain: bool
    passed_latency_budget: bool
    macro_dense_recall5: float
    macro_hybrid_recall5: float
    macro_dense_mrr: float
    macro_hybrid_mrr: float
    fixed_misses: int
    new_misses: int
    max_p95_overhead_ms: float
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class PilotAblationReport:
    generated_at: str
    embedding_model: str
    dataset_hash: str
    k: int
    gate_config: HybridDecisionGateConfig
    suites: tuple[SuiteComparison, ...]
    verdict: HybridDecisionVerdict
    smoke: SmokeRetrievalSummary | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def evaluate_hybrid_decision_gate(
    suite_comparisons: Sequence[SuiteComparison],
    config: HybridDecisionGateConfig | None = None,
) -> HybridDecisionVerdict:
    """Apply the quantitative Week 3 Decision Gate to determine DEFAULT_ENABLE_HYBRID_RRF."""
    cfg = config or HybridDecisionGateConfig()
    if not suite_comparisons:
        return HybridDecisionVerdict(
            enable_hybrid_rrf=False,
            passed_zero_leakage=True,
            passed_no_regression=True,
            passed_quality_gain=False,
            passed_latency_budget=True,
            macro_dense_recall5=0.0,
            macro_hybrid_recall5=0.0,
            macro_dense_mrr=0.0,
            macro_hybrid_mrr=0.0,
            fixed_misses=0,
            new_misses=0,
            max_p95_overhead_ms=0.0,
            reasons=("No evaluation suites supplied; keeping BM25+RRF disabled.",),
        )

    passed_zero_leakage = all(
        sc.hybrid.scope_leakage_rate <= cfg.max_scope_leakage for sc in suite_comparisons
    )
    passed_no_regression = all(
        sc.delta_recall_at_5 >= -cfg.max_suite_regression for sc in suite_comparisons
    )
    max_p95_overhead = max(sc.p95_overhead_ms for sc in suite_comparisons)
    passed_latency = max_p95_overhead < cfg.max_latency_p95_overhead_ms

    macro_dense_r5 = sum(sc.dense.recall_at_5 for sc in suite_comparisons) / len(suite_comparisons)
    macro_hybrid_r5 = sum(sc.hybrid.recall_at_5 for sc in suite_comparisons) / len(suite_comparisons)
    macro_dense_mrr = sum(sc.dense.mrr for sc in suite_comparisons) / len(suite_comparisons)
    macro_hybrid_mrr = sum(sc.hybrid.mrr for sc in suite_comparisons) / len(suite_comparisons)
    total_fixed = sum(len(sc.fixed_misses) for sc in suite_comparisons)
    total_new = sum(len(sc.new_misses) for sc in suite_comparisons)

    macro_gain_ok = (
        (macro_hybrid_r5 - macro_dense_r5) >= cfg.min_macro_gain
        or (macro_hybrid_mrr - macro_dense_mrr) >= cfg.min_macro_gain
    )
    miss_fix_suites = {"qa_24_in_scope_global", "qa_24_in_scope_scoped", "formula_terminology_global"}
    target_fixed = sum(len(sc.fixed_misses) for sc in suite_comparisons if sc.suite_name in miss_fix_suites)
    target_new = sum(len(sc.new_misses) for sc in suite_comparisons if sc.suite_name in miss_fix_suites)
    miss_fix_ok = cfg.allow_zero_regression_miss_fix and target_fixed >= 1 and target_new == 0

    passed_quality_gain = macro_gain_ok or miss_fix_ok
    enable = passed_zero_leakage and passed_no_regression and passed_quality_gain and passed_latency

    reasons: list[str] = []
    reasons.append(
        "PASS zero_leakage (0.0% across all suites)"
        if passed_zero_leakage
        else "FAIL zero_leakage (hybrid scope_leakage_rate exceeded limit)"
    )
    reasons.append(
        f"PASS no_regression (min delta Recall@5 >= -{cfg.max_suite_regression:.2f})"
        if passed_no_regression
        else f"FAIL no_regression (some suite dropped below -{cfg.max_suite_regression:.2f} at Recall@5)"
    )
    if macro_gain_ok:
        reasons.append(
            f"PASS quality_gain (macro delta R@5={macro_hybrid_r5 - macro_dense_r5:+.4f}, "
            f"MRR={macro_hybrid_mrr - macro_dense_mrr:+.4f})"
        )
    elif miss_fix_ok:
        reasons.append(
            f"PASS quality_gain via zero-regression miss fix "
            f"(fixed={target_fixed}, new={target_new} on QA/formula suites; "
            f"macro delta R@5={macro_hybrid_r5 - macro_dense_r5:+.4f}, "
            f"MRR={macro_hybrid_mrr - macro_dense_mrr:+.4f})"
        )
    else:
        reasons.append(
            f"FAIL quality_gain (macro delta R@5={macro_hybrid_r5 - macro_dense_r5:+.4f}, "
            f"MRR={macro_hybrid_mrr - macro_dense_mrr:+.4f}, target_fixed={target_fixed}, target_new={target_new})"
        )
    reasons.append(
        f"PASS latency_budget (max p95 overhead={max_p95_overhead:.2f}ms < {cfg.max_latency_p95_overhead_ms:.1f}ms)"
        if passed_latency
        else f"FAIL latency_budget (max p95 overhead={max_p95_overhead:.2f}ms >= {cfg.max_latency_p95_overhead_ms:.1f}ms)"
    )
    reasons.append(
        "VERDICT: ENABLE ENABLE_HYBRID_RRF=true by default."
        if enable
        else "VERDICT: KEEP ENABLE_HYBRID_RRF=false by default."
    )

    return HybridDecisionVerdict(
        enable_hybrid_rrf=enable,
        passed_zero_leakage=passed_zero_leakage,
        passed_no_regression=passed_no_regression,
        passed_quality_gain=passed_quality_gain,
        passed_latency_budget=passed_latency,
        macro_dense_recall5=macro_dense_r5,
        macro_hybrid_recall5=macro_hybrid_r5,
        macro_dense_mrr=macro_dense_mrr,
        macro_hybrid_mrr=macro_hybrid_mrr,
        fixed_misses=total_fixed,
        new_misses=total_new,
        max_p95_overhead_ms=max_p95_overhead,
        reasons=tuple(reasons),
    )


def evaluate_dense_vs_hybrid(
    *,
    embedder: TextEmbedder | None = None,
    chunks_path: Path | str = DEFAULT_CHUNKS_PATH,
    syllabus_path: Path | str = DEFAULT_SYLLABUS_PATH,
    index_dir: Path | str | None = DEFAULT_INDEX_DIR,
    test_cases_path: Path | str = DEFAULT_TEST_CASES_PATH,
    k: int = 5,
    gate_config: HybridDecisionGateConfig | None = None,
    include_smoke: bool = False,
) -> PilotAblationReport:
    """Compare Dense-only FAISS vs BM25+RRF Hybrid across all 6 Week 3 Pilot suites."""
    active_embedder = embedder or create_default_embedder()
    dense_engine = ScopedRetriever(
        chunks_path=chunks_path,
        syllabus_path=syllabus_path,
        index_dir=index_dir,
        embedder=active_embedder,
        enable_hybrid_rrf=False,
    )
    hybrid_engine = ScopedRetriever(
        chunks_path=chunks_path,
        syllabus_path=syllabus_path,
        index_dir=index_dir,
        embedder=active_embedder,
        enable_hybrid_rrf=True,
    )
    # Warm up resources and query embeddings once so latency reflects steady-state search cost
    ds_hash = dense_engine.dataset_hash
    _ = hybrid_engine.dataset_hash

    suites = build_week3_retrieval_suites(test_cases_path)
    for cases in suites.values():
        for case in cases:
            dense_engine._encode_query(dense_engine._get_resources(), case.query)
            hybrid_engine._encode_query(hybrid_engine._get_resources(), case.query)

    comparisons: list[SuiteComparison] = []
    for suite_name, cases in suites.items():
        d_rep = evaluate_retrieval(cases, retriever=dense_engine, k=k)
        h_rep = evaluate_retrieval(cases, retriever=hybrid_engine, k=k)
        d_missed = set(d_rep.missed_queries)
        h_missed = set(h_rep.missed_queries)
        comparisons.append(
            SuiteComparison(
                suite_name=suite_name,
                dense=d_rep,
                hybrid=h_rep,
                delta_recall_at_1=h_rep.recall_at_1 - d_rep.recall_at_1,
                delta_recall_at_3=h_rep.recall_at_3 - d_rep.recall_at_3,
                delta_recall_at_5=h_rep.recall_at_5 - d_rep.recall_at_5,
                delta_mrr=h_rep.mrr - d_rep.mrr,
                p95_overhead_ms=h_rep.latency_p95_ms - d_rep.latency_p95_ms,
                fixed_misses=tuple(sorted(d_missed - h_missed)),
                new_misses=tuple(sorted(h_missed - d_missed)),
            )
        )

    verdict = evaluate_hybrid_decision_gate(comparisons, gate_config)
    smoke_summary = (
        run_smoke_retrieval_audit(
            hybrid_engine if verdict.enable_hybrid_rrf else dense_engine,
            test_cases_path=test_cases_path,
        )
        if include_smoke
        else None
    )

    return PilotAblationReport(
        generated_at=datetime.now(timezone.utc).isoformat(),
        embedding_model=active_embedder.model_name,
        dataset_hash=ds_hash,
        k=k,
        gate_config=gate_config or HybridDecisionGateConfig(),
        suites=tuple(comparisons),
        verdict=verdict,
        smoke=smoke_summary,
    )


def format_pilot_ablation_markdown(report: PilotAblationReport) -> str:
    """Render a concise Markdown summary table from a PilotAblationReport."""
    lines = [
        "# TV1 Week 3 Pilot Retrieval Ablation (Dense vs BM25+RRF)",
        "",
        f"- **Generated:** `{report.generated_at}`",
        f"- **Embedding Model:** `{report.embedding_model}`",
        f"- **Dataset Hash:** `{report.dataset_hash}`",
        f"- **Decision Gate Verdict:** `ENABLE_HYBRID_RRF={'true' if report.verdict.enable_hybrid_rrf else 'false'}`",
        "",
        "| Suite | Cases | Dense R@1 | Hybrid R@1 | Dense R@3 | Hybrid R@3 | Dense R@5 | Hybrid R@5 | Dense MRR | Hybrid MRR | Leak (D/H) | p95 Δ (ms) | Fixed | New |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|",
    ]
    for sc in report.suites:
        lines.append(
            f"| `{sc.suite_name}` | {sc.dense.case_count} "
            f"| {sc.dense.recall_at_1:.4f} | {sc.hybrid.recall_at_1:.4f} "
            f"| {sc.dense.recall_at_3:.4f} | {sc.hybrid.recall_at_3:.4f} "
            f"| {sc.dense.recall_at_5:.4f} | {sc.hybrid.recall_at_5:.4f} "
            f"| {sc.dense.mrr:.4f} | {sc.hybrid.mrr:.4f} "
            f"| {sc.dense.scope_leakage_rate:.2f}/{sc.hybrid.scope_leakage_rate:.2f} "
            f"| {sc.p95_overhead_ms:+.2f} | {len(sc.fixed_misses)} | {len(sc.new_misses)} |"
        )
    lines.append("")
    lines.append("## Decision Gate Reasons")
    for reason in report.verdict.reasons:
        lines.append(f"- {reason}")
    if report.smoke is not None:
        lines.extend(
            [
                "",
                "## Smoke Retrieval Audit",
                f"- Lessons/Reviews: `{report.smoke.lesson_count}` | Profiles: `{report.smoke.profile_count}` | Runs: `{report.smoke.total_runs}`",
                f"- Leaked chunks: `{report.smoke.total_leaked_chunks}` | Duplicates: `{report.smoke.total_duplicates}` | Over budget: `{report.smoke.over_budget_runs}`",
                f"- Prereq Tier-2 hits: `{report.smoke.prereq_hits}/{report.smoke.prereq_runs_checked}` | Tight budget failures: `{report.smoke.tight_budget_failures}`",
                f"- Latency p50/p95: `{report.smoke.latency_p50_ms:.2f}ms / {report.smoke.latency_p95_ms:.2f}ms`",
            ]
        )
    return "\n".join(lines) + "\n"


def _resolve_cli_embedder(backend: str) -> TextEmbedder:
    mode = backend.strip().lower()
    if mode == "deterministic":
        return DeterministicTextEmbedder()
    if mode == "openai":
        return OpenAICompatibleEmbedder()
    if mode == "auto":
        return create_default_embedder()
    raise ValueError(f"Unsupported --backend value: {backend!r}")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="TV1 Week 3 Smoke Retrieval & Pilot Dense vs BM25+RRF CLI")
    parser.add_argument("--smoke-all", action="store_true", help="Run 22-entry x 6-profile smoke audit")
    parser.add_argument("--pilot-ablation", action="store_true", help="Run 4-suite Dense vs BM25+RRF ablation")
    parser.add_argument("--backend", choices=("auto", "openai", "deterministic"), default="auto")
    parser.add_argument("--chunks-path", type=Path, default=DEFAULT_CHUNKS_PATH)
    parser.add_argument("--syllabus-path", type=Path, default=DEFAULT_SYLLABUS_PATH)
    parser.add_argument("--index-dir", type=Path, default=DEFAULT_INDEX_DIR)
    parser.add_argument("--test-cases-path", type=Path, default=DEFAULT_TEST_CASES_PATH)
    parser.add_argument("--k", type=int, default=5)
    parser.add_argument("--json-out", type=Path, default=None)
    parser.add_argument("--md-out", type=Path, default=None)
    args = parser.parse_args(list(argv) if argv is not None else None)

    run_ablation = args.pilot_ablation or not args.smoke_all
    embedder = _resolve_cli_embedder(args.backend)

    if run_ablation:
        report = evaluate_dense_vs_hybrid(
            embedder=embedder,
            chunks_path=args.chunks_path,
            syllabus_path=args.syllabus_path,
            index_dir=args.index_dir,
            test_cases_path=args.test_cases_path,
            k=args.k,
            include_smoke=args.smoke_all,
        )
        print(
            f"[retrieval] Pilot ablation ({report.embedding_model}) | "
            f"macro R@5 Dense={report.verdict.macro_dense_recall5:.4f} Hybrid={report.verdict.macro_hybrid_recall5:.4f} | "
            f"macro MRR Dense={report.verdict.macro_dense_mrr:.4f} Hybrid={report.verdict.macro_hybrid_mrr:.4f} | "
            f"fixed={report.verdict.fixed_misses} new={report.verdict.new_misses} | "
            f"ENABLE_HYBRID_RRF={'true' if report.verdict.enable_hybrid_rrf else 'false'}"
        )
        if args.json_out is not None:
            args.json_out.parent.mkdir(parents=True, exist_ok=True)
            args.json_out.write_text(json.dumps(report.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            print(f"[retrieval] Wrote JSON report -> {args.json_out}")
        if args.md_out is not None:
            args.md_out.parent.mkdir(parents=True, exist_ok=True)
            args.md_out.write_text(format_pilot_ablation_markdown(report), encoding="utf-8")
            print(f"[retrieval] Wrote Markdown report -> {args.md_out}")
    else:
        engine = ScopedRetriever(
            chunks_path=args.chunks_path,
            syllabus_path=args.syllabus_path,
            index_dir=args.index_dir,
            embedder=embedder,
        )
        smoke = run_smoke_retrieval_audit(engine, test_cases_path=args.test_cases_path)
        print(
            f"[retrieval] Smoke audit: {smoke.total_runs} runs ({smoke.lesson_count}x{smoke.profile_count}), "
            f"leaked={smoke.total_leaked_chunks}, dup={smoke.total_duplicates}, "
            f"over_budget={smoke.over_budget_runs}, prereq_hits={smoke.prereq_hits}/{smoke.prereq_runs_checked}"
        )
        if args.json_out is not None:
            args.json_out.parent.mkdir(parents=True, exist_ok=True)
            args.json_out.write_text(json.dumps(asdict(smoke), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
