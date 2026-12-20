# TV4 Week 4 Report — UI/UX Polish, Multi-Turn Q&A, KaTeX Math Rendering, 132-Export Smoke Audit & Reproducible Demo Script

**Branch:** `hao` (synced with `origin/main` at `1ce6df8`)  
**Role:** TV4 (`ui-export` — `frontend/`, `backend/api.py`, `backend/storage.py`, `backend/exporter.py`)  
**Verification Suites:** `tests/test_exporter.py` (**19 passed**), `tests/test_api_week2.py` (**10 passed**), Full repo `pytest -q` (**492 passed, 1 skipped**, 0 failures)  
**Frontend Production Build:** `npm.cmd --prefix frontend run build` (**1.72s**, 0 errors, KaTeX fonts bundled locally)

---

## 1. Week 4 Engineering Deliverables Summary (TV4)

| ID | Deliverable | Key Files | Status | Notes |
|---|---|---|---|---|
| **W4.1** | Single-Source Citation Page Mapping | `backend/exporter.py`, `tests/test_exporter.py` | **DONE** | Delegates `chunk_id -> printed_page` resolution across MD/DOCX/PDF to TV3's `validators.map_citation_pages()`; preserves location labels & fallback strings; locked Step 0 `export_plan()` signature intact |
| **W4.2** | Multi-Turn Follow-Up Q&A (`answer_qa_with_history`) | `backend/api.py`, `frontend/src/SupportingViews.jsx`, `frontend/src/styles.css`, `tests/test_api_week2.py` | **DONE** | Added backwards-compatible `QATurn` / `QARequest(Question)` with optional `history` (`max_length=12`), unified pre-LLM OOS guard via TV1's `_detect_out_of_scope_reason()` & `_build_history_retrieval_query()`, safe invalid `lesson_id` abstention (`B05`, `B19`, `B99`), React context badge (`Ngữ cảnh: N lượt`), and `Hội thoại mới` reset button |
| **W4.3** | Offline KaTeX Web UI & Rich Math DOCX/PDF | `frontend/package.json`, `frontend/src/MathText.jsx`, `frontend/src/main.jsx`, `frontend/src/Workspace.jsx`, `frontend/src/SupportingViews.jsx`, `frontend/src/styles.css`, `backend/exporter.py`, `tests/test_exporter.py` | **DONE** | Offline-bundled **KaTeX** renders `$$...$$`, `\[...\]`, `\(...\)`, `$...$`, and bare combinatorics (`C_5^3`, `A_n^k`, `P_n`) across Workspace, Chat Q&A, Audit tab, and `SourceModal` (without touching `chunk_id` or currency `$50`); DOCX emits native `superscript`/`subscript` XML runs & PDF emits `<sup>`/`<sub>` + Unicode math (`≤, ≥, ≠, Δ, Ω, ∀, ∃, ∈, ∪, ∩, ℝ, ℕ, ℤ, ℚ`); Markdown `.md` preserves raw LaTeX |
| **W4.4** | UI Console Hygiene & Line-Break Fix | `frontend/index.html`, `frontend/src/MathText.jsx` | **DONE** | Inline SVG favicon (`∑`) removes `/favicon.ico` 404; LaTeX-safe `\\n(?![a-z]) -> \n` prevents literal `\n` from LLM JSON responses without corrupting `\neq`, `\notin`, `\nu`, `\nabla` |

---

## 2. Automated Smoke & Integrity Verification (`132` Exports + 6-Chapter API)

All offline suites run isolated from `.env` and production SQLite (`tests/conftest.py`), ensuring deterministic CI reproducibility.

| Verification Check | Scope | Result | Verified Guarantees |
|---|---|---|---|
| **22-Lesson × 3-Format × 2-Edition Export Smoke** | All `16` core lessons + `6` chapter reviews (incl. 90-min `B04`, `B16`, `B27`) × `md`/`docx`/`pdf` × `GV`/`HS` | **PASS (132/132)** | Standardized `Toan10_T1_` / `Toan10_T2_` filenames; valid OOXML (`PK\x03\x04`) & PDF (`%PDF-`); **0%** answer leakage across all 66 student exports (`plan.answer`, `TierTask.answer`, `"đáp án"`, `"live pivot"`); **0** embedded images in all 66 student DOCX/PDF files |
| **Citation Page Parity** | `backend/exporter.py` vs `validators.map_citation_pages()` | **PASS (100%)** | Spy test confirms MD/DOCX/PDF Teacher exports call `map_citation_pages()` once per format (Student exports: `0` calls); real-corpus parity confirmed across all 22 lessons; empty `lesson_id=""` guarded cleanly |
| **4-Family Plotter Embedding (DOCX & PDF)** | `QuadraticVertexSpec`, `FiniteSetSpec`, `SampleStatsSpec`, `LinearInequalityPointSpec` (+ non-plottable `CombinatoricsSpec`) | **PASS (4/4)** | Teacher DOCX & PDF embed all `4` valid PNG charts and gracefully skip non-plottable/invalid specs; Student DOCX & PDF embed `0` images |
| **LaTeX / Rich Math Separation** | `$C_5^3 = \frac{5!}{3!2!} = 10$`, `\(A_n^k = \frac{n!}{(n-k)!}\)`, `$\Delta = b^2 - 4ac \ge 0$`, `$\forall x \in \mathbb{R}$`, bare `C_5^3`, plain `x^2 - 4x + 3 <= 0` | **PASS** | Markdown preserves raw LaTeX; DOCX emits `w:vertAlign` `superscript`/`subscript` runs; PDF renders Unicode `≥, Δ, ∀, ∈, ℝ` & zero raw `\frac`/`$`/`\mathbb`; plain ASCII `x^2 - 4x + 3 <= 0` stays untouched |
| **6-Chapter & 90-Min HTTP Export Endpoints** | `B02` (45m), `B03` (90m), `B13` (45m), `B16` (90m), `B24` (45m), `B26` (45m) | **PASS (24/24)** | `GET /api/plans/{id}/export` returns HTTP `200`, correct MIME (`docx`/`pdf`), `Content-Disposition` prefix, magic bytes, and `0` images in Student PDFs |
| **Multi-Turn Q&A API & Offline Guard** | Single-turn vs `history` follow-up + invalid `lesson_id` (`B05`, `B99`) | **PASS** | Routes single-turn to `answer_qa` and multi-turn to `answer_qa_with_history` with exact `history_turns_used`; offline follow-up retrieves `B24` using prior user turn; invalid/Geometry IDs abstain safely |
| **Full Repository Regression** | `.\.venv\Scripts\pytest.exe -q` | **492 passed, 1 skipped** | `0` failures, `0` warnings (1 optional `live_api` marker skipped offline) |

---

## 3. Live Chrome E2E Verification Results (Tập 1 & Tập 2)

Verified against a live `uvicorn backend.api:app` server using `.env` (Groq `openai/gpt-oss-120b` + OpenAI `text-embedding-3-large` FAISS index) driven end-to-end in Chrome via Playwright MCP.

| Scenario | Volume / Lesson | HTTP / UI Result | Telemetry & Evidence |
|---|---|---|---|
| **Live 3-Agent Generation (Baseline Reference, Week 3)** | Tập 2 · `B16` | `201 Created` · **`VERIFIED`** | `Model: openai/gpt-oss-120b` · `63.6s` · `16,800` tok · `Critic: 92/100` · `SymPy: 3/3 PASS`; Teacher DOCX **`3`** Matplotlib plots vs Student **`0`**; Teacher PDF **`5`** pages vs Student **`3`** pages |
| **Live 3-Agent Safety-Net Audit (Week 4)** | Tập 1 · `B03` | `201 Created` · **`NEEDS_REVIEW`** | `Model: openai/gpt-oss-120b` · `135.4s` · `27,858` tok · `Critic: 40/100` · `SymPy: 0/9 PASS`; gracefully caught `TIME_BUDGET_EXCEEDED` (`50 + 5 = 55 > 45` min), `9` `MATH_VERIFICATION_UNSUPPORTED`, and `WORKFLOW_REVIEW` fallback with clear warning banner & `Kiểm định` tab (4 Critic cards, 9 SymPy rows, 20 issues) |
| **Live Export Downloads (`B03`, authenticated session)** | Tập 1 · `B03` | All 4 HTTP `200 OK` | `Toan10_T1_B03_Giao_an_v1.docx` (`41,139 B`, `PK\x03\x04`), `Toan10_T1_B03_Phieu_hoc_tap_v1.docx` (`37,922 B`), `Toan10_T1_B03_Giao_an_v1.pdf` (`95,599 B`, `%PDF-`), `Toan10_T1_B03_Phieu_hoc_tap_v1.pdf` (`83,139 B`) |
| **Local Chat-Edit & Immutable Rollback** | Tập 1 · `B03` | `v1 → v2 → v3` | Locked `Khởi động` chat-edit saved `v2` (`A0_intro` diff logged); History view displayed `Critic`/`SymPy` badges & DOCX/PDF links; clicking `Rollback` on `v1` created immutable `v3` |
| **Multi-Turn Q&A + Source Drawer** | Tập 2 · `B24` | `200 OK` (Turns 1–4) | Turn 1 returned `T2_B24_DEF01 · Tr.67` (`Ngữ cảnh: 2 lượt`); Turn 2 pronoun follow-up (*"hai khái niệm đó"*) sent `history` (`history_turns_used: 2`), returned worked example + `3` verified chips (`T2_B24_EX01 · Tr.69`, `T2_B24_DEF01 · Tr.67`, `T2_B24_DEF02 · Tr.68`); clicking `T2_B24_EX01` opened `SourceModal` verbatim; Turn 3 OOS (`đạo hàm sin(x)`) abstained pre-LLM (`0` citations); Turn 4 `Hội thoại mới` cleared state |
| **Visual KaTeX & PDF Math Inspection** | Tập 2 · `B24` + PDF | **Crisp / Textbook-grade** | Chat bubble: **`katexCount: 2`** ($A_n^k$, $C_n^k$ fractions), `0` raw `\frac`/`$`/`\n`; `SourceModal` (`T2_B24_DEF02`): **`katexCount: 7`**, `0` raw `\frac`/`$`; PDF page 1 PNG visually verified (`C₅³ = 5!/3!2! = 10`, `Aₙᵏ = n!/((n-k)!)`, `Δ = b² - 4ac ≥ 0`, `∀ x ∈ ℝ`) |
| **Browser Console Health** | All views | **`0 Errors, 0 Warnings`** | Inline SVG favicon fixed `/favicon.ico` 404; all bundled KaTeX `.woff2` fonts loaded offline cleanly |

---

## 4. Reproducible 5–7 Minute Defense Demo Script (`Kịch bản Demo bảo vệ`)

### Pre-Demo Setup (Windows PowerShell 5.1)

```powershell
# 1. Pull latest main and install frontend dependencies (required once for KaTeX)
git pull origin main
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run build

# 2. Verify backend environment & start the unified web app (loads .env automatically)
#    (Ensure .env exists locally with LLM_API_KEY / EMBEDDING_API_KEY; never commit or print .env)
.\.venv\Scripts\uvicorn.exe backend.api:app --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000` in Chrome (API docs available at `http://127.0.0.1:8000/docs`).

> **Live Demo Contingency:** Live 3-Agent generation takes ~60–135s depending on Groq rate-limit queues. Pre-generate one `VERIFIED` `B16` plan in SQLite before presenting so you can open it instantaneously from **`Lịch sử giáo án`** if network/quota slows down during Q&A.

### Timed Walkthrough (6 Minutes)

| Time | Scene | Exact User Action | Talking Point / What to Show |
|---|---|---|---|
| **0:00–0:45** | **1. Overview & 2-Volume Coverage** | Open `http://127.0.0.1:8000`, toggle `Tập sách` between `Tập 1 (Ch. I, II, V)` and `Tập 2 (Ch. VI, VIII, IX)`. | Single unified interface covering **16 core lessons + 6 chapter reviews (22 entries, 100 chunks)** with verified KNTT objectives loaded from `syllabus_index.json` and 0 console errors. |
| **0:45–2:30** | **2. Multi-Agent Generation & Audit Tab** | Select `Tập 2 → B16 (Hàm số bậc hai)`, click **`Tạo giáo án`** (or open pre-generated `B16` `VERIFIED` snapshot). Inspect telemetry strip and click **`Kiểm định`**. | Highlight live 5-stage LangGraph trace (`Scoped RAG → Curriculum → Designer → Validators & SymPy → Critic & Patch`), telemetry (`Model`, `Thời gian`, `Tokens`, `Critic`, `SymPy`), 4-perspective Critic cards, and exact SymPy verification rows. *(Optional: mention `B03` safety net showing `NEEDS_REVIEW` + explicit warnings instead of silent hallucination.)* |
| **2:30–3:45** | **3. Teacher vs Student Export (DOCX & PDF)** | Click **`PDF GV`** and **`PDF HS`** (plus **`DOCX Giáo viên`** / **`Phiếu HS`**) in the preview header. Open both PDFs side-by-side. | Single validated `LessonPlan` JSON produces **strictly separated** Teacher Edition (full lesson progress, Matplotlib plots, answer key, `validators.map_citation_pages` printed-page citation table) and Student Worksheet (**0% answers, 0% solution-annotated plots**). Point out crisp math symbols (`C₅³`, `Aₙᵏ`, `Δ ≥ 0`, `∀ x ∈ ℝ`) and raw LaTeX preserved in **`.md`**. |
| **3:45–4:45** | **4. Surgical Local Patch & Immutable Rollback** | In **`Tiến trình`**, lock scope to `Chỉ sửa: Khởi động` and send: *"Thêm 1 câu hỏi khởi động thực tế gắn với mua hàng"*. Switch to **`Lịch sử giáo án`** and click **`Rollback`** on `v1`. | Show only the target activity changed (`v1 → v2`, diff recorded in SQLite), then Rollback creates immutable **`v3`** without overwriting history. |
| **4:45–6:00** | **5. Multi-Turn Q&A, KaTeX & OOS Abstention** | Open **`Hỏi đáp theo bài`**, lock scope to `B24`, ask *"Phân biệt chỉnh hợp và tổ hợp thế nào?"*, follow up *"Hãy nêu một ví dụ ngắn từ SGK để phân biệt hai khái niệm đó?"*, click chip **`T2_B24_EX01`**, then click **`Ngoài phạm vi`**. | Showcase crisp **offline KaTeX** formulas ($A_n^k = \frac{n!}{(n-k)!}$, $C_n^k = \frac{n!}{k!(n-k)!}$), **`Ngữ cảnh: N lượt`** memory resolving *"hai khái niệm đó"*, direct textbook **Source Drawer** showing page 69 verbatim, and instant pre-LLM abstention on Calculus (`đạo hàm sin(x)`). |

---

## 5. Cross-Branch Handoff Notes & Ownership Audit

### Advisory Notes for Teammates (Not Modified by TV4)
1. **For TV5 (`README.md` & `Dockerfile`):**
   - `README.md` lines 74–112 still contain older Week 1–2 notes stating the app only demos `B16` and lacks 3-agent / DOCX / PDF integration. Recommend updating those paragraphs and reminding teammates to run **`npm.cmd --prefix frontend ci`** before `npm.cmd --prefix frontend run build` (now required for `katex`).
   - `Dockerfile` currently contains a single placeholder line. If the team packages Docker for final submission, a simple 2-stage build (`node:22-alpine` running `npm ci && npm run build` → `python:3.12-slim` installing `requirements.txt`, copying `frontend/dist`, and launching `uvicorn backend.api:app --host 0.0.0.0 --port 8000`) will serve the full app cleanly (PDF export uses bundled `matplotlib` DejaVuSans TTFs — zero extra OS packages needed).
2. **For TV2 / TV5 (Live `B03` Observation for Prompt-Locking):**
   - During live Chrome E2E on Tập 1 `B03`, `openai/gpt-oss-120b` exceeded the 45-min budget (`50 + 5 = 55`) and left all 9 tier `verification` fields as `null`, triggering `NEEDS_REVIEW` + `WORKFLOW_REVIEW` fallback cleanly. Consider logging `B03` specifically during Pilot 24 to verify whether tightening Designer's prompt for `duration_min` sum and `LinearInequalityPointSpec` reduces `NEEDS_REVIEW` rates.

### File Ownership Confirmation
All Week 4 changes on branch `hao` are strictly inside TV4's assigned paths:
- `frontend/index.html`, `frontend/package.json`, `frontend/package-lock.json`, `frontend/src/MathText.jsx`, `frontend/src/main.jsx`, `frontend/src/Workspace.jsx`, `frontend/src/SupportingViews.jsx`, `frontend/src/styles.css`
- `backend/api.py`, `backend/exporter.py`
- `tests/test_api_week2.py`, `tests/test_exporter.py`
- `docs/tv4-week4-ui-export-demo-report.md`

Zero edits were made to `data/`, `indexes/`, `backend/schemas.py`, `backend/agents/`, `backend/validators.py`, `backend/math_verifier.py`, `backend/plotter.py`, `evaluation/`, `README.md`, or `Dockerfile`.
