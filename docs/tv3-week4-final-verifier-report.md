# TV3 Week 4 Final Report — Comprehensive Verification, Security Audit, `UNSUPPORTED` Manual Audit & Code Freeze Sign-Off

**Role / Owner:** TV3 (`validators-math` — `backend/validators.py`, `backend/math_verifier.py`, `backend/plotter.py`)  
**Branch:** `feat/tv3-week4-final` (branched cleanly from `origin/main` at `3f82ca9`, 2026-12-24)  
**Corpus Grounding:** `data/chunks.jsonl` (**100 chunks**), `data/syllabus_index.json` (**16 core lessons + 6 chapter reviews = 22 units**), `data/cleaned_markdown/{T1,T2}/*.md`  
**Status:** **CODE FREEZE READY (PASS)**

---

## 1. Executive Summary & Code Freeze Sign-Off (TV3)

All TV3 deterministic validators, SymPy mathematical verifiers, and Matplotlib chart renderers have passed full Week 4 comprehensive stress-testing, adversarial/security auditing, cross-branch contract verification (TV2 / TV4 / TV5), and full offline repository regression on top of `origin/main` (`3f82ca9`).

| Verification Gate | Result | Measured Evidence |
|---|---|---|
| **Branch & Ownership Isolation** | **PASS** | Only TV3-owned files touched (`backend/validators.py`, `backend/math_verifier.py`, TV3 tests, and this report); zero modifications to TV1/TV2/TV4/TV5 files |
| **TV3 + Step 0 Contract Suite** | **370 passed, 0 failed, 0 skipped** | `test_validators.py` (29), `test_validators_16_lessons.py` (130), `test_validators_week4_comprehensive.py` (79), `test_math_verifier.py` (42), `test_plotter.py` (43), `test_step0_contracts.py` (47) |
| **Full Offline Repository Suite** | **607 passed, 0 failed, 1 skipped** | 100% pass across all 19 offline test suites (1 optional `live_api` retrieval test skipped offline) |
| **AST Static Security Audit** | **PASS (0 forbidden calls)** | Zero calls to `eval`, `exec`, builtin `compile`, `__import__`, `sympify`, `os.system`, `subprocess.*`, or `importlib.import_module` across `validators.py`, `math_verifier.py`, `plotter.py` |
| **Determinism & Pyplot Leak Guard** | **PASS (100% identical, 0 leaks)** | Byte-identical issue & math outputs across repeated runs over all 9 `problem_type`s; `matplotlib.pyplot.get_fignums() == []` after every chart render |
| **Validator + SymPy Latency (`run_validators_with_math`)** | **p50 = 1.01 ms / p95 = 1.41 ms** | Full 3-tier `B16` plan across 30 runs (max `1.42 ms`, well under 1000 ms budget) |
| **Deterministic Plotter Latency (`render_plot`)** | **p50 = 121.40 ms / p95 = 159.79 ms** | 20 runs across all 5 plottable spec types / 4 plot families (max `186.27 ms`; every PNG > 5 KB with valid `\x89PNG` header) |
| **Week 4 Real Edge-Case Fixes** | **2 bugs found & fixed** | (1) `validators.py::_CHUNK_LESSON_RE` now matches real chapter-review activity chunk `T2_C09_ACT01` → `C09_REV` (**100/100** corpus chunks parse accurately); (2) `math_verifier.py::_verify_linear_inequality_point` now rejects degenerate `a = 0, b = 0` with `status="ERROR"` (matching KNTT B03 definition and `plotter.py`) |

---

## 2. Comprehensive Verifier & Plotter Metrics Summary

### Part A — Real Pilot 24 / Benchmark 120 Results (Repository Status as of 2026-12-24)

As of `origin/main` (`3f82ca9`, 2026-12-24), TV5 has merged the complete evaluation harness (`evaluation/baselines.py`, `evaluation/run_benchmark.py`, `evaluation/analyze_results.py`, `evaluation/judge.py`) and offline verification tests (`tests/test_evaluation.py`), **but no live Pilot 24 or Benchmark 120 JSONL result files (`evaluation/results/*.jsonl`) have been committed to the repository yet.**

**Available Live E2E Reference Telemetry (from TV4's `docs/tv4-week4-ui-export-demo-report.md`):**
- **Tập 2 · `B16` (`openai/gpt-oss-120b`, live Chrome E2E):** `VERIFIED` · `SymPy: 3/3 PASS (100%)` · `0 ERROR` · `3` Matplotlib plots embedded cleanly in Teacher DOCX/PDF (`0` in Student exports).
- **Tập 1 · `B03` (`openai/gpt-oss-120b`, live Chrome E2E):** `NEEDS_REVIEW` safety net validated cleanly — caught `TIME_BUDGET_EXCEEDED` (`50 + 5 = 55 > 45` min) and `9` `MATH_VERIFICATION_UNSUPPORTED` (LLM left `verification: null` on all tiers) with `0` crashes and `0` false `PASS`.

**One-Command Live Benchmark Verifier & Validator Summary (Ready for TV5 `evaluation/results/*.jsonl`):**  
Immediately after TV5 commits `evaluation/results/*.jsonl`, run the command below from the repo root to generate per-baseline (`B1`–`B5`) and per-lesson tables for `Verifier Coverage`, `Answer Correctness`, `UNSUPPORTED` rate, `ERROR` rate, `Hard Constraint Pass Rate`, `Citation Existence`, and `SCOPE_KEYWORD_WARNING` rate:

```powershell
.venv\Scripts\python.exe -c "import json, glob; from collections import defaultdict; files = sorted(glob.glob('evaluation/results/*.jsonl')); by_b = defaultdict(lambda: defaultdict(int)); [ (by_b[r.get('baseline','?')].__setitem__('runs', by_b[r.get('baseline','?')]['runs']+1), by_b[r.get('baseline','?')].__setitem__('hard_pass', by_b[r.get('baseline','?')]['hard_pass'] + int(r.get('plan') is not None and not any(i.get('severity')=='critical' for i in r.get('final_hard_issues',[])))), by_b[r.get('baseline','?')].__setitem__('scope_flag', by_b[r.get('baseline','?')]['scope_flag'] + int(any(i.get('code')=='SCOPE_KEYWORD_WARNING' for i in r.get('final_hard_issues',[])))), [by_b[r.get('baseline','?')].__setitem__('m_'+m.get('status','ERROR'), by_b[r.get('baseline','?')]['m_'+m.get('status','ERROR')]+1) for m in r.get('final_math_results',[])]) for f in files for line in open(f, encoding='utf-8') if line.strip() for r in [json.loads(line)] if 'baseline' in r ]; print('Baseline | Runs | HardPass% | ScopeFlag% | Cov(P+F)/T | Acc P/(P+F) | Unsup% | Err%'); [print(f'{b:8s} | {d[\"runs\"]:4d} | {100*d[\"hard_pass\"]/max(1,d[\"runs\"]):8.1f}% | {100*d[\"scope_flag\"]/max(1,d[\"runs\"]):9.1f}% | {100*(d[\"m_PASS\"]+d[\"m_FAIL\"])/max(1,d[\"m_PASS\"]+d[\"m_FAIL\"]+d[\"m_UNSUPPORTED\"]+d[\"m_ERROR\"]):9.1f}% | {100*d[\"m_PASS\"]/max(1,d[\"m_PASS\"]+d[\"m_FAIL\"]):10.1f}% | {100*d[\"m_UNSUPPORTED\"]/max(1,d[\"m_PASS\"]+d[\"m_FAIL\"]+d[\"m_UNSUPPORTED\"]+d[\"m_ERROR\"]):5.1f}% | {100*d[\"m_ERROR\"]/max(1,d[\"m_PASS\"]+d[\"m_FAIL\"]+d[\"m_UNSUPPORTED\"]+d[\"m_ERROR\"]):4.1f}%') for b, d in sorted(by_b.items())]"
```

---

### Part B — Deterministic 22-Unit KNTT Verification Suite (`16 Core Lessons + 6 Chapter Reviews = 90 Authentic Tasks`)

Combining `tests/test_validators_16_lessons.py` (**72 tasks** across `B01`–`B27`) and `tests/test_validators_week4_comprehensive.py` (**18 tasks** across `C01_REV`–`C09_REV`) gives a **90-task authentic KNTT Toán 10 verification benchmark** covering **100% of the 22 syllabus units**, **100% of the 9 whitelisted `problem_type`s**, and **100% of the 4 deterministic plot families**:

| Aggregate Metric | Count | Rate | Formula / Verification Guarantee |
|---|---:|---:|---|
| **Total KNTT Tasks Audited (22 Units)** | **90** | 100.00% | 72 tasks across 16 core lessons (`B01`–`B27`) + 18 tasks across 6 chapter reviews (`C01_REV`–`C09_REV`) |
| **Supported — Clean `PASS`** | **40** | 44.44% | **40 / 40 (100.00%)** verified exact via SymPy rational arithmetic |
| **Supported — Wrong-Answer Traps (`FAIL`)** | **21** | 23.33% | **21 / 21 (100.00%)** trap detection recall across all 9 `problem_type`s |
| **Legitimate `UNSUPPORTED` (`verification=None`)** | **29** | 32.22% | **0 / 29** ever counted as `PASS`; emits `minor` `MATH_VERIFICATION_UNSUPPORTED` |
| **Unexpected `ERROR` / Timeout** | **0** | **0.00%** | Zero runtime crashes, zero timeout errors (`timeout_ms=1000`) |
| **Verifier Coverage `(PASS + FAIL) / Total`** | **61 / 90** | **67.78%** | All 9 whitelisted P0/P1 `MathVerificationSpec` types covered |
| **Consistency False Positives (`MATH_TASK_SPEC_MISMATCH`)** | **0 / 40** | **0.00%** | Clean on KNTT unbraced `\tfrac`, LaTeX `\frac`/`\dfrac`, and Vietnamese decimal commas (`2,53`, `12,5%`) |
| **Plotter Coverage (All 90 Tasks)** | **29 / 90** | **32.22%** | Every plottable task renders valid PNG (> 5 KB, 0 leaked pyplot figures) |
| **Plotter Coverage (Supported 61 Specs)** | **29 / 61** | **47.54%** | Remaining 32 non-plottable supported specs raise clean `ValueError` (0 crashes) |

#### Per-`problem_type` & Per-Plot-Family Breakdown (`61` Supported Specs + `29` `UNSUPPORTED`)

| `problem_type` (Tier) | Total | `PASS` | `FAIL` Traps Caught | `ERROR` | Plotter Family | Plotted (`PNG` OK) | Grounded KNTT Units |
|---|---:|---:|---:|---:|---|---:|---|
| `quadratic_vertex` (P0) | 4 | 3 | 1 (100%) | 0 | Parabola | 4 / 4 | `B16`, `C06_REV` |
| `quadratic_roots` (P0) | 9 | 6 | 3 (100%) | 0 | Parabola | 9 / 9 | `B16`, `B17`, `B18`, `C06_REV` |
| `combinatorics` (P0) | 5 | 3 | 2 (100%) | 0 | *None (ValueError)* | 0 / 5 | `B24`, `C08_REV` |
| `numeric_expression` (P0) | 15 | 10 | 5 (100%) | 0 | *None (ValueError)* | 0 / 15 | `B02`, `B04`, `B12`, `B14`, `B15`, `B23`, `C01_REV`, `C02_REV` |
| `finite_set` (P1) | 4 | 2 | 2 (100%) | 0 | Number Line | 4 / 4 | `B02`, `C01_REV` |
| `binomial_term` (P1) | 4 | 3 | 1 (100%) | 0 | *None (ValueError)* | 0 / 4 | `B25`, `C08_REV` |
| `sample_stats` (P1) | 6 | 4 | 2 (100%) | 0 | Freq. Bar + Boxplot | 6 / 6 | `B13`, `B14`, `C05_REV` |
| `classical_probability` (P1) | 8 | 5 | 3 (100%) | 0 | *None (ValueError)* | 0 / 8 | `B26`, `B27`, `C09_REV` |
| `linear_inequality_point` (P1) | 6 | 4 | 2 (100%) | 0 | Half-Plane | 6 / 6 | `B03`, `B04`, `C02_REV` |
| *`UNSUPPORTED` (`None`)* | *29* | *—* | *—* | *0* | *None* | *0 / 29* | *All 22 units (audited in Section 3)* |
| **TOTAL** | **90** | **40** | **21** | **0** | **4 Plot Families** | **29 / 61 (47.54%)** | **22 / 22 KNTT Units** |

---

## 3. Manual Audit of `UNSUPPORTED` Math Samples (Mandatory Week 4 TV3 Deliverable)

All **29 representative `UNSUPPORTED` KNTT Toán 10 items** spanning every core lesson (`B01`–`B27`) and chapter review (`C01_REV`–`C09_REV`) were manually audited and mathematically verified by hand. Each item is classified into one of three transparent boundary categories:

- **Cat 1 — Legitimately Out-of-Verifier-Scope by V4.0 Design:** Logic/proofs, natural-language word-problem formulation, general graph reading, tree diagrams, and qualitative/experiential explanations that should remain under **Critic + Human Teacher review** rather than symbolic computation.
- **Cat 2 — Known Bounded-Schema Gaps:** Quantitative algebra/statistics tasks whose answer is mathematically checkable, but intentionally excluded from V4.0's 9 whitelisted specs to keep the verifier strictly deterministic and free of `eval`/`sympify`.
- **Cat 3 — Prompt / Extraction Gaps (Live LLM Runs):** Verifiable tasks where the Designer LLM leaves `verification: null` despite a matching whitelisted spec.

### Category Summary (29 Audited `UNSUPPORTED` KNTT Items)

| Category | Count | Share (%) | Handling Strategy |
|---|---:|---:|---|
| **(1) Legitimately Out-of-Verifier-Scope by V4.0 Design** | **12** | **41.38%** | Keep `verification: null`; route to Critic 4-perspective audit + teacher review |
| **(2) Known Bounded-Schema Gaps** | **17** | **58.62%** | Keep `verification: null` in V4.0 (prevent false `ERROR`/`FAIL`); document as V4.1+ typed-schema candidates |
| **(3) Prompt / Extraction Gaps (Deterministic Suite)** | **0** | **0.00%** | *Note:* Live Chrome E2E `B03` run observed `9/9` `verification: null` from `openai/gpt-oss-120b`; TV2/TV5 should track Cat 3 specifically in Pilot 24 / Benchmark 120 |
| **TOTAL AUDITED `UNSUPPORTED` SAMPLES** | **29** | **100.00%** | **29 / 29 (100%) manually verified mathematically correct** |

### Detailed Manual Audit Table (All 29 `UNSUPPORTED` Samples Across 22 KNTT Units)

| Sample ID | Lesson & Source Chunk | Task Summary | Why `UNSUPPORTED` (Category) | Manual Mathematical Verification | Recommended Handling |
|---|---|---|---|---|---|
| `B01-01` | `B01` · `T1_B01_ACT01` | Classify 4 Vietnamese sentences (true prop, false prop, predicate, question) | **Cat 1:** Natural-language propositional logic classification | **Verified Correct:** (1) True ($5$ prime), (2) Predicate ($n$), (3) Question (not prop), (4) False ($2+3=5\ne 6$) | **Critic + Human** (never add to SymPy) |
| `B01-02` | `B01` · `T1_B01_EX01` | State converse $Q \Rightarrow P$ (rhombus vs perpendicular diagonals) & equivalence | **Cat 1:** Geometric implication & counterexample reasoning | **Verified Correct:** Converse false (kite has $\perp$ diagonals without being a rhombus) $\Rightarrow P \not\Leftrightarrow Q$ | **Critic + Human** |
| `B01-03` | `B01` · `T1_B01_EX02` | Truth value & negation of $\forall x \in \mathbb{R}, x^2 + 1 > 0$ | **Cat 1:** First-order quantifier logic ($\forall / \exists$) | **Verified Correct:** $x^2 \ge 0 \Rightarrow x^2+1 \ge 1 > 0$ (True); negation $\exists x \in \mathbb{R}, x^2+1 \le 0$ (False) | **Critic + Human** |
| `B01-04` | `B01` · `T1_B01_EXR01` | Formalize "$\exists n \in \mathbb{N}, n^2 = 5$", negate, judge truth | **Cat 1:** Quantifier formalization & number-theory proof | **Verified Correct:** $2^2=4 < 5 < 9=3^2$, no $n \in \mathbb{N}$ satisfies $n^2=5$ (False); negation $\forall n \in \mathbb{N}, n^2 \ne 5$ (True) | **Critic + Human** |
| `B02-05` | `B02` · `T1_B02_EXR01` | Operations & complement $C_{\mathbb{R}}$ on continuous intervals $A=(-2;3], B=[1;5)$ | **Cat 2:** `FiniteSetSpec` only handles discrete finite sets, not real intervals | **Verified Correct:** $A\cap B=[1;3]$, $A\cup B=(-2;5)$, $A\setminus B=(-2;1)$, $C_{\mathbb{R}}(A\cup B)=(-\infty;-2]\cup[5;+\infty)$ | **Future Schema (V4.1):** `RealIntervalOpSpec` (plotter helper already exists) |
| `B03-04` | `B03` · `T1_B03_EXR01` | Model car-rental word problem (weekday vs weekend) as linear inequality | **Cat 1:** Natural-language word-problem modeling into $ax+by \le c$ | **Verified Correct:** Fixed cost $5(900)+2(1500)=7500$k; remaining $14000-7500=6500$k $\Rightarrow 8x+10y \le 6500, x,y \ge 0$ | **Critic + Human** |
| `B04-04` | `B04` · `T1_B04_EX01` | Find feasible polygon $OABC$ vertices & $\max F(x;y)=3.5x+2y$ over 4 inequalities | **Cat 2:** `LinearInequalityPointSpec` checks 1 inequality at 1 point; no polygon LP solver | **Verified Correct:** Vertices $O(0;0), A(0;100), B(20;80), C(60;0)$; $F=0, 200, 230, 210 \Rightarrow \max F = 230$ at $B(20;80)$ | **Future Schema (V4.1):** `LinearProgram2DSpec` (decompose vertex check via `NumericExpressionSpec` in V4.0) |
| `B04-05` | `B04` · `T1_B04_EXR01` | Exercise 2.6 beef/pork nutrition word problem → LP system + min cost | **Cat 1:** Complex multi-constraint real-world modeling + LP optimization | **Verified Correct:** $800x+600y \ge 900$, $200x+400y \ge 400$, $0 \le x \le 1.6, 0 \le y \le 1.1$ correctly captures protein/lipid/supply limits | **Critic + Human** |
| `B12-04` | `B12` · `T1_B12_THM01` | Round $a=581268$ by KNTT precision rule $d=200$ & explain place value | **Cat 2:** KNTT rounding-to-precision rule (`quy tròn`) not in `NumericExpressionSpec` | **Verified Correct:** First nonzero digit of $d=200$ is hundreds $\Rightarrow$ round $a$ to thousands $\Rightarrow 581000$ ($|581268-581000|=268$) | **Future Schema (V4.1):** `PrecisionRoundingSpec` + **Critic** for explanation |
| `B13-04` | `B13` · `T1_B13_DEF02` | Compute quartiles $Q_1, Q_2, Q_3$ of 20 cereals & explain 25% partition | **Cat 2:** `SampleStatsSpec` supports `mean`/`median` only, not `quartiles` | **Verified Correct:** For KNTT $n=20$ sodium table, $Q_2=180$ (avg of 10th/11th), $Q_1=135$, $Q_3=205$; splits data into 4 quarters | **Future Schema (V4.1):** Extend `SampleStatsSpec.metric` with `quartiles` |
| `B13-05` | `B13` · `T1_B13_EXR01` | Find mode $M_o$ of V-League stadiums & analyze sensitivity to Mỹ Đình outlier | **Cat 2:** `SampleStatsSpec` lacks `mode` & qualitative outlier comparison | **Verified Correct:** Mode $M_o=20120$; removing outlier $37546$ lowers $\bar{x}$ sharply while $M_e, M_o$ remain robust | **Future Schema (V4.1):** `mode` metric + **Critic** for sensitivity reasoning |
| `B14-04` | `B14` · `T1_B14_EXR01` | Compute range $R$, IQR $\Delta_Q$, and std $s=\sqrt{s^2} \approx 0.49$ kg (10 newborns) | **Cat 2:** `SampleStatsSpec` lacks `range`/`iqr`/`variance`/`std` & irrational $\sqrt{\cdot}$ | **Verified Correct:** KNTT population-style divisor $n$: $R=x_{\max}-x_{\min}$, $\Delta_Q=Q_3-Q_1$, $s=\sqrt{s^2} \approx 0.49$ kg | **Future Schema (V4.1):** Extend `SampleStatsSpec` with `variance`/`iqr` (rational) |
| `B14-05` | `B14` · `T1_B14_THM01` | Apply $Q_1 - 1.5\Delta_Q$ / $Q_3 + 1.5\Delta_Q$ outlier rule to 15-country dataset | **Cat 2:** No quartile-fence outlier-detection spec in V4.0 | **Verified Correct:** Exact KNTT Tukey fence criteria $[Q_1-1.5\Delta_Q; Q_3+1.5\Delta_Q]$ properly flag values strictly outside bounds | **Future Schema (V4.1):** `OutlierFenceSpec` |
| `B15-04` | `B15` · `T2_B15_EX01` | Find domains of $y=\sqrt{2x-4}$ and $y=1/(x-1)$ | **Cat 2:** Symbolic function domain solver not in V4.0 | **Verified Correct:** $2x-4 \ge 0 \Leftrightarrow x \ge 2 \Rightarrow D=[2;+\infty)$; $x-1 \ne 0 \Rightarrow D=\mathbb{R}\setminus\{1\}$ | **Future Schema (V4.1):** `FunctionDomainSpec` |
| `B15-05` | `B15` · `T2_B15_THM01` | Sketch graph & read monotonicity intervals of $y=-\frac{1}{2}x^2$ | **Cat 1:** Qualitative graph reading & monotonicity intervals | **Verified Correct:** $a=-\frac{1}{2}<0$, vertex $(0;0)$ $\Rightarrow$ increasing on $(-\infty;0)$, decreasing on $(0;+\infty)$ | **Critic + Human** |
| `B16-05` | `B16` · `T2_B16_EXR01` | Monotonicity & irrational $Ox$-intercepts of $y=-2x^2+2x+3$ | **Cat 2:** `QuadraticRootsSpec.expected_roots` accepts exact `NumberLike` rationals only (non-square $\Delta=28$) | **Verified Correct:** Vertex $x_I=\frac{1}{2}$, $a=-2<0$ (inc $(-\infty;\frac{1}{2})$, dec $(\frac{1}{2};+\infty)$); roots $\frac{-2\pm\sqrt{28}}{-4}=\frac{1\pm\sqrt{7}}{2}$ | **Future Schema (V4.1):** Allow structured quadratic surd `(p, q, d)` for $(p\pm q\sqrt{d})/r$ |
| `B17-05` | `B17` · `T2_B17_EXR01` | Solve quadratic inequality $x^2 - 2x - 1 < 0$ as real interval | **Cat 2:** No quadratic-inequality interval spec or irrational endpoints | **Verified Correct:** Roots $1\pm\sqrt{2}$, $a=1>0$ $\Rightarrow$ negative strictly inside $(1-\sqrt{2}; 1+\sqrt{2})$ | **Future Schema (V4.1):** `QuadraticInequalitySpec` |
| `B18-04` | `B18` · `T2_B18_EXR01` | Solve radical equation $\sqrt{6x^2+13x+13}=2x+4$ with extraneous-root check | **Cat 2:** `QuadraticRootsSpec` returns all squared-equation roots, not condition-filtered roots | **Verified Correct:** Squaring gives $6x^2+13x+13=4x^2+16x+16 \Leftrightarrow 2x^2-3x-3=0$ ($x=\frac{3\pm\sqrt{33}}{4}$); both satisfy $2x+4 \ge 0$ | **Future Schema (V4.1):** `RadicalQuadraticEqSpec` (use `QuadraticRootsSpec` in V4.0 only for candidate roots) |
| `B23-04` | `B23` · `T2_B23_EXR01` | Draw tree diagram (3 shirts × 2 pants) & justify multiplication vs addition rule | **Cat 1:** Diagrammatic enumeration & conceptual rule justification | **Verified Correct:** 3 shirt branches × 2 pant sub-branches = 6 outcomes; sequential stages require multiplication rule | **Critic + Human** |
| `B24-05` | `B24` · `T2_B24_EXR01` | Choose 3 students from 6 boys & 4 girls with both genders: $C_6^2 C_4^1 + C_6^1 C_4^2$ | **Cat 2:** `CombinatoricsSpec` verifies a single $C/A/P$ term, not composite multi-term sums | **Verified Correct:** $C_6^2 C_4^1 + C_6^1 C_4^2 = 15\cdot 4 + 6\cdot 6 = 60 + 36 = 96$ (equals $C_{10}^3 - C_6^3 - C_4^3 = 120-20-4=96$) | **Future Schema (V4.1):** `CombinatoricsExprSpec` (or decompose into `NumericExpressionSpec` in V4.0) |
| `B25-04` | `B25` · `T2_B25_THM01` | Full polynomial expansion of $(2x-1)^4$ in descending powers of $x$ | **Cat 2:** `BinomialTermSpec` verifies one $k$-th term coefficient, not full polynomial string | **Verified Correct:** $16x^4 - 32x^3 + 24x^2 - 8x + 1$ ($C_4^k 2^{4-k}(-1)^k$ for $k=0..4$: $16,-32,24,-8,1$) | **Future Schema (V4.1):** `BinomialFullExpansionSpec` (vector of $n+1$ coeffs) |
| `B26-04` | `B26` · `T2_B26_DEF01` | Enumerate $\Omega$, complement $\overline{A}$ (2 coins), explain small-probability principle | **Cat 1:** Symbolic sample-space description & conceptual probability principle | **Verified Correct:** $\Omega=\{SS,SN,NS,NN\}$ ($n(\Omega)=4$), $\overline{A}=\{NN\}$; small-probability principle correctly stated | **Critic + Human** |
| `B27-04` | `B27` · `T2_B27_ACT01` | Draw coin + die tree diagram (12 outcomes) & explain equiprobability | **Cat 1:** Tree diagram construction & equiprobability justification | **Verified Correct:** 2 balanced coin branches × 6 balanced die branches = 12 equally likely outcomes ($1/12$ each) | **Critic + Human** |
| `C01_REV-03` | `C01_REV` · `T1_C01_EX01` | Find $x \in \mathbb{R}$ where $P(x): 2x-4 \le 0$ and $Q(x): x > -1$ both hold | **Cat 2:** Continuous real half-ray intersection $(-\infty;2] \cap (-1;+\infty)$ | **Verified Correct:** $2x-4 \le 0 \Leftrightarrow x \le 2$; intersection with $x > -1$ is $(-1; 2]$ | **Future Schema (V4.1):** `RealIntervalOpSpec` |
| `C02_REV-03` | `C02_REV` · `T1_C02_EXR01` | Exercise 2.16 radio/TV advertising word problem (budget 160M, 8x efficiency) | **Cat 1:** Complex real-world LP modeling & optimization | **Verified Correct:** $80x+400y \le 160000$, $0 \le x \le 900$, $0 \le y \le 360$, maximize $x + 8y$ over polygon vertices | **Critic + Human** |
| `C05_REV-03` | `C05_REV` · `T1_C05_EXR01` | Exercise 5.23 compare Math vs English consistency (11 students) via $R, \Delta_Q, s$ | **Cat 2:** Multi-sample dispersion comparison ($R, \Delta_Q, s$) outside `SampleStatsSpec` | **Verified Correct:** Math has wide spread (range $91-5=86$, outlier $5$) vs English (range $73-37=36$) $\Rightarrow$ English is more consistent | **Future Schema (V4.1):** Extended `SampleStatsSpec` + **Critic** for interpretation |
| `C06_REV-03` | `C06_REV` · `T2_C06_EXR01` | Exercise 6.34 first year laptop forecast $0.8t^2+3.2 > 52$ ($t$ from 2018) | **Cat 2:** Quadratic inequality + integer ceiling threshold ($t > \sqrt{61} \approx 7.81 \Rightarrow t \ge 8$) | **Verified Correct:** $0.8t^2 > 48.8 \Leftrightarrow t^2 > 61$; since $7^2=49 < 61 < 64=8^2$, smallest integer is $t=8$ (year $2026$) | **Future Schema (V4.1):** `QuadraticInequalitySpec` |
| `C08_REV-03` | `C08_REV` · `T2_C08_EXR01` | Count 4-char distinct passwords from `{A,B,C,1,2,3}` with 2 letters & 2 digits | **Cat 2:** Composite counting product $C_3^2 \cdot C_3^2 \cdot 4!$ (combinations + permutation) | **Verified Correct:** $C_3^2 \cdot C_3^2 \cdot 4! = 3 \cdot 3 \cdot 24 = 216$ valid passwords | **Future Schema (V4.1):** `CombinatoricsExprSpec` (or `NumericExpressionSpec("3*3*24", 216)`) |
| `C09_REV-03` | `C09_REV` · `T2_C09_ACT01` | Experiential capture-recapture explanation for $N \approx M \cdot n/k$ | **Cat 1:** Experiential statistical modeling & assumption justification | **Verified Correct:** Under uniform mixing, $P(\text{marked})=M/N \approx k/n \Rightarrow N \approx M \cdot n / k$ | **Critic + Human** |

---

## 4. TV3 Acceptance Checklist (Section 16) & Honest Limitations

### TV3 Acceptance Checklist

| # | Requirement (Plan V4.0 Section 16 & Week 4 Gate) | Status | Verification Evidence |
|---|---|---|---|
| 1 | **6 Hard Non-LLM Validator Groups** (Schema/IDs, Time/Buffer 45m & 90m, Profile/Tiers/Anti-stigma, Objectives, 3-Level Citations + `exit_ticket` + `printed_page`, Unicode Scope Keywords with negation guard) | **PASS** | `tests/test_validators.py` (29), `tests/test_validators_week4_comprehensive.py` (79); 100/100 real chunks mapped cleanly |
| 2 | **9 Whitelisted SymPy P0/P1 Math Verifiers** (`quadratic_vertex`, `quadratic_roots`, `combinatorics`, `numeric_expression`, `finite_set`, `binomial_term`, `sample_stats`, `classical_probability`, `linear_inequality_point`) | **PASS** | `tests/test_math_verifier.py` (42), `tests/test_validators_16_lessons.py` (130); 40/40 PASS, 21/21 FAIL traps, 0 ERROR |
| 3 | **4 Deterministic Matplotlib Plotter Families** (Parabola, Number Line + `render_number_line_interval`, Freq. Bar + Boxplot, Half-Plane) | **PASS** | `tests/test_plotter.py` (43), `test_validators_week4_comprehensive.py`; valid PNG > 5 KB, 0 pyplot leaks, Vietnamese UTF-8 clean |
| 4 | **Zero Dynamic Code Execution & Anti-DoS Hardening** | **PASS** | AST audit confirms 0 calls to `eval`, `exec`, builtin `compile`, `__import__`, `sympify`, `os.system`, `subprocess.*`, `importlib.import_module`; giant powers, deep parens, `n=10000`, div-by-0, `NaN`/`Inf`, and slow-worker timeout all safely return `ERROR` / `ValidationError` |
| 5 | **Zero V4.0 Scope-Creep Violations** | **PASS** | Strictly 9 whitelisted specs, 4 plot families, no Geometry/Calculus solvers, `SCOPE_KEYWORD_WARNING` strictly `severity="major"`, `UNSUPPORTED` strictly excluded from `PASS` |
| 6 | **100% Offline Test Pass & Locked Public Contracts** | **PASS** | 370/370 TV3 + Step 0 tests pass; 607/607 offline repo tests pass (1 optional `live_api` skipped); `run_validators`, `run_validators_with_math`, `map_citation_pages`, `verify_math`, `verify_plan_math`, `render_plot`, `render_number_line_interval` 100% backward-compatible |
| 7 | **Cross-Branch Integration (TV2 / TV4 / TV5)** | **PASS** | Verified single-pass `run_validators_with_math` (TV2 & TV5), `render_plot` + `map_citation_pages` (TV4), and strict metric separation (TV5) |

### Known Limitations (Ready for `README.md` / Final Defense Slides)
- **Bounded Symbolic Scope (By Design):** `math_verifier.py` intentionally verifies **9 whitelisted Toán 10 quantitative schemas** (`67.78%` coverage on the 22-unit KNTT suite) using exact rational AST/SymPy evaluation without `eval`/`exec`/`sympify`. Propositional logic (`B01`), proofs, word-problem modeling, and tree diagrams (`41.38%` of `UNSUPPORTED`) are routed to Critic + teacher review.
- **Irrational Roots, Continuous Intervals & Advanced Dispersion (`58.62%` of `UNSUPPORTED`):** Exact rational schemas do not currently verify quadratic equations with irrational roots ($\Delta$ non-square), continuous real-interval algebra (`(-2; 3]`), multi-inequality polygon LP optimization (`B04`), KNTT precision rounding (`B12`), quartiles/mode/IQR/standard deviation (`B13`/`B14`), radical extraneous-root filtering (`B18`), or full binomial polynomial expansion strings (`B25`). These safely emit `UNSUPPORTED` (`minor`) and are never miscounted as `PASS`.
- **LLM Schema Population Dependency:** On live runs (e.g. TV4's `B03` Chrome E2E), an LLM may leave `verification: null` even on verifiable tasks; the verifier transparently flags these as `UNSUPPORTED` rather than falsely claiming verified correctness.
- **Regex Scope Keyword Guard Is Advisory (`major`):** `SCOPE_KEYWORD_WARNING` guards against obvious Vietnamese negations (`không dùng / không sử dụng / chưa học / tránh dùng`), but complex nuanced phrasing still requires Critic semantic adjudication—hence it is intentionally non-blocking (`severity="major"`).

### Non-TV3 Advisory Note for Teammates (Before Day 26 Code Freeze)
- **For TV5 (`evaluation/analyze_results.py`, lines 323, 329 & 475):**
  1. Lines 323 and 329 check `"BUFFER_TOO_SMALL"` and `"OBJECTIVE_NOT_FOUND"` (TV5 fallback codes), whereas TV3's `backend/validators.py` emits `"INSUFFICIENT_BUFFER"` and `"UNKNOWN_OBJECTIVE_ID"`. Adding both code names to those two checks ensures `time_pass_rate` and `objective_ids_pass_rate` match TV3 findings 100% during live Pilot 24 / Benchmark 120 analysis.
  2. Line 475 computes `verifier_coverage_rate = (math_pass + math_fail + math_error) / math_total`, whereas the strict V4.0 reporting definition of `Verifier Coverage` is `(PASS + FAIL) / Total` (with `ERROR` reported separately via `error_rate`). When `error_rate == 0%` both formulas coincide; if live runs produce any `ERROR`, reporting both or using `(PASS + FAIL) / Total` keeps numbers transparent.
  3. Live Pilot 24 / Benchmark 120 `evaluation/results/*.jsonl` files are not yet committed on `origin/main` as of 2026-12-24; once committed, the one-command snippet in Section 2 (Part A) will populate the live baseline tables immediately.
