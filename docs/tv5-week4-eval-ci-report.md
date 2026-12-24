# TV5 Week 4 Report — Packaging (Docker & CI/CD), Pre-v10 Diagnostic Benchmarks & v10 Held-Out Readiness

**Branch:** `hung` (`feat/eval-ci`, synced cleanly with `origin/main` at `178993f` — prompt `v10` / `v4.0-eval-w4-v10`)  
**Role:** TV5 (`eval-ci` — `Dockerfile`, `.dockerignore`, `.github/workflows/ci.yml`, `README.md`, `tests/test_e2e.py`, `docs/tv5-week4-eval-ci-report.md`, plus executing Q&A & Blind Judge on `v10`)  
**Alignment Reference:** [docs/cap-nhat-he-thong-va-ke-hoach-tiep-theo.md](cap-nhat-he-thong-va-ke-hoach-tiep-theo.md)

---

## 1. TV5 Week 4 Engineering Deliverables (Synced with `v10`)

To guarantee 100% hash & prompt compatibility (`v4.0-eval-w4-v10`) with multi-machine `heldout` benchmark merging across TV4 and TV5, `evaluation/*` and `data/test_cases.jsonl` on `main` (`178993f`) were adopted verbatim with **zero divergence**. TV5 completed all remaining packaging, CI, hygiene, and documentation deliverables:

| ID | Deliverable | Key Files | Status | Notes |
|---|---|---|---|---|
| **W4.1** | Production 2-Stage Docker Container (Section 6 #8) | `Dockerfile`, `.dockerignore` | **DONE** | Stage 1 (`node:22-alpine`) builds React + offline KaTeX SPA; Stage 2 (`python:3.12-slim`) installs `requirements.txt`, copies full `v10` backend (`answer_check`, `arithmetic_check`, `bloom`, `diagnostic`, `privacy`, `quality_gate`, `student_safety`), runs under non-root `appuser`, `HEALTHCHECK` on `/api/syllabus`, excludes `.env`, `data/raw_pdfs/`, `outputs/` |
| **W4.2** | GitHub Actions CI Pipeline (`feat/eval-ci`) | `.github/workflows/ci.yml` | **DONE** | Runs full offline `pytest -q` (753 tests), offline `v10` CLI checks (`--mode smoke --mock`, `--mode heldout --profiles A --mock --with-judge --export-human-packet --auto-analyze`, `--mode qa --mock --with-judge --auto-analyze`), and `npm --prefix frontend ci && npm --prefix frontend run build` |
| **W4.3** | Packaging & Security Hygiene E2E Test | `tests/test_e2e.py` | **DONE** | Verifies `Dockerfile`, `.dockerignore`, `.github/workflows/ci.yml`, zero leaked keys across all 4 key slots in `.env.example` (`LLM_API_KEY`, `BENCHMARK_LLM_API_KEY`, `EMBEDDING_API_KEY`, `JUDGE_LLM_API_KEY`), and `README.md` documentation coverage |
| **W4.4** | `README.md` Docker & CI Guide | `README.md` | **DONE** | Appends Docker build/run & GitHub Actions CI documentation onto `v10` `README.md` without altering any `v10` protocol text |

---

## 2. Pre-v10 (`v3`) Live Diagnostic Benchmarks Completed by TV5

> **Methodology & Integrity Disclosure (per `docs/cap-nhat-he-thong-va-ke-hoach-tiep-theo.md` §3 & §6):** The live experiments below were executed by TV5 **before PR #20/#21 (`v10`)** on prompt `v4.0-eval-w3-v3` and `judge-v1` (before `judge-v2` answer re-solving and `v10` single-question repair were merged). Per team evaluation rules, these tables serve strictly as **pre-v10 diagnostic baselines** — **final comparative scores must come from the `v10` `--mode heldout` benchmark (`B01, B04, B12, B15, B16, B18, B23, B27`) with `judge-v2`.**

### 2.1 Pre-v10 Live Pilot (`outputs/pilot_w3_live/`, `n = 24` + `38` Q&A — Groq `openai/gpt-oss-120b` / Judge `gpt-4.1-mini`)
- **0/24** technical errors on lesson plans, **0/38** errors on Q&A; total Judge spend **\$0.1251** (`208,884` tokens).
- **Hard Pass / RAG Leak / Blind Judge (`judge-v1`):**
  - `B1` (`n=6`): `66.7%` Hard Pass / `0.0%` RAG Leak / `13.67 ± 1.51`
  - `B2` (`n=6`): `66.7%` Hard Pass / **`100.0%`** RAG Leak / `14.33 ± 0.52`
  - `B4` (`n=6`): `33.3%` Hard Pass / `0.0%` RAG Leak / `15.00 ± 0.00`
  - `B5` (`n=6`): **`100.0%`** Hard Pass / **`0.0%`** RAG Leak / `15.00 ± 0.00`
- **Q&A (`n=38`):** `94.7%` Correctness, `96.7%` Citation Support, `94.7%` Abstention Accuracy (`F1 = 0.88`).

### 2.2 Pre-v10 Full 120-Plan Main + 38 Q&A + 5-Case Ablation (`outputs/main_w4_gpt41mini/` — OpenAI `gpt-4.1-mini` / Judge `gpt-4o-mini`)
- **Total Spend:** **\$1.3595** (`\$1.1441` Generation + `\$0.2155` Blind Judge for `1,068,524` tokens) — **0 technical errors** across all 120 plans (`n=24` per baseline) and 38 Q&A cases.

| Baseline (Pre-v10 `v3`) | n | Hard Pass | RAG Leak | Confirmed OOS | Math Verified Acc | Judge-v1 Total (0–15) | Latency p50/p95 (s) | Mean Tokens | Cost USD |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **B1** (No RAG) | 24 | 29.2% | 0.0% | 4.2% | 83.3% | 13.46 ± 0.59 | 32.7 / 77.1 | 5,153 | \$0.1335 |
| **B2** (Flat RAG) | 24 | 20.8% | **100.0%** | 0.0% | 88.2% | 14.83 ± 0.38 | 34.2 / 133.3 | 7,555 | \$0.1682 |
| **B3** (Scoped + Self-Refine) | 24 | 41.7% | 0.0% | 0.0% | 81.5% | 14.96 ± 0.20 | 46.7 / 116.5 | 12,840 | \$0.2648 |
| **B4** (Multi-Agent, No Critic) | 24 | 87.5% | 0.0% | 0.0% | 88.9% | 14.79 ± 0.41 | 54.2 / 228.2 | 12,294 | \$0.2592 |
| **B5** (Full V4) | 24 | **91.7%** | **0.0%** | **0.0%** | **89.5%** | **15.00 ± 0.00** | 64.2 / 157.4 | 17,684 | \$0.3184 |

- **Pre-v10 Q&A (`n=38`):** **100.0%** Citation Support, **97.4%** Abstention Accuracy (`F1 = 0.93`), **86.8%** Correctness.

### 2.3 Pre-v10 Full Rewrite vs Local Surgical Patch Ablation (`n = 5` flawed `v0` drafts)

| Repair Strategy (Pre-v10 `v3`) | Blocking Fix Rate | Out-of-Patch Change Rate (Mean ± Std) | Mean Repair Tokens (Mean ± Std) |
|---|---:|---:|---:|
| **Local Surgical Patch (`v3`)** | **0.0%** (0/5) | **0.00 ± 0.00** | **3,841.80 ± 8,590.53** |
| **Full Rewrite (`v3`)** | **80.0%** (4/5) | **0.37 ± 0.41** | **20,906.40 ± 9,694.14** |

**Key Diagnostic Finding (Directly Corroborating `v10` Upgrades):**
- Across 4/5 `MATH_VERIFICATION_FAILED` drafts (`B02 B`, `B24 A`, `B24 A`, `B24 B`) and 1/5 `TIME_BUDGET_EXCEEDED` draft (`B26 C`), `v3` `Local Surgical Patch` protected unrelated activities (`0.00` out-of-patch mutation), but its strict unflagged-field rejection without feedback caused 4/5 patches to be rejected and rolled back to `v0`.
- Conversely, `Full Rewrite` fixed 4/5 blocking errors (`80%`), at the cost of mutating **37%** of unrelated activities (up to `100%` on `B26 C`) and consuming **5.4× more tokens** (`20,906` vs `3,842`).
- This empirically validates PR #20/#21 (`v10`)'s exact architectural upgrade: single-question/tier repair + explicit rejection feedback (`a refused repair is told why`).

---

## 3. TV5 Next Live Runs on `v10` (Per Section 6 of Team Plan)

Now that branch `hung` is synced to `v10` (`178993f`), TV5's two remaining live measurement runs are:

```powershell
# 1. TV5 Task #4 (Section 6): Run all 42 v10 Q&A cases with independent judge + auto-analyze
.\.venv\Scripts\python.exe -m evaluation.run_benchmark --mode qa --with-judge --auto-analyze --resume --output-dir outputs/qa_v10_live

# 2. TV5 Task #3 (Section 6): Judge the final 40 v10 held-out plans (after coordinating with TV4 on heldout runs.jsonl)
.\.venv\Scripts\python.exe -m evaluation.run_benchmark --mode judge --auto-analyze --export-human-packet --output-dir outputs/benchmark_v10_heldout
```

*(Note: Before running `v10` `--mode heldout` or `--mode qa`, confirm with TV4 whether `LLM_*` / `BENCHMARK_LLM_*` should use Cerebras `gpt-oss-120b` or OpenAI `gpt-4.1-mini` so both machines share the exact same model and `v4.0-eval-w4-v10` code version).*
