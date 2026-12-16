"""Lesson-scoped two-tier retrieval, metadata pre-filtering, and RAG metrics (TV1)."""

from __future__ import annotations

import logging
import math
import os
import re
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from threading import RLock

import faiss
import numpy as np

from .ingest import (
    DEFAULT_CHUNKS_PATH,
    DEFAULT_INDEX_DIR,
    DEFAULT_SYLLABUS_PATH,
    FAISSIndexBundle,
    TextEmbedder,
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
    k1: float = 1.5,
    b: float = 0.75,
) -> list[float]:
    if not candidates:
        return []
    query_terms = normalize_vietnamese_tokens(query)
    if not query_terms:
        return [0.0] * len(candidates)

    doc_tokens = [normalize_vietnamese_tokens(chunk.content_md) for chunk in candidates]
    doc_lens = [max(1, len(toks)) for toks in doc_tokens]
    avg_dl = sum(doc_lens) / len(doc_lens)
    n_docs = len(candidates)

    df: dict[str, int] = {}
    for toks in doc_tokens:
        for term in set(toks):
            df[term] = df.get(term, 0) + 1

    scores: list[float] = []
    for toks, dl in zip(doc_tokens, doc_lens):
        tf_map: dict[str, int] = {}
        for tok in toks:
            tf_map[tok] = tf_map.get(tok, 0) + 1
        score = 0.0
        for q_term in query_terms:
            tf = tf_map.get(q_term, 0)
            if tf == 0:
                continue
            doc_freq = df.get(q_term, 0)
            idf = math.log(1.0 + (n_docs - doc_freq + 0.5) / (doc_freq + 0.5))
            denom = tf + k1 * (1.0 - b + b * (dl / avg_dl))
            score += idf * (tf * (k1 + 1.0)) / denom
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
        self.enable_hybrid_rrf = (
            enable_hybrid_rrf
            if enable_hybrid_rrf is not None
            else os.getenv("ENABLE_HYBRID_RRF", "false").strip().lower() in ("1", "true", "yes")
        )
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
            self._query_vec_cache.clear()
            self._cached_resources = _CorpusResources(
                dataset_hash=current_hash,
                chunks=chunks,
                chunk_by_id=chunk_by_id,
                row_by_chunk_id=row_by_chunk_id,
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
            bm25 = _bm25_scores(query, candidates)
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


# ---------------------------------------------------------------------------
# 4. Quantitative RAG Evaluation Helpers (Recall@k & Scope Leakage Rate)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RetrievalEvalCase:
    query: str
    gold_chunk_ids: tuple[str, ...]
    lesson_id: str | None = None


@dataclass(frozen=True)
class RetrievalEvalReport:
    case_count: int
    k: int
    recall_at_k: float
    scope_leakage_rate: float


def evaluate_retrieval(
    cases: Sequence[RetrievalEvalCase],
    *,
    retriever: ScopedRetriever | None = None,
    k: int = 5,
) -> RetrievalEvalReport:
    """Measure Recall@k and Scope Leakage Rate across a benchmark set of retrieval queries."""
    if not cases:
        return RetrievalEvalReport(case_count=0, k=k, recall_at_k=0.0, scope_leakage_rate=0.0)

    engine = retriever or get_default_retriever()
    res = engine._get_resources()
    recall_sum = 0.0
    leaked_chunks = 0
    total_retrieved_chunks = 0

    for case in cases:
        allowed_ids: list[str] | None = None
        if case.lesson_id is not None:
            allowed_ids = resolve_allowed_lessons(res.syllabus, case.lesson_id, engine.teaching_order)

        hits = engine.search_chunks(case.query, allowed_lesson_ids=allowed_ids, top_k=k)
        hit_ids = {c.chunk_id for c in hits}
        gold_set = set(case.gold_chunk_ids)
        if gold_set:
            recall_sum += len(hit_ids & gold_set) / len(gold_set)
        else:
            recall_sum += 1.0

        if allowed_ids is not None:
            allowed_set = set(allowed_ids)
            total_retrieved_chunks += len(hits)
            leaked_chunks += sum(1 for c in hits if c.lesson_id not in allowed_set)

    leakage_rate = (leaked_chunks / total_retrieved_chunks) if total_retrieved_chunks > 0 else 0.0
    return RetrievalEvalReport(
        case_count=len(cases),
        k=k,
        recall_at_k=recall_sum / len(cases),
        scope_leakage_rate=leakage_rate,
    )
