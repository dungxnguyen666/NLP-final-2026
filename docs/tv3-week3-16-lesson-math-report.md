# TV3 Week 3 Report — 16-Lesson KNTT Toán 10 Math Verification, Plotter & Cross-Branch Integration Audit

**Branch:** `feat/validators-math` (synced with `origin/main`)  
**Benchmark Suite:** `tests/test_validators_16_lessons.py`  
**Textbook Grounding:** `data/cleaned_markdown/{T1,T2}/B*.md`, `data/chunks.jsonl` (100 chunks), `data/syllabus_index.json` (16 core lessons + 6 chapter reviews)

---

## 1. Overall 16-Lesson Verification Summary

All 72 curriculum-grounded benchmark tasks were extracted directly from worked examples, activities, and exercises across all **16 core lessons** (`B01`–`B27`) spanning Tiers A (`support`), B (`standard`), and C (`extension`), with every `source_chunk_id` verified against `data/chunks.jsonl`.

| Metric | Count | Rate | Formula / Notes |
|---|---:|---:|---|
| **Total Tasks Audited** | **72** | 100.00% | 4–5 realistic KNTT tasks per lesson across all 16 core lessons |
| **Supported — `PASS`** | **34** | 47.22% | All 34 clean verifiable tasks passed exact SymPy verification (100% precision) |
| **Supported — `FAIL` (Wrong-Answer Traps)** | **15** | 20.83% | **15 / 15 traps caught (100.00% detection rate)** across `B02`–`B27` |
| **Legitimate Out-of-Scope — `UNSUPPORTED`** | **23** | 31.94% | `verification=None`; strictly excluded from `PASS` |
| **Unexpected `ERROR` / Timeout** | **0** | **0.00%** | Zero runtime crashes, zero timeout errors (`timeout_ms=1000`) |
| **Verifier Coverage** | **49 / 72** | **68.06%** | `(PASS + FAIL) / Total` (all 9 whitelisted `MathVerificationSpec` types exercised) |
| **Consistency False Positives (`MATH_TASK_SPEC_MISMATCH`)** | **0 / 34** | **0.00%** | After fixing KNTT unbraced `\tfrac` and Vietnamese decimal commas |
| **Plotter Coverage (All Tasks)** | **23 / 72** | **31.94%** | Valid PNG bytes across all 4 chart families (`B02, B03, B04, B13, B14, B16, B17, B18`) |
| **Plotter Coverage (Supported Specs)** | **23 / 49** | **46.94%** | Remaining 26 non-plottable specs raise clean `ValueError` (0 unhandled crashes) |

### Real KNTT LaTeX / Vietnamese Hardening Applied During Audit
Benchmarking against authentic KNTT Toán 10 markdown uncovered two real parsing edge cases in `backend/math_verifier.py::check_tier_spec_consistency`, both fixed with regression tests in `tests/test_math_verifier.py`:
1. **Unbraced TeX fraction shorthand (`T2_B16_EX02`, `T2_B17_EX01`):** KNTT Tập 2 writes `I(-\tfrac12; \tfrac92)` and `-\tfrac32 x^2 + 9x - \tfrac{27}2`. Updated `_LATEX_FRAC_RE` so each argument accepts either `{...}` or a single digit, eliminating false-positive `MATH_TASK_SPEC_MISMATCH` while still catching true coordinate/coefficient contradictions.
2. **Vietnamese decimal commas (`T1_B04_EX01`, `T1_B12_EX01`, `T1_B14_EX01`):** KNTT Tập 1 writes `2,53 + 0,01 = 2,54`, `5,2`, `12,5%`. Updated `_extract_numeric_tokens` with `_VI_DECIMAL_TOKEN_RE` / `_VI_PERCENT_TOKEN_RE` / `_VI_COEFF_VAR_TOKEN_RE` (strictly guarded against comma-separated lists like `1,2,3` or `7, 8`).

---

## 2. Per-Lesson Breakdown (All 16 Core Lessons: `B01`–`B27`)

| Lesson | Title | Tasks Audited | Supported (PASS / FAIL) | UNSUPPORTED | Verifier Coverage % | Supported `problem_type`(s) | Plotter Support | Out-of-Scope Reason / Designer Guidance |
|---|---|---:|---:|---:|---:|---|---|---|
| **B01** | Mệnh đề | 4 | 0 (0 / 0) | 4 | 0.0% | — | None (0/0) | Pure logic, truth tables, implication/converse, $\forall$/$\exists$ quantifiers → **always `verification: null`**. |
| **B02** | Tập hợp và các phép toán trên tập hợp | 5 | 4 (3 / 1) | 1 | 80.0% | `finite_set`, `numeric_expression` | Number line (3/4) | Discrete sets (`finite_set`) & inclusion-exclusion arithmetic (`numeric_expression`) supported; **continuous real intervals** `(-2; 3]`, complements $C_{\mathbb{R}}$ → **`verification: null`** (note: `render_number_line_interval` exists as standalone plotter helper). |
| **B03** | Bất phương trình bậc nhất hai ẩn | 4 | 3 (2 / 1) | 1 | 75.0% | `linear_inequality_point` | Half-plane (3/3) | Point membership & half-plane shading verified/plotted; word-problem inequality modeling (`T1_B03_EXR01`) → **`verification: null`**. |
| **B04** | Hệ bất phương trình bậc nhất hai ẩn | 5 | 3 (2 / 1) | 2 | 60.0% | `linear_inequality_point`, `numeric_expression` | Half-plane (2/3) | Single-constraint point checks & objective evaluation $F(x_0; y_0)$ at a known vertex supported; **multi-inequality polygon LP optimization** → **`verification: null`**. |
| **B12** | Số gần đúng và sai số | 4 | 3 (2 / 1) | 1 | 75.0% | `numeric_expression` | None (0/3) | Exact error bounds $a \pm d$ & exact rational relative error $d/|a|$ supported; **rounding-to-precision rules** (`quy tròn theo độ chính xác d`) & approximate `≈` statements → **`verification: null`**. |
| **B13** | Các số đặc trưng đo xu thế trung tâm | 5 | 3 (2 / 1) | 2 | 60.0% | `sample_stats` | Bar + Boxplot (3/3) | Mean $\bar{x}$ and median $M_e$ verified/plotted; **mode ($M_o$)**, **quartiles ($Q_1, Q_3$)**, qualitative outlier analysis → **`verification: null`**. |
| **B14** | Các số đặc trưng đo độ phân tán | 5 | 3 (2 / 1) | 2 | 60.0% | `sample_stats`, `numeric_expression` | Bar + Boxplot (1/3) | Mean step (`sample_stats`) and explicit rational variance/IQR arithmetic (`numeric_expression`) supported; **standard deviation $\sqrt{s^2}$**, raw-sample IQR, $1.5\Delta_Q$ outlier detection → **`verification: null`**. |
| **B15** | Hàm số | 5 | 3 (2 / 1) | 2 | 60.0% | `numeric_expression` | None (0/3) | Point evaluation $f(x_0)$ supported; **domain intervals $D$** ($\sqrt{2x-4}$, $1/(x-1)$) & **monotonicity from general graphs** → **`verification: null`**. |
| **B16** | Hàm số bậc hai | 5 | 4 (3 / 1) | 1 | 80.0% | `quadratic_vertex`, `quadratic_roots` | Parabola (4/4) | Vertex $I(-b/(2a); -\Delta/(4a))$ & rational $Ox$ intercepts verified/plotted; **irrational roots** ($\Delta$ non-square, e.g. $y=-2x^2+2x+3$) & monotonicity intervals → **`verification: null`**. |
| **B17** | Dấu của tam thức bậc hai | 5 | 4 (3 / 1) | 1 | 80.0% | `quadratic_roots` | Parabola (4/4) | Rational roots ($\Delta>0$, $\Delta=0$ double root, $\Delta<0$ empty `[]`) verified/plotted; **quadratic inequality interval solutions** & parameter $m$ discussion → **`verification: null`**. |
| **B18** | Phương trình quy về phương trình bậc hai | 4 | 3 (2 / 1) | 1 | 75.0% | `quadratic_roots` | Parabola (3/3) | Candidate roots of the squared quadratic consequence equation supported; **full radical equation solving with extraneous-root filtering** ($L(x)\ge 0$) → **`verification: null`**. |
| **B23** | Quy tắc đếm | 4 | 3 (2 / 1) | 1 | 75.0% | `numeric_expression` | None (0/3) | Explicit addition/multiplication expressions (`4 * 3`, `3 * 2 + 4`) supported; **tree diagrams & multi-case verbal reasoning** → **`verification: null`**. |
| **B24** | Hoán vị, chỉnh hợp và tổ hợp | 5 | 4 (3 / 1) | 1 | 80.0% | `combinatorics` | None (0/4) | Single $P_n$, $A_n^k$, $C_n^k$ ($0\le k\le n\le 100$) verified; **composite multi-term sums** like $C_6^2 C_4^1 + C_6^1 C_4^2$ → **`verification: null`** (unless decomposed into explicit arithmetic `numeric_expression`). |
| **B25** | Nhị thức Newton | 4 | 3 (2 / 1) | 1 | 75.0% | `binomial_term` | None (0/3) | Single term coefficient $C_n^k a^{n-k} b^k$ ($0\le k\le n\le 20$) verified; **full polynomial expansion strings** `(2x-1)^4 = 16x^4 - ...` → **`verification: null`**. |
| **B26** | Biến cố và định nghĩa cổ điển của xác suất | 4 | 3 (2 / 1) | 1 | 75.0% | `classical_probability` | None (0/3) | Exact $n(A)/n(\Omega)$ rational probability verified; **sample space $\Omega$ enumeration**, complement event definitions & small-probability principle → **`verification: null`**. |
| **B27** | Thực hành tính xác suất theo định nghĩa cổ điển | 4 | 3 (2 / 1) | 1 | 75.0% | `classical_probability` | None (0/3) | Exact classical probability after computing $n(A)$ and $n(\Omega)$ verified; **tree diagrams & complement-rule proofs** → **`verification: null`**. |
| **TOTAL** | **All 16 Core Lessons** | **72** | **49 (34 / 15)** | **23** | **68.06%** | **All 9 whitelisted specs** | **23 / 49 (46.94%)** | **0% ERROR; 100% trap detection (15/15); 0% mismatch FP** |

---

## 3. Cross-Module Integration Verification (TV2 / TV4 / TV5)

After syncing `origin/main` into `feat/validators-math`, all cross-branch contracts and full offline regression suites were verified end-to-end:

### 3.1 TV2 (`backend/agents/designer.py`, `backend/graph.py`)
- **Single-pass validator + math bridge:** `backend/graph.py::_review` (line 238) calls `validators.run_validators_with_math(plan, spec, context)`, capturing both `hard_issues` and `math_results` in one pass with **zero double SymPy calls**.
- **Coupled math repair unlocking:** `backend/agents/designer.py` handles TV3's three math codes (`MATH_VERIFICATION_FAILED`, `MATH_VERIFICATION_ERROR`, `MATH_TASK_SPEC_MISMATCH`) by unlocking `tiers.<idx>.verification`, `tiers.<idx>.answer`, and (for mismatch) `tiers.<idx>.task` simultaneously so local patches stay coherent.
- **Draft prompt alignment:** `DRAFT_PROMPT` (line 32) explicitly lists all 9 whitelisted `problem_type`s and instructs `verification = null` for conceptual/proof/open tasks.
- **All 6 chapters E2E verified:** `test_end_to_end_run_validators_with_math_all_6_chapters` confirmed clean 0-critical/0-major validation across Chapters I (`B02`), II (`B03`), V (`B13`), VI (`B16`), VIII (`B24`), and IX (`B27`) using real `data/chunks.jsonl` + `data/syllabus_index.json`, including chapter review chunks (`T1_C01_EXR01`..`T2_C09_EXR01`), `map_citation_pages`, and `SCOPE_KEYWORD_WARNING` (`severity="major"`).

### 3.2 TV4 (`backend/exporter.py`)
- **Plotter invocation contract:** `backend/exporter.py::render_plan_plot_images` (lines 463–493) filters specs to `_PLOTTABLE_SPEC_TYPES` (`QuadraticVertexSpec`, `QuadraticRootsSpec`, `FiniteSetSpec`, `SampleStatsSpec`, `LinearInequalityPointSpec`), deduplicates quadratic curves by exact rational `(a, b, c)`, calls `plotter.render_plot(spec)`, and safely logs/skips any `ValueError`.
- **Teacher-only isolation:** Auto-rendered plots are included only when `include_answers and auto_render_plots` (strictly zero answer/plot leakage in student DOCX/PDF exports).
- **Verified behavior:** All 23 plottable specs in the 16-lesson benchmark produce valid PNG images (`> 2 KB`), and all 26 non-plottable supported specs raise clean `ValueError`.

### 3.3 TV5 (`evaluation/baselines.py`, `evaluation/analyze_results.py`)
- **Metric alignment verified:**
  - `evaluation/analyze_results.py` (lines 475–478) computes:
    - `verifier_coverage_rate = (pass + fail + error) / total_tasks`
    - `verified_answer_correctness = pass / (pass + fail)` (strictly excluding `UNSUPPORTED` and `ERROR`)
    - `unsupported_rate = unsupported / total_tasks`
    - `error_rate = error / total_tasks`
  - `SCOPE_KEYWORD_WARNING` (`severity="major"`) is tracked separately as `regex_scope_flag_rate` (line 335), never conflated with `confirmed_out_of_scope_rate` or blocking hard errors.
- **Advisory Optimization for TV5 (Avoiding Double SymPy Calls & Code Alignment):**
  1. **Double SymPy call in B1–B4 & fallback B5:** When `deps.run_graph_fn` is not injected, `evaluation/baselines.py` calls `fallback_validate_plan(...)` (which invokes `validators.run_validators(...)` -> internally calls `verify_plan_math(plan)`) and then immediately calls `fallback_verify_plan_math(plan, deps)` (lines 989–990, 1092–1093, 1206–1207, 1567–1568, 1694–1695). Switching those call sites to `validators.run_validators_with_math(plan, spec, context)` when no custom `validator_fn`/`math_verifier_fn` is injected eliminates redundant SymPy invocations by 50%.
  2. **Minor issue-code alignment check in `analyze_results.py`:** Lines 323 and 329 check `"BUFFER_TOO_SMALL"` and `"OBJECTIVE_NOT_FOUND"` (from TV5's fallback validator), whereas TV3 emits `"INSUFFICIENT_BUFFER"` and `"UNKNOWN_OBJECTIVE_ID"`. Note that `TIME_BUDGET_EXCEEDED` and `UNCOVERED_OBJECTIVE` already match identically; adding `"INSUFFICIENT_BUFFER"` / `"UNKNOWN_OBJECTIVE_ID"` to those two checks in `analyze_results.py` will keep sub-metric breakdown 100% consistent when TV3 validators run.

---

## 4. Pilot 24 Guidance for TV2 Designer (Keeping `ERROR` / `FAIL` Noise Near 0%)

To keep SymPy `ERROR` = 0% and prevent spurious `FAIL` / `MATH_TASK_SPEC_MISMATCH` during Pilot 24 live LLM runs:

1. **Lessons/patterns that MUST keep `verification: null`:**
   - **B01:** All proposition, truth-value, negation, implication/converse, and quantifier ($\forall, \exists$) exercises.
   - **B02:** Continuous real intervals `[a; b]`, `(a; b)`, `(-∞; b]` and complements $C_{\mathbb{R}}$ (use `FiniteSetSpec` **only** for discrete finite sets).
   - **B04:** Full multi-inequality polygon LP optimization (use `LinearInequalityPointSpec` only for checking 1 constraint at 1 point, or `NumericExpressionSpec` for evaluating $F(x_0; y_0)$ at a known vertex).
   - **B12:** Rounding-by-precision rules (`quy tròn`) and approximate decimal comparisons (`≈`).
   - **B13 / B14:** Mode ($M_o$), quartiles ($Q_1, Q_3$), IQR from raw unsorted samples, standard deviation $\sqrt{s^2}$, and $1.5\Delta_Q$ outlier classification.
   - **B15:** Function domain sets ($D = [2; +\infty)$, $\mathbb{R} \setminus \{1\}$) and monotonicity intervals.
   - **B16 / B17:** Quadratic equations with **irrational roots** ($\Delta > 0$ non-square, since `QuadraticRootsSpec.expected_roots` only accepts exact `NumberLike` rationals), quadratic inequality solution intervals, and parameter-$m$ discussions.
   - **B18:** Full radical equations where extraneous roots are discarded (only use `QuadraticRootsSpec` if the task explicitly asks for *all candidate roots* of the squared quadratic equation; otherwise `verification: null`!).
   - **B23 / B24 / B25 / B26 / B27:** Tree diagrams, multi-case verbal counting, full polynomial expansions `(ax+b)^n = ...`, composite combinatorics sums (unless written as pure arithmetic `numeric_expression`), and sample-space description tasks.
2. **Parameter hygiene for supported specs:**
   - `QuadraticRootsSpec`: Ensure `expected_roots` contains **exact rational** values (`int`, `float`, or `"p/q"` string) and includes all real roots of `a*x^2 + b*x + c = 0` (empty list `[]` when $\Delta < 0$).
   - `BinomialTermSpec`: Follow KNTT convention $C_n^k \cdot a^{n-k} \cdot b^k$ (`0 <= k <= n <= 20`).
   - `NumericExpressionSpec`: Pure arithmetic only (`0-9 + - * / ** ( ) .`), **never** include variables (`x`), `sqrt(...)`, `C(n,k)`, or `=` signs in `expression`.
   - `FiniteSetSpec` (when plotting is desired): Use numeric elements (`int` or rational strings); string labels like `{"a", "b"}` verify cleanly in `math_verifier` but are intentionally non-plottable on the real number line.
