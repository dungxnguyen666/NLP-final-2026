"""Quantitative evaluation analysis across all 10 metric groups, agreement stats, and reports."""

from __future__ import annotations

import argparse
import json
import math
import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from backend.schemas import ChatAnswer, TextbookChunk

from .baselines import BaselineRunResult
from .judge import EXPECTED_CRITERION_IDS, BlindJudgeRecord, QABlindJudgeRecord, collect_cited_chunk_ids
from .run_benchmark import DEFAULT_PRICING_SNAPSHOT

# ---------------------------------------------------------------------------
# Statistical Primitives (Pure Python)
# ---------------------------------------------------------------------------


def mean_std(values: Sequence[float | int]) -> dict[str, float | int | None]:
    """Return count, mean, and sample standard deviation (ddof=1 when n >= 2)."""
    n = len(values)
    if n == 0:
        return {"n": 0, "mean": None, "std": None}
    nums = [float(v) for v in values]
    avg = sum(nums) / n
    if n == 1:
        return {"n": 1, "mean": round(avg, 6), "std": 0.0}
    var = sum((x - avg) ** 2 for x in nums) / (n - 1)
    return {"n": n, "mean": round(avg, 6), "std": round(math.sqrt(var), 6)}


def percentile(values: Sequence[float | int], p: float) -> float | None:
    """Compute linear-interpolated percentile p in [0, 100]."""
    if not values:
        return None
    if not (0.0 <= p <= 100.0):
        raise ValueError(f"Percentile must be in [0, 100], got {p}")
    sorted_vals = sorted(float(v) for v in values)
    if len(sorted_vals) == 1:
        return round(sorted_vals[0], 6)
    rank = (p / 100.0) * (len(sorted_vals) - 1)
    lo = math.floor(rank)
    hi = math.ceil(rank)
    if lo == hi:
        return round(sorted_vals[lo], 6)
    frac = rank - lo
    return round(sorted_vals[lo] + frac * (sorted_vals[hi] - sorted_vals[lo]), 6)


def cohens_kappa(rater_a: Sequence[int | bool], rater_b: Sequence[int | bool]) -> float | None:
    """Compute binary Cohen's kappa for two equal-length sequences of 0/1 or bool labels."""
    if len(rater_a) != len(rater_b):
        raise ValueError("Rater sequences must have equal length.")
    n = len(rater_a)
    if n == 0:
        return None
    a = [1 if bool(x) else 0 for x in rater_a]
    b = [1 if bool(x) else 0 for x in rater_b]

    agree = sum(1 for x, y in zip(a, b, strict=True) if x == y)
    po = agree / n
    p_a1 = sum(a) / n
    p_b1 = sum(b) / n
    pe = p_a1 * p_b1 + (1.0 - p_a1) * (1.0 - p_b1)
    if math.isclose(1.0 - pe, 0.0, abs_tol=1e-12):
        return 1.0 if math.isclose(po, 1.0, abs_tol=1e-12) else 0.0
    return round((po - pe) / (1.0 - pe), 6)


def _average_ranks(values: Sequence[float | int]) -> list[float]:
    n = len(values)
    indexed = sorted(enumerate(float(v) for v in values), key=lambda item: item[1])
    ranks = [0.0] * n
    i = 0
    while i < n:
        j = i + 1
        while j < n and indexed[j][1] == indexed[i][1]:
            j += 1
        avg_rank = (i + 1 + j) / 2.0
        for k in range(i, j):
            ranks[indexed[k][0]] = avg_rank
        i = j
    return ranks


def spearman_rho(scores_a: Sequence[float | int], scores_b: Sequence[float | int]) -> float | None:
    """Compute Spearman rank correlation coefficient with tie-aware average ranks."""
    if len(scores_a) != len(scores_b):
        raise ValueError("Score sequences must have equal length.")
    n = len(scores_a)
    if n < 2:
        return None
    ra = _average_ranks(scores_a)
    rb = _average_ranks(scores_b)
    mean_a = sum(ra) / n
    mean_b = sum(rb) / n
    num = sum((x - mean_a) * (y - mean_b) for x, y in zip(ra, rb, strict=True))
    den_a = math.sqrt(sum((x - mean_a) ** 2 for x in ra))
    den_b = math.sqrt(sum((y - mean_b) ** 2 for y in rb))
    if math.isclose(den_a, 0.0, abs_tol=1e-12) or math.isclose(den_b, 0.0, abs_tol=1e-12):
        return 0.0
    return round(num / (den_a * den_b), 6)


def compute_agreement_metrics(
    annotations_a: Sequence[Mapping[str, Any]],
    annotations_b: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Compute Cohen's kappa (binary labels) and Spearman rho (total scores) across paired blind ratings."""
    map_a = {row["blind_id"]: row for row in annotations_a if "blind_id" in row}
    map_b = {row["blind_id"]: row for row in annotations_b if "blind_id" in row}
    shared_ids = sorted(set(map_a.keys()) & set(map_b.keys()))
    if not shared_ids:
        return {
            "paired_n": 0,
            "binary_cohens_kappa": None,
            "per_criterion_kappa": {},
            "total_score_spearman_rho": None,
        }

    all_bin_a: list[int] = []
    all_bin_b: list[int] = []
    per_crit_a: dict[str, list[int]] = defaultdict(list)
    per_crit_b: dict[str, list[int]] = defaultdict(list)
    totals_a: list[int] = []
    totals_b: list[int] = []

    for bid in shared_ids:
        ca = map_a[bid].get("criteria", {})
        cb = map_b[bid].get("criteria", {})
        tot_a = 0
        tot_b = 0
        for cid in EXPECTED_CRITERION_IDS:
            va = ca.get(cid)
            vb = cb.get(cid)
            if va is not None and vb is not None:
                ia = 1 if int(va) else 0
                ib = 1 if int(vb) else 0
                all_bin_a.append(ia)
                all_bin_b.append(ib)
                per_crit_a[cid].append(ia)
                per_crit_b[cid].append(ib)
                tot_a += ia
                tot_b += ib
        totals_a.append(tot_a)
        totals_b.append(tot_b)

    return {
        "paired_n": len(shared_ids),
        "binary_cohens_kappa": cohens_kappa(all_bin_a, all_bin_b) if all_bin_a else None,
        "per_criterion_kappa": {
            cid: cohens_kappa(per_crit_a[cid], per_crit_b[cid])
            for cid in EXPECTED_CRITERION_IDS
            if per_crit_a[cid]
        },
        "total_score_spearman_rho": spearman_rho(totals_a, totals_b),
    }


# ---------------------------------------------------------------------------
# Metric Computations (10 Groups)
# ---------------------------------------------------------------------------

# Codes emitted by backend.validators, grouped by the pass rate they affect.
TIME_CODES = frozenset({"TIME_BUDGET_EXCEEDED", "INSUFFICIENT_BUFFER"})
TIER_CODES = frozenset({"MISSING_REQUIRED_TIER", "MISSING_DIFFERENTIATED_ACTIVITY", "DUPLICATE_TIER"})
OBJECTIVE_CODES = frozenset({"MISSING_OBJECTIVES", "UNKNOWN_OBJECTIVE_ID", "UNCOVERED_OBJECTIVE"})
CITATION_CODES = frozenset({"MISSING_CITATIONS", "CITATION_NOT_FOUND", "CITATION_OUT_OF_SCOPE"})


def _safe_rate(num: int, den: int) -> float | None:
    if den <= 0:
        return None
    return round(num / den, 6)


def _normalize_agent_role(agent_name: str) -> str:
    if agent_name.startswith("designer_patch"):
        return "designer_patch"
    if agent_name.startswith("critic"):
        return "critic"
    if agent_name.startswith("self_critique"):
        return "self_critique"
    if agent_name.startswith("self_revise"):
        return "self_revise"
    return agent_name


def _estimate_run_cost_usd(
    run: BaselineRunResult,
    pricing_snapshot: Mapping[str, Mapping[str, float]],
) -> float | None:
    """Return the list-price cost, or None when the model has no known price (never a silent $0)."""
    prices = pricing_snapshot.get(run.model)
    if prices is None:
        return None
    in_cost = (run.token_usage.prompt_tokens / 1_000_000.0) * float(prices.get("input_per_1m", 0.0))
    out_cost = (run.token_usage.completion_tokens / 1_000_000.0) * float(prices.get("output_per_1m", 0.0))
    return round(in_cost + out_cost, 8)


def _issue_signature_set(issues: Sequence[Any]) -> set[tuple[str, str | None]]:
    return {(str(i.code), i.activity_id) for i in issues}


def _blocking_count(snap: Any) -> int:
    """Count validator/SymPy blockers only: B3 reviews itself, so review findings are not comparable to B5's."""
    return sum(1 for i in snap.hard_issues if i.severity == "critical")


def _compute_group_metrics(
    runs: Sequence[BaselineRunResult],
    judgments_by_run: Mapping[str, BlindJudgeRecord],
    chunks_by_id: Mapping[str, TextbookChunk],
    expected_objectives_by_lesson: Mapping[str, Sequence[str]],
    pricing_snapshot: Mapping[str, Mapping[str, float]],
) -> dict[str, Any]:
    n_runs = len(runs)

    # 1. RAG metrics
    recall_vals: list[float] = []
    total_retrieved_chunks = 0
    leaked_chunks = 0
    runs_with_leak = 0
    for r in runs:
        allowed = set(r.allowed_lesson_ids)
        if r.retrieved_chunk_ids and allowed and chunks_by_id:
            run_leaked = 0
            for cid in r.retrieved_chunk_ids:
                total_retrieved_chunks += 1
                ch = chunks_by_id.get(cid)
                if ch is not None and ch.lesson_id not in allowed:
                    leaked_chunks += 1
                    run_leaked += 1
            if run_leaked > 0:
                runs_with_leak += 1

        if chunks_by_id:
            target_cids = {c.chunk_id for c in chunks_by_id.values() if c.lesson_id == r.lesson_id}
            if target_cids:
                recalled = len(target_cids & set(r.retrieved_chunk_ids))
                recall_vals.append(recalled / len(target_cids))

    # 2. Hard constraints
    hard_pass = 0
    hard_pass_no_citation = 0
    schema_pass = 0
    time_pass = 0
    tier_pass = 0
    unique_id_pass = 0
    obj_id_pass = 0
    cit_id_pass = 0

    # 3. Citation existence & support
    cited_total = 0
    cited_existing = 0
    judge_cit_total = 0
    judge_cit_supported = 0

    # 4. Objective coverage (code + semantic)
    obj_total = 0
    obj_linked = 0
    judge_obj_total = 0
    judge_obj_covered = 0

    # 5. Scope (regex warning vs confirmed out-of-scope)
    regex_flagged_runs = 0
    judged_scope_total = 0
    confirmed_oos_runs = 0

    # 6. Math verification
    math_pass = 0
    math_fail = 0
    math_unsupported = 0
    math_error = 0
    math_total = 0
    manual_math_total = 0
    manual_math_correct = 0

    # 7. Pedagogical (15 criteria)
    align_scores: list[int] = []
    diff_scores: list[int] = []
    prac_scores: list[int] = []
    tot_scores: list[int] = []
    per_crit_scores: dict[str, list[int]] = defaultdict(list)

    # 8. Repair
    repair_attempted = 0
    repair_success = 0
    repair_eligible = 0
    error_reductions: list[int] = []
    regressions = 0
    oop_change_rates: list[float] = []

    # 9. Cost & latency
    latencies: list[int] = []
    agent_latencies: dict[str, list[int]] = defaultdict(list)
    token_totals: list[int] = []
    retries_total = 0
    costs_usd: list[float] = []
    tech_errors = 0

    for r in runs:
        latencies.append(r.total_latency_ms)
        token_totals.append(r.token_usage.total_tokens)
        retries_total += r.total_retries + sum(t.retries for t in r.agent_traces)
        cost = _estimate_run_cost_usd(r, pricing_snapshot)
        if cost is not None:
            costs_usd.append(cost)
        for t in r.agent_traces:
            agent_latencies[_normalize_agent_role(t.agent_name)].append(t.latency_ms)
        if r.status == "FAILED" or r.technical_error is not None or r.plan is None:
            tech_errors += 1

        # Hard constraint checks
        if r.plan is not None:
            codes = {i.code for i in r.final_hard_issues}
            crit_hard = [
                i for i in r.final_hard_issues
                if i.severity == "critical" and i.source in ("validator", "math_verifier")
            ]
            if not crit_hard:
                hard_pass += 1
            if all(i.code in CITATION_CODES for i in crit_hard):
                hard_pass_no_citation += 1
            schema_pass += 1  # Plan validated by Pydantic schema
            if not codes & TIME_CODES:
                time_pass += 1
            if not codes & TIER_CODES:
                tier_pass += 1
            if "DUPLICATE_ACTIVITY_ID" not in codes:
                unique_id_pass += 1
            if not codes & OBJECTIVE_CODES:
                obj_id_pass += 1
            if not codes & CITATION_CODES:
                cit_id_pass += 1

            # Regex scope warning strictly separated
            if "SCOPE_KEYWORD_WARNING" in codes:
                regex_flagged_runs += 1

            # Citation existence
            for cid in collect_cited_chunk_ids(r.plan):
                cited_total += 1
                if cid in chunks_by_id:
                    cited_existing += 1

            # Objective link coverage
            # The syllabus list comes first: only B4-B5 carry a spec, and all methods need the same denominator.
            req_objs = set(expected_objectives_by_lesson.get(r.lesson_id, ()))
            if not req_objs and r.spec is not None:
                req_objs = {o.id for o in r.spec.confirmed_objectives}
            if req_objs:
                linked_objs = {oid for act in r.plan.activities for oid in act.objective_ids}
                obj_total += len(req_objs)
                obj_linked += len(req_objs & linked_objs)

        # Math metrics
        for m in r.final_math_results:
            math_total += 1
            if m.status == "PASS":
                math_pass += 1
            elif m.status == "FAIL":
                math_fail += 1
            elif m.status == "UNSUPPORTED":
                math_unsupported += 1
            else:
                math_error += 1

        # Repair metrics (v0 vs final selected snapshot)
        if len(r.versions) > 1 and r.plan is not None:
            repair_attempted += 1
            v0 = r.versions[0]
            v_final = next((v for v in r.versions if v.plan.version == r.plan.version), r.versions[-1])
            v0_blocking = _blocking_count(v0)
            vf_blocking = _blocking_count(v_final)
            if v0_blocking > 0:
                repair_eligible += 1
                if vf_blocking == 0:
                    repair_success += 1
            error_reductions.append(len(v0.hard_issues) - len(v_final.hard_issues))
            if _issue_signature_set(v_final.hard_issues) - _issue_signature_set(v0.hard_issues):
                regressions += 1

            # Share of activities that changed although no finding pointed at them. A plan-level finding
            # (activity_id is None) may justify touching any activity, so such runs are left out.
            acted_on = [
                issue
                for snap in r.versions[: r.versions.index(v_final)]
                for issue in [*snap.hard_issues, *(snap.review.issues if snap.review else [])]
            ]
            if acted_on and all(issue.activity_id for issue in acted_on):
                flagged = {issue.activity_id for issue in acted_on}
                fin_map = {a.id: a for a in r.plan.activities}
                untouched = [a for a in v0.plan.activities if a.id not in flagged]
                if untouched:
                    changed = sum(a.id not in fin_map or a != fin_map[a.id] for a in untouched)
                    oop_change_rates.append(changed / len(untouched))

        # Judge metrics
        jrec = judgments_by_run.get(r.run_id)
        if jrec is not None and jrec.verdict is not None:
            v = jrec.verdict
            judged_scope_total += 1
            if v.confirmed_out_of_scope:
                confirmed_oos_runs += 1
            align_scores.append(v.alignment_score)
            diff_scores.append(v.differentiation_score)
            prac_scores.append(v.practicality_score)
            tot_scores.append(v.total_score)
            cmap = v.criteria_map
            for cid in EXPECTED_CRITERION_IDS:
                per_crit_scores[cid].append(cmap[cid])
            for cj in v.citation_judgments:
                judge_cit_total += 1
                if cj.supported:
                    judge_cit_supported += 1
            for oj in v.objective_judgments:
                judge_obj_total += 1
                if oj.covered:
                    judge_obj_covered += 1
            if v.math_sample_correct is not None:
                manual_math_total += 1
                if v.math_sample_correct:
                    manual_math_correct += 1

    verified_count = math_pass + math_fail
    return {
        "n_runs": n_runs,
        "rag": {
            "recall_at_k": mean_std(recall_vals),
            "scope_leakage_chunk_rate": _safe_rate(leaked_chunks, total_retrieved_chunks),
            "scope_leakage_run_rate": _safe_rate(runs_with_leak, n_runs),
            "total_retrieved_chunks": total_retrieved_chunks,
            "leaked_chunks": leaked_chunks,
        },
        "hard": {
            "constraint_pass_rate": _safe_rate(hard_pass, n_runs),
            # B1 gets no sources and always fails citation checks, so compare it on this rate.
            "constraint_pass_rate_excluding_citations": _safe_rate(hard_pass_no_citation, n_runs),
            "schema_pass_rate": _safe_rate(schema_pass, n_runs),
            "time_pass_rate": _safe_rate(time_pass, n_runs),
            "profile_tiers_pass_rate": _safe_rate(tier_pass, n_runs),
            "unique_activity_ids_pass_rate": _safe_rate(unique_id_pass, n_runs),
            "objective_ids_pass_rate": _safe_rate(obj_id_pass, n_runs),
            "citation_ids_pass_rate": _safe_rate(cit_id_pass, n_runs),
        },
        "citations": {
            "citation_existence_rate": _safe_rate(cited_existing, cited_total),
            "citation_support_rate": _safe_rate(judge_cit_supported, judge_cit_total),
            "a4_citation_grounding_rate": _safe_rate(sum(per_crit_scores["A4"]), len(per_crit_scores["A4"])),
            "cited_total": cited_total,
        },
        "objectives": {
            "objective_link_coverage": _safe_rate(obj_linked, obj_total),
            "objective_semantic_coverage": _safe_rate(judge_obj_covered, judge_obj_total),
            "a1_objective_coverage_rate": _safe_rate(sum(per_crit_scores["A1"]), len(per_crit_scores["A1"])),
        },
        "scope": {
            "regex_scope_flag_rate": _safe_rate(regex_flagged_runs, n_runs),
            "confirmed_out_of_scope_rate": _safe_rate(confirmed_oos_runs, judged_scope_total),
        },
        "math": {
            "verifier_coverage_rate": _safe_rate(math_pass + math_fail + math_error, math_total),
            "verified_answer_correctness": _safe_rate(math_pass, verified_count),
            "unsupported_rate": _safe_rate(math_unsupported, math_total),
            "error_rate": _safe_rate(math_error, math_total),
            "manual_sample_correctness": _safe_rate(manual_math_correct, manual_math_total),
            "counts": {
                "total_tasks": math_total,
                "pass": math_pass,
                "fail": math_fail,
                "unsupported": math_unsupported,
                "error": math_error,
            },
        },
        "pedagogical": {
            "alignment": mean_std(align_scores),
            "differentiation": mean_std(diff_scores),
            "practicality": mean_std(prac_scores),
            "total": mean_std(tot_scores),
            # Failed runs score 0, so a method cannot gain by crashing on the hard lessons.
            "total_with_failures_as_zero": mean_std([*tot_scores, *([0] * tech_errors)] if tot_scores else []),
            "per_criterion_pass_rate": {
                cid: _safe_rate(sum(per_crit_scores[cid]), len(per_crit_scores[cid]))
                for cid in EXPECTED_CRITERION_IDS
            },
        },
        "repair": {
            "repair_attempted_n": repair_attempted,
            "repair_success_rate": _safe_rate(repair_success, repair_eligible),
            "error_reduction": mean_std(error_reductions),
            "regression_rate": _safe_rate(regressions, repair_attempted),
            "out_of_patch_change_rate": mean_std(oop_change_rates),
        },
        "cost_latency": {
            "latency_p50_ms": percentile(latencies, 50),
            "latency_p95_ms": percentile(latencies, 95),
            "per_agent_latency_p50_ms": {
                role: percentile(vals, 50) for role, vals in sorted(agent_latencies.items())
            },
            "per_agent_latency_p95_ms": {
                role: percentile(vals, 95) for role, vals in sorted(agent_latencies.items())
            },
            "tokens": mean_std(token_totals),
            "retries_total": retries_total,
            "retry_rate": _safe_rate(retries_total, n_runs),
            "api_cost_usd": mean_std(costs_usd),
            "api_cost_usd_total": round(sum(costs_usd), 6) if len(costs_usd) == n_runs else None,
            "technical_error_rate": _safe_rate(tech_errors, n_runs),
        },
    }


def compute_qa_metrics(
    qa_runs: Sequence[Mapping[str, Any]],
    qa_judgments: Sequence[QABlindJudgeRecord] = (),
) -> dict[str, Any]:
    """Compute Group 10 Q&A metrics (correctness, citation support, abstention accuracy/F1)."""
    # A provider error is not an answer: scoring it as "did not abstain" would distort the abstention metrics.
    n_errors = sum(1 for row in qa_runs if row.get("error"))
    qa_runs = [row for row in qa_runs if not row.get("error")]
    n = len(qa_runs)
    if n == 0:
        return {
            "n_qa": 0,
            "n_errors": n_errors,
            "qa_correctness_rate": None,
            "qa_citation_support_rate": None,
            "qa_abstention_accuracy": None,
            "qa_abstention_precision": None,
            "qa_abstention_recall": None,
            "qa_abstention_f1": None,
        }

    judgments_by_case = {j.case_id: j for j in qa_judgments if j.verdict is not None}
    correct_count = 0
    correct_den = 0
    cit_sup_count = 0
    cit_sup_den = 0

    tp = fp = tn = fn = 0
    for row in qa_runs:
        cid = str(row.get("case_id", ""))
        expected_abstain = bool(row.get("expected_abstain", False))
        ans = ChatAnswer.model_validate(row["answer"])
        pred_abstain = bool(ans.abstained)

        if expected_abstain and pred_abstain:
            tp += 1
        elif (not expected_abstain) and pred_abstain:
            fp += 1
        elif (not expected_abstain) and (not pred_abstain):
            tn += 1
        else:
            fn += 1

        j = judgments_by_case.get(cid)
        if j is not None and j.verdict is not None:
            correct_den += 1
            if j.verdict.correct:
                correct_count += 1
            if not expected_abstain:
                cit_sup_den += 1
                if j.verdict.citation_supported:
                    cit_sup_count += 1
        else:
            # Deterministic fallback check when QA judge output is not provided
            if not expected_abstain:
                expected_lids = set(row.get("expected_source_lesson_ids", []))
                cit_lids = {c.lesson_id for c in ans.citations}
                cit_sup_den += 1
                if (not pred_abstain) and (not expected_lids or bool(expected_lids & cit_lids)):
                    cit_sup_count += 1

    precision = _safe_rate(tp, tp + fp)
    recall = _safe_rate(tp, tp + fn)
    f1: float | None = None
    if precision is not None and recall is not None and (precision + recall) > 0:
        f1 = round(2 * precision * recall / (precision + recall), 6)
    elif precision == 0.0 and recall == 0.0:
        f1 = 0.0

    return {
        "n_qa": n,
        "n_errors": n_errors,
        "qa_correctness_rate": _safe_rate(correct_count, correct_den),
        "qa_citation_support_rate": _safe_rate(cit_sup_count, cit_sup_den),
        "qa_abstention_accuracy": _safe_rate(tp + tn, n),
        "qa_abstention_precision": precision,
        "qa_abstention_recall": recall,
        "qa_abstention_f1": f1,
        "abstention_confusion": {"tp": tp, "fp": fp, "tn": tn, "fn": fn},
    }


def summarize_pilot_diagnostics(
    runs: Sequence[BaselineRunResult],
    per_baseline_summary: Mapping[str, Mapping[str, Any]],
    qa_summary: Mapping[str, Any],
) -> dict[str, Any]:
    """Summarize recurring hard/math/critic issue codes and Week 3 prompt-lock readiness gates."""
    overall_counts: dict[str, int] = defaultdict(int)
    by_baseline_counts: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    by_lesson_counts: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    sample_evidence: dict[str, str] = {}
    sample_suggestion: dict[str, str] = {}

    for r in runs:
        all_issues = [*r.final_hard_issues, *(r.final_review.issues if r.final_review else [])]
        for iss in all_issues:
            code = str(iss.code)
            overall_counts[code] += 1
            by_baseline_counts[r.baseline][code] += 1
            by_lesson_counts[r.lesson_id][code] += 1
            if code not in sample_evidence:
                sample_evidence[code] = iss.evidence
                sample_suggestion[code] = iss.suggestion

    top_failure_modes = [
        {
            "code": code,
            "count": count,
            "sample_evidence": sample_evidence.get(code, ""),
            "sample_suggestion": sample_suggestion.get(code, ""),
        }
        for code, count in sorted(overall_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:10]
    ]

    tech_errors_total = sum(1 for r in runs if r.status == "FAILED" or r.technical_error is not None)
    b5_metrics = per_baseline_summary.get("B5")
    b4_metrics = per_baseline_summary.get("B4")
    b5_leak = b5_metrics["rag"]["scope_leakage_run_rate"] if b5_metrics else None
    b5_hard = b5_metrics["hard"]["constraint_pass_rate"] if b5_metrics else None
    b4_hard = b4_metrics["hard"]["constraint_pass_rate"] if b4_metrics else None
    dataset_hashes = {r.dataset_hash for r in runs if r.dataset_hash}

    gates = {
        "zero_technical_errors": tech_errors_total == 0,
        "zero_b5_scope_leak": (b5_leak == 0.0) if b5_leak is not None else None,
        "b5_hard_pass_gte_b4": (
            (b5_hard >= b4_hard) if (b5_hard is not None and b4_hard is not None) else None
        ),
        "dataset_hash_consistent": len(dataset_hashes) <= 1,
        "qa_abstention_checked": bool(qa_summary.get("n_qa", 0) > 0),
    }

    return {
        "issue_code_counts": dict(sorted(overall_counts.items(), key=lambda kv: (-kv[1], kv[0]))),
        "by_baseline_issue_counts": {b: dict(cnts) for b, cnts in sorted(by_baseline_counts.items())},
        "by_lesson_issue_counts": {lid: dict(cnts) for lid, cnts in sorted(by_lesson_counts.items())},
        "top_failure_modes": top_failure_modes,
        "prompt_lock_gates": gates,
    }


def analyze_all(
    runs: Sequence[BaselineRunResult],
    *,
    judgments: Sequence[BlindJudgeRecord] = (),
    qa_runs: Sequence[Mapping[str, Any]] = (),
    qa_judgments: Sequence[QABlindJudgeRecord] = (),
    chunks: Sequence[TextbookChunk] = (),
    expected_objectives_by_lesson: Mapping[str, Sequence[str]] | None = None,
    pricing_snapshot: Mapping[str, Mapping[str, float]] = DEFAULT_PRICING_SNAPSHOT,
    human_annotations_a: Sequence[Mapping[str, Any]] = (),
    human_annotations_b: Sequence[Mapping[str, Any]] = (),
    manifest: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute all 10 metric groups overall and per baseline, plus agreement & limitations."""
    chunks_by_id = {c.chunk_id: c for c in chunks}
    judgments_by_run = {j.run_id: j for j in judgments}
    obj_map = expected_objectives_by_lesson or {}

    by_baseline: dict[str, list[BaselineRunResult]] = defaultdict(list)
    for r in runs:
        by_baseline[r.baseline].append(r)

    per_baseline_summary = {
        b: _compute_group_metrics(
            b_runs,
            judgments_by_run,
            chunks_by_id,
            obj_map,
            pricing_snapshot,
        )
        for b, b_runs in sorted(by_baseline.items())
    }
    overall_summary = _compute_group_metrics(
        runs,
        judgments_by_run,
        chunks_by_id,
        obj_map,
        pricing_snapshot,
    )
    qa_summary = compute_qa_metrics(qa_runs, qa_judgments)
    agreement = compute_agreement_metrics(human_annotations_a, human_annotations_b)
    pilot_diagnostics = summarize_pilot_diagnostics(runs, per_baseline_summary, qa_summary)

    limitations: list[str] = []
    if manifest:
        if manifest.get("mock_mode"):
            limitations.append(
                "Kết quả chạy ở chế độ --mock ngoại tuyến; chỉ dùng kiểm chứng luồng và công thức metric, không dùng làm bằng chứng chất lượng LLM thực."
            )
        if manifest.get("used_corpus_fallback"):
            limitations.append(
                "Dữ liệu SGK đầy đủ từ TV1 chưa hoàn tất; một phần ngữ cảnh dùng fixture/mục tiêu nháp."
            )
        omitted = manifest.get("omitted_baselines") or []
        if omitted:
            limitations.append(f"Các cấu hình bị lược bỏ trong đợt chạy này: {', '.join(omitted)}.")
        if manifest.get("judge_model") and manifest.get("judge_model") == manifest.get("model"):
            limitations.append("LLM Judge đang dùng cùng backbone với model sinh giáo án.")
    if any(t.retries for r in runs for t in r.agent_traces):
        limitations.append("Latency tính cả thời gian chờ khi nhà cung cấp giới hạn tốc độ (HTTP 429).")
    unpriced = sorted({r.model for r in runs if r.model not in pricing_snapshot})
    if unpriced:
        limitations.append(f"Chưa có đơn giá cho model {', '.join(unpriced)}; cột chi phí ghi N/A.")
    failed = sorted({r.baseline for r in runs if r.plan is None})
    if failed:
        limitations.append(
            f"Có lượt chạy lỗi không sinh được giáo án ở {', '.join(failed)}. "
            "Khi so sánh, dùng cột Rubric (lỗi = 0) thay vì chỉ điểm của các lượt thành công."
        )
    unrevised = {
        b: sum(any(t.error for t in r.agent_traces) for r in runs if r.baseline == b and r.plan is not None)
        for b in ("B3", "B5")
    }
    if any(unrevised.values()):
        counts = ", ".join(f"{b}: {count} lượt" for b, count in unrevised.items() if count)
        limitations.append(
            f"Bước sửa giáo án bị lỗi gọi API nên giữ bản chưa sửa ({counts}). "
            "Các lượt này chưa thể hiện đúng khả năng tự sửa của phương pháp."
        )
    if by_baseline.get("B1"):
        limitations.append(
            "B1 không được cấp SGK nên luôn trượt kiểm tra trích dẫn; so B1 với các cấu hình khác "
            "bằng cột Hard Pass (không tính trích dẫn)."
        )
    if qa_summary.get("n_errors"):
        limitations.append(f"Bỏ {qa_summary['n_errors']} câu Q&A bị lỗi gọi API khỏi các tỷ lệ Q&A.")
    if len(runs) > 1:
        limitations.append(
            "Các chênh lệch giữa baseline là giá trị mô tả, chưa có kiểm định ý nghĩa thống kê."
        )
    if agreement["paired_n"] == 0:
        limitations.append("Chưa có dữ liệu chấm mù song song từ giáo viên/chuyên môn (Cohen's kappa & Spearman rho = N/A).")

    return {
        "overall": overall_summary,
        "by_baseline": per_baseline_summary,
        "qa": qa_summary,
        "agreement": agreement,
        "pilot_diagnostics": pilot_diagnostics,
        "pricing_snapshot": dict(pricing_snapshot),
        "limitations": limitations,
    }


def _fmt(val: float | int | None, *, pct: bool = False) -> str:
    if val is None:
        return "N/A"
    if pct:
        return f"{float(val) * 100:.1f}%"
    return f"{float(val):.2f}" if isinstance(val, float) else str(val)


def _fmt_ms_stats(ms_dict: Mapping[str, Any]) -> str:
    n = ms_dict.get("n", 0)
    if not n:
        return "N/A (n=0)"
    return f"{ms_dict['mean']:.2f} ± {ms_dict['std']:.2f} (n={n})"


def render_markdown_report(summary: Mapping[str, Any]) -> str:
    """Render a concise quantitative Markdown report covering all 10 metric groups."""
    lines = [
        "# Báo Cáo Đánh Giá Định Lượng V4.0 (10 Nhóm Metric)",
        "",
        "## 1. Tổng hợp theo Baseline (B1–B5)",
        "",
        "| Baseline | n | Lỗi chạy | Hard Pass | Hard Pass (không tính trích dẫn) | RAG Leak (Run) | Regex Flag | Confirmed OOS | Math Verified Acc | Unsupported | Rubric Total (0–15) | Rubric (lỗi = 0) | Repair Success | Out-of-Patch Change | Latency p50/p95 (ms) | Tokens Mean | Cost USD |",
        "|---|" + "---:|" * 16,
    ]
    for b, m in sorted(summary.get("by_baseline", {}).items()):
        ped = m["pedagogical"]["total"]
        rep = m["repair"]
        cl = m["cost_latency"]
        p50_p95 = f"{_fmt(cl['latency_p50_ms'])} / {_fmt(cl['latency_p95_ms'])}"
        lines.append(
            f"| {b} | {m['n_runs']} | {_fmt(cl['technical_error_rate'], pct=True)} | "
            f"{_fmt(m['hard']['constraint_pass_rate'], pct=True)} | "
            f"{_fmt(m['hard']['constraint_pass_rate_excluding_citations'], pct=True)} | "
            f"{_fmt(m['rag']['scope_leakage_run_rate'], pct=True)} | "
            f"{_fmt(m['scope']['regex_scope_flag_rate'], pct=True)} | "
            f"{_fmt(m['scope']['confirmed_out_of_scope_rate'], pct=True)} | "
            f"{_fmt(m['math']['verified_answer_correctness'], pct=True)} | "
            f"{_fmt(m['math']['unsupported_rate'], pct=True)} | "
            f"{_fmt_ms_stats(ped)} | "
            f"{_fmt_ms_stats(m['pedagogical']['total_with_failures_as_zero'])} | "
            f"{_fmt(rep['repair_success_rate'], pct=True)} | "
            f"{_fmt_ms_stats(rep['out_of_patch_change_rate'])} | "
            f"{p50_p95} | "
            f"{_fmt(cl['tokens']['mean'])} | "
            + (f"${cl['api_cost_usd_total']:.4f} |" if cl["api_cost_usd_total"] is not None else "N/A |")
        )

    qa = summary.get("qa", {})
    lines.extend([
        "",
        "## 2. Kết quả Hỏi Đáp SGK (Q&A)",
        "",
        f"- Số câu Q&A được tính: **{qa.get('n_qa', 0)}** (lỗi gọi API, đã loại: {qa.get('n_errors', 0)})",
        f"- Q&A Correctness: **{_fmt(qa.get('qa_correctness_rate'), pct=True)}**",
        f"- Citation Support: **{_fmt(qa.get('qa_citation_support_rate'), pct=True)}**",
        f"- Abstention Accuracy / F1: **{_fmt(qa.get('qa_abstention_accuracy'), pct=True)}** / **{_fmt(qa.get('qa_abstention_f1'))}**",
        "",
        "## 3. Độ đồng thuận chấm mù (Human / Judge Agreement)",
        "",
    ])
    ag = summary.get("agreement", {})
    lines.extend([
        f"- Số cặp chấm đối chiếu: **{ag.get('paired_n', 0)}**",
        f"- Cohen's kappa (nhãn nhị phân): **{_fmt(ag.get('binary_cohens_kappa'))}**",
        f"- Spearman rho (tổng điểm): **{_fmt(ag.get('total_score_spearman_rho'))}**",
        "",
        "## 4. Chẩn đoán lỗi Pilot & Cổng khóa Prompt (Tuần 3)",
        "",
    ])
    diag = summary.get("pilot_diagnostics") or {}
    gates = diag.get("prompt_lock_gates") or {}
    for gate_name, gate_val in gates.items():
        badge = "PASS" if gate_val is True else ("FAIL" if gate_val is False else "N/A")
        lines.append(f"- `{gate_name}`: **{badge}**")
    top_modes = diag.get("top_failure_modes") or []
    if top_modes:
        lines.extend([
            "",
            "| Mã lỗi | Số lần | Bằng chứng mẫu | Gợi ý tinh chỉnh |",
            "|---|---:|---|---|",
        ])
        for mode in top_modes[:8]:
            ev = str(mode.get("sample_evidence", "")).replace("|", "/")[:110]
            sug = str(mode.get("sample_suggestion", "")).replace("|", "/")[:110]
            lines.append(f"| `{mode['code']}` | {mode['count']} | {ev} | {sug} |")
    else:
        lines.append("- Không ghi nhận lỗi hard/critic nào trong đợt chạy.")

    lines.extend([
        "",
        "## 5. Giới hạn & Ghi chú tái lập",
        "",
    ])
    lims = summary.get("limitations") or ["Không có ghi chú giới hạn bổ sung."]
    for item in lims:
        lines.append(f"- {item}")
    lines.append("")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Analyze V4.0 benchmark runs and judgments.")
    parser.add_argument("--runs", required=True, help="Path to runs.jsonl")
    parser.add_argument("--judgments", default=None, help="Optional path to judgments.jsonl")
    parser.add_argument("--qa-runs", default=None, help="Optional path to qa_runs.jsonl")
    parser.add_argument("--qa-judgments", default=None, help="Optional path to qa_judgments.jsonl")
    parser.add_argument("--chunks", default=None, help="Optional path to chunks.jsonl")
    parser.add_argument("--manifest", default=None, help="Optional path to manifest.json")
    parser.add_argument("--human-a", default=None, help="Optional JSONL annotations from rater A")
    parser.add_argument("--human-b", default=None, help="Optional JSONL annotations from rater B")
    parser.add_argument("--output-json", default=None, help="Write JSON summary to path")
    parser.add_argument("--output-md", default=None, help="Write Markdown report to path")
    args = parser.parse_args(argv)

    runs = [
        BaselineRunResult.model_validate_json(line)
        for line in Path(args.runs).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    judgments = (
        [
            BlindJudgeRecord.model_validate_json(line)
            for line in Path(args.judgments).read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        if args.judgments and Path(args.judgments).is_file()
        else []
    )
    qa_runs = (
        [json.loads(line) for line in Path(args.qa_runs).read_text(encoding="utf-8").splitlines() if line.strip()]
        if args.qa_runs and Path(args.qa_runs).is_file()
        else []
    )
    qa_judgments = (
        [
            QABlindJudgeRecord.model_validate_json(line)
            for line in Path(args.qa_judgments).read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        if args.qa_judgments and Path(args.qa_judgments).is_file()
        else []
    )
    from .run_benchmark import _select_active_objectives, load_corpus_and_syllabus

    default_chunks, syllabus, _ = load_corpus_and_syllabus(allow_mock_fallback=True)
    chunks: list[TextbookChunk] = default_chunks
    if args.chunks and Path(args.chunks).is_file() and Path(args.chunks).stat().st_size > 0:
        chunks = [
            TextbookChunk.model_validate_json(line)
            for line in Path(args.chunks).read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]

    manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8")) if args.manifest and Path(args.manifest).is_file() else None
    pricing = (manifest or {}).get("pricing_snapshot", DEFAULT_PRICING_SNAPSHOT)

    human_a = (
        [json.loads(line) for line in Path(args.human_a).read_text(encoding="utf-8").splitlines() if line.strip()]
        if args.human_a and Path(args.human_a).is_file()
        else []
    )
    human_b = (
        [json.loads(line) for line in Path(args.human_b).read_text(encoding="utf-8").splitlines() if line.strip()]
        if args.human_b and Path(args.human_b).is_file()
        else []
    )

    summary = analyze_all(
        runs,
        judgments=judgments,
        qa_runs=qa_runs,
        qa_judgments=qa_judgments,
        chunks=chunks,
        expected_objectives_by_lesson={
            lesson_id: [objective.id for objective in _select_active_objectives(entry)]
            for lesson_id, entry in syllabus.items()
        },
        pricing_snapshot=pricing,
        human_annotations_a=human_a,
        human_annotations_b=human_b,
        manifest=manifest,
    )
    md = render_markdown_report(summary)

    if args.output_json:
        Path(args.output_json).parent.mkdir(parents=True, exist_ok=True)
        Path(args.output_json).write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.output_md:
        Path(args.output_md).parent.mkdir(parents=True, exist_ok=True)
        Path(args.output_md).write_text(md, encoding="utf-8")
    if not args.output_json and not args.output_md:
        print(md)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
