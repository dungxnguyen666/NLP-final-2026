# TV1 Week 3 Report — 16-Lesson + 6-Review Smoke Retrieval, BM25+RRF Pilot Ablation & Q&A Hardening

**Branch:** `feat/data-rag` (synced with `origin/main` after PR #15)  
**Verification Suite:** `tests/test_retrieval_week3_16_lessons.py` (49 offline passed, 1 optional `live_api` skipped, 0 warnings)  
**Frozen Dataset:** `data/cleaned_markdown/{T1,T2}/*.md` → `data/chunks.jsonl` (**100 chunks**, 0 diff), `data/syllabus_index.json` (**16 core lessons + 6 chapter reviews = 22 entries**)  
**Locked SHA-256 `dataset_hash`:** `c6e958c70b3923b2106b0bb0ca1b5c1efdad92946e5691b35eea0a62aad75143`  
**Persisted Disk Index:** `indexes/chunks.faiss` (`text-embedding-3-large`, `3072d`, `100` vectors — **untouched**)  
**Reproducible JSON Telemetry:** `outputs/tv1_week3_pilot_retrieval_report.json` (gitignored; regenerate via CLI below)

---

## 1. Overall Week 3 Audit Summary (Standards S1–S8)

| Standard | Audit Scope | Result | Notes |
|---|---|---|---|
| **S1** | Corpus Freeze & Reproducibility | **PASS (100%)** | `validate_corpus == []`; 0 diff between Markdown & `chunks.jsonl`; `100%` `confirmed` (`44/44` objectives across `22/22` entries, incl. Chapter VI `B15`–`C06_REV`); `100%` `printed_page == pdf_page_index`; `100%` assets present; `54/54` TV3 chunk IDs intact |
| **S2** | Smoke Retrieval (`22 × 6 = 132` runs) | **PASS (132/132)** | `0` empty current chunks, `0` over-budget runs, `0` duplicates, `42/42` prerequisite Tier-2 hits (`A`, `A_90`), `0` tight-budget failures (`220`, `500`, `1000`) |
| **S3** | Zero Future-Leakage (Dense & Hybrid) | **PASS (0.00%)** | `0` leaked chunks across all `22` lessons in both modes, adversarial future-lesson `learning_gap` queries, and custom reversed `teaching_order` |
| **S4** | 4-Suite Pilot A/B Ablation (6 named suites) | **PASS** | Hybrid BM25+RRF reached **`1.0000` Recall@5** on all 6 suites (`macro R@5: 0.9861 → 1.0000`, `macro MRR: 0.9012 → 0.9421`, `fixed=2, new=0`) |
| **S5** | BM25+RRF Quantitative Decision Gate | **ENABLE (`true`)** | Passed all 4 gates: `zero_leakage`, `no_regression`, `quality_gain`, `latency_budget` (`max p95 overhead = +1.13ms < 15.0ms`) |
| **S6** | Q&A Hardening (`38` `test_cases.jsonl` cases) | **PASS (100%)** | `6/6` OOS pre-LLM abstain (`0` LLM calls); `0/30` false positives; `3/3` invalid/Geometry `lesson_id` safe abstain; `4/4` `follow_up` history XML-escaped & citation-verified; `24/24` `in_scope` `LessonHit@5 = 100%` |
| **S7** | Step 0 Contracts & Cross-Branch Regression | **PASS (100%)** | All 5 locked TV1 function signatures intact (`load_chunks`, `load_syllabus`, `resolve_allowed_lessons`, `retrieve_context`, `answer_qa`); full `pytest -q` green |
| **S8** | CLI Reproducibility & Optional `live_api` | **PASS** | `python -m backend.retrieval --smoke-all --pilot-ablation --backend deterministic` exits `0` with valid JSON/MD; `--backend openai|auto` and `@pytest.mark.live_api` ready |

---

## 2. Per-Lesson & Chapter Review Smoke Retrieval Breakdown (`22 × 6 = 132` Runs)

Evaluated with `token_budget=4000` across all 6 standardized profiles from `data/test_cases.jsonl` (`A`, `B`, `C`, `A_90`, `B_90`, `C_90`) under the locked Decision Gate mode (`ENABLE_HYBRID_RRF=true`, offline `deterministic-vn-math-v1-384d` embedder).

| Lesson / Review | Ch | Title | Chunks | Tier-1 Tokens | Max Total Tokens (T1+T2) | Tier-2 Bg Hits (`A`/`A_90`) | Leaked | Duplicates | Truncated | Max Latency (ms) |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **B01** | I | Mệnh đề | 10 | 686 | 686 | 0/0 | 0 | 0 | 0 | 1.64 |
| **B02** | I | Tập hợp và các phép toán trên tập hợp | 9 | 689 | 978 | 4/4 | 0 | 0 | 0 | 3.97 |
| **C01_REV** | I | Bài tập cuối chương I — Mệnh đề và tập hợp | 3 | 214 | 541 | 4/4 | 0 | 0 | 0 | 3.91 |
| **B03** | II | Bất phương trình bậc nhất hai ẩn | 6 | 1006 | 1244 | 4/4 | 0 | 0 | 0 | 3.95 |
| **B04** | II | Hệ bất phương trình bậc nhất hai ẩn | 4 | 696 | 1413 | 4/4 | 0 | 0 | 0 | 4.72 |
| **C02_REV** | II | Bài tập cuối chương II — Bất phương trình và hệ bất phương trình bậc nhất hai ẩn | 3 | 403 | 1202 | 4/4 | 0 | 0 | 0 | 3.69 |
| **B12** | V | Số gần đúng và sai số | 4 | 608 | 916 | 4/4 | 0 | 0 | 0 | 3.88 |
| **B13** | V | Các số đặc trưng đo xu thế trung tâm | 5 | 811 | 1419 | 4/4 | 0 | 0 | 0 | 6.13 |
| **B14** | V | Các số đặc trưng đo độ phân tán | 4 | 553 | 1220 | 4/4 | 0 | 0 | 0 | 3.99 |
| **C05_REV** | V | Bài tập cuối chương V — Các số đặc trưng của mẫu số liệu không ghép nhóm | 3 | 339 | 866 | 4/4 | 0 | 0 | 0 | 3.85 |
| **B15** | VI | Hàm số | 5 | 255 | 563 | 4/4 | 0 | 0 | 0 | 4.02 |
| **B16** | VI | Hàm số bậc hai | 8 | 500 | 715 | 4/4 | 0 | 0 | 0 | 4.00 |
| **B17** | VI | Dấu của tam thức bậc hai | 5 | 328 | 565 | 4/4 | 0 | 0 | 0 | 4.01 |
| **B18** | VI | Phương trình quy về phương trình bậc hai | 4 | 243 | 477 | 4/4 | 0 | 0 | 0 | 4.00 |
| **C06_REV** | VI | Bài tập cuối chương VI | 2 | 188 | 525 | 4/4 | 0 | 0 | 0 | 5.73 |
| **B23** | VIII | Quy tắc đếm | 4 | 223 | 538 | 4/4 | 0 | 0 | 0 | 3.84 |
| **B24** | VIII | Hoán vị, chỉnh hợp và tổ hợp | 4 | 253 | 515 | 4/4 | 0 | 0 | 0 | 3.93 |
| **B25** | VIII | Nhị thức Newton | 3 | 182 | 454 | 4/4 | 0 | 0 | 0 | 4.05 |
| **C08_REV** | VIII | Bài tập cuối chương VIII — Đại số tổ hợp | 2 | 119 | 415 | 4/4 | 0 | 0 | 0 | 4.22 |
| **B26** | IX | Biến cố và định nghĩa cổ điển của xác suất | 5 | 334 | 625 | 4/4 | 0 | 0 | 0 | 4.53 |
| **B27** | IX | Thực hành tính xác suất theo định nghĩa cổ điển | 4 | 289 | 559 | 4/4 | 0 | 0 | 0 | 4.40 |
| **C09_REV** | IX | Bài tập cuối chương IX & Thực hành trải nghiệm xác suất | 3 | 208 | 551 | 4/4 | 0 | 0 | 0 | 5.49 |
| **TOTAL** | **6 ch.** | **16 core + 6 chapter reviews** | **100** | **max 1006** | **max 1419** | **42/42 prereq runs** | **0** | **0** | **0** | **p50 2.93 / p95 4.35** |

---

## 3. Pilot A/B Ablation: Dense-Only vs Upgraded BM25+RRF (P2)

### 3.1 Engineering Upgrades Applied Before Final Measurement
1. **Additive LaTeX/Math Canonical Tokenization (`backend/ingest.py::normalize_vietnamese_tokens`):** Preserves all raw and ASCII-folded Vietnamese tokens while appending canonical math stems (`m:delta`, `m:omega`, `m:forall`, `m:exists`, `m:le`, `m:ge`, `m:neq`, `m:cup`, `m:cap`, `m:subset`, `m:in`, `m:comb_c`, `m:perm_a`, `m:perm_p`, `m:quartile`, `m:complement` covering `\bar{A}` and `\overline{A}`, `m:1_5`, `m:classical_prob`, `m:vertex_x`).
2. **Metadata-Aware & Cached BM25 (`backend/retrieval.py`):** Tokenizes `format_chunk_for_embedding(chunk, lesson_title=...)` (matching Dense metadata scope) and caches per-chunk `tf_map` and `doc_len` inside `_CorpusResources` (invalidated automatically when `dataset_hash` changes), cutting worst-case p95 overhead from **`+18.58 ms`** (uncached per-query regex tokenization) down to **`+1.13 ms`** (~16× faster).

### 3.2 Quantitative 6-Suite Comparison (`deterministic-vn-math-v1-384d`)

| Suite | Cases | Dense R@1 | Hybrid R@1 | Dense R@3 | Hybrid R@3 | Dense R@5 | Hybrid R@5 | Dense MRR | Hybrid MRR | Dense p50/p95 (ms) | Hybrid p50/p95 (ms) | p95 Δ (ms) | Fixed | New |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `gold_24_scoped` | 24 | 0.7500 | 0.8333 | 0.9583 | 1.0000 | 1.0000 | 1.0000 | 0.8646 | 0.9097 | 1.57/2.00 | 1.84/2.29 | +0.29 | 0 | 0 |
| `gold_24_global` | 24 | 0.6667 | 0.7917 | 0.9167 | 1.0000 | 0.9583 | 1.0000 | 0.7951 | 0.8750 | 1.26/1.94 | 2.05/2.34 | +0.40 | 1 | 0 |
| `qa_24_in_scope_scoped` | 24 | 0.9583 | 0.9583 | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 0.9722 | 0.9792 | 1.16/1.35 | 1.59/1.98 | +0.63 | 0 | 0 |
| `qa_24_in_scope_global` | 24 | 0.8333 | 1.0000 | 0.9583 | 1.0000 | 0.9583 | 1.0000 | 0.8958 | 1.0000 | 1.26/1.77 | 2.32/2.90 | +1.13 | 1 | 0 |
| `formula_terminology_global` | 18 | 0.7778 | 0.7778 | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 0.8796 | 0.8889 | 1.19/1.29 | 1.91/2.23 | +0.94 | 0 | 0 |
| `tier2_learning_gaps` | 18 | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.15/1.27 | 1.37/1.48 | +0.21 | 0 | 0 |
| **MACRO AVG / TOTAL** | **132** | — | — | — | — | **0.9861** | **1.0000** | **0.9012** | **0.9421** | — | — | **max +1.13** | **2** | **0** |

**Exact Dense-only Misses Fixed by Hybrid BM25+RRF:**
1. `GOLD_CH5_04`: *"Công thức tính phương sai, độ lệch chuẩn và giá trị ngoại lệ"* (`gold_24_global`)
2. `QA_CH9_04`: *"Khi giải bài toán xác suất chọn ngẫu nhiên nhiều đối tượng từ một nhóm (ví dụ rút đồng thời các viên bi hoặc chọn học sinh), thường kết hợp công thức đếm nào?"* (`qa_24_in_scope_global`)

### 3.3 Decision Gate Verdict (`ENABLE_HYBRID_RRF=true`)

- `PASS zero_leakage (0.0% across all suites)`
- `PASS no_regression (min delta Recall@5 >= -0.01)`
- `PASS quality_gain (macro delta R@5=+0.0139, MRR=+0.0409)`
- `PASS latency_budget (max p95 overhead=1.13ms < 15.0ms)`
- **Locked Default:** `DEFAULT_ENABLE_HYBRID_RRF = True` in `backend/retrieval.py` and `ENABLE_HYBRID_RRF=true` in `.env.example`. TV5 can still override per run with `ENABLE_HYBRID_RRF=false|true` for ablation studies.

### 3.4 Re-running on Live OpenAI `text-embedding-3-large` (When Key Is Present)
*(The current local `.env` has no `OPENAI_API_KEY` / `EMBEDDING_API_KEY`, so the quantitative verdict above is offline/deterministic; the persisted 3072d FAISS disk index remains untouched.)*

```powershell
.venv\Scripts\python.exe -m backend.retrieval --smoke-all --pilot-ablation --backend openai --json-out outputs/tv1_week3_pilot_retrieval_report_openai.json
.venv\Scripts\pytest.exe -m live_api tests/test_retrieval_week3_16_lessons.py -v
```

---

## 4. Q&A Hardening Results (`38` Cases in `data/test_cases.jsonl`)

| Category | Count | Hardening Applied | Verified Result |
|---|---:|---|---|
| **Out-of-Scope (`QA_OOS_01..06`)** | 6 | Pre-LLM `_detect_out_of_scope_reason()` (unambiguous Ch III/IV/VII Geometry + Calculus/Grade 12 Probability phrases) | **6/6 abstained with `0` LLM calls** |
| **Valid Questions (False-Positive Audit)** | 30 | `24 in_scope + 2 disambiguation + 4 follow_up` audited against OOS guard (no bare `"sin"`, `"tich"`, `"toa do"`, or `"giao an"`) | **0/30 false positives** |
| **Invalid / Geometry `lesson_id`** | 3 | `B05`, `B19`, `B99` caught before retrieval crash (`KeyError`) | **3/3 safe abstain (`abstained=True`, `0` LLM calls)** |
| **Follow-up (`QA_FU_01..04`)** | 4 | New helper `answer_qa_with_history()` (Step 0 `answer_qa` signature untouched): escapes `<conversation_history>` XML tags, combines last 2 user turns for retrieval within `allowed_lesson_ids`, runs full citation & `printed_page` guard | **4/4 pass XML escaping & citation verification** |
| **In-Scope Q&A Retrieval (`QA_CH1..CH9`)** | 24 | Evaluated under locked `ENABLE_HYBRID_RRF=true` | **24/24 (`100.0%`) `LessonHit@5`** (both scoped & global) |

---

## 5. Cross-Branch Integration & File Ownership Audit

- **Step 0 Locked Signatures Preserved (5/5):** `load_chunks(path)`, `load_syllabus(path)`, `resolve_allowed_lessons(syllabus, lesson_id, teaching_order)`, `retrieve_context(lesson_id, profile, token_budget)`, `answer_qa(question, lesson_id, context)`.
- **TV2 (`backend/agents/*`, `backend/graph.py`):** Calls `retrieve_context(lesson_id, profile)` directly and benefits from Hybrid BM25+RRF automatically with zero changes needed.
- **TV3 (`tests/test_validators_16_lessons.py`):** All **54/54** chunk IDs referenced by TV3 remain intact and unchanged.
- **TV4 (`backend/api.py`):** Uses `get_default_retriever()`, `retrieve_context()`, `answer_qa()`, `answer_demo_question()` cleanly with zero changes needed.
- **TV5 (`evaluation/*`, `data/test_cases.jsonl`):** Untouched; can toggle `ENABLE_HYBRID_RRF=false|true` in env for B2/B4/B5 ablation.
- **`.env.example`:** Only added `ENABLE_HYBRID_RRF=true` under `# 2. Embedding Model`; `# 1. Generation LLM` and `# 3. Independent Blind Judge LLM` were left untouched.
