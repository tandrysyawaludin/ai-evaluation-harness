"""Evaluation harness CLI.

Builds the seeded brokerage DB, runs both candidate systems over the gold
set (repeatedly, to measure pass-consistency under non-determinism),
computes confidence intervals and the paired McNemar test, calibrates the
judge, and writes results/results.json + results/report.md +
results/failures.csv (one row per failed question, for manual review).

By default the eval runs under two database seeds (42 and 1234) and
reports how stable the headline metrics are across them — the same
questions and systems, different database contents. Ground truth is the
gold SQL executed on each seed's data, so the comparison is fair: only
the data moves, never the questions.

Usage:  PYTHONPATH=src python -m evalharness.run_eval --runs 3
        PYTHONPATH=src python -m evalharness.run_eval --runs 3 --seeds 42 7
        PYTHONPATH=src python -m evalharness.run_eval --runs 3 --category count_by_date_range
        PYTHONPATH=src python -m evalharness.run_eval --compare old.json new.json
"""
import argparse
import hashlib
import json
import math
import os
import re
import sqlite3
import statistics
import subprocess
from collections import Counter, defaultdict

from .compare import compare_results, render_compare
from .db import build_db
from .failures import write_failures_csv
from .judge import DISAGREEMENT_PATTERNS, calibrate
from .metrics import (_where_conjuncts, canonicalise_sql, evaluate_system,
                     execute, normalise_sql)
from .stats import (bootstrap_ci, bootstrap_cohens_h_ci,
                    bootstrap_diff_ci,
                    bootstrap_group_stratified_diff_ci,
                    holm_bonferroni, mcnemar, paired_effect_size,
                    percentile, sample_size_for_difference,
                    system_agreement,
                    wilson_interval)
from .systems import SYSTEMS
from .validate import validate_gold, validate_labels

ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))

# Default seeds for the seed-sensitivity run: the long-standing primary
# seed plus one second seed. Any headline metric that moves a lot between
# them is seed noise, not a system property.
DEFAULT_SEEDS = (42, 1234)

# A headline metric is called stable when its largest swing across seeds
# is at most this many points — the same 5pp the sample-size estimator
# treats as the smallest improvement worth detecting.
STABILITY_THRESHOLD = 0.05


def load_jsonl(path):
    with open(path) as f:
        return [json.loads(line) for line in f if line.strip()]


def build_seed_sensitivity(per_seed):
    """Summarise headline-metric stability across per-seed results.

    `per_seed` maps a DB seed to that seed's full result dict (as returned
    by `_run_single_seed`). Returns per-seed headline numbers, the largest
    swing (max − min) of each headline metric across seeds, and whether
    every swing is within STABILITY_THRESHOLD.
    """
    per_seed_summary = {}
    for seed, res in per_seed.items():
        a, b = res["systems"]["system_a"], res["systems"]["system_b"]
        per_seed_summary[str(seed)] = {
            "system_a_accuracy": a["execution_accuracy"],
            "system_b_accuracy": b["execution_accuracy"],
            "accuracy_difference_b_minus_a": (
                res["comparison"]["accuracy_difference_b_minus_a"]),
            "system_a_correct": a["correct"],
            "system_b_correct": b["correct"],
            "n": a["n"],
            "mcnemar_p_value": res["comparison"]["mcnemar"]["p_value"],
        }

    def spread(key):
        vals = [s[key] for s in per_seed_summary.values()]
        return max(vals) - min(vals)

    spreads = {
        "system_a_accuracy": spread("system_a_accuracy"),
        "system_b_accuracy": spread("system_b_accuracy"),
        "accuracy_difference_b_minus_a": spread("accuracy_difference_b_minus_a"),
    }
    return {
        "seeds": sorted(per_seed),
        "per_seed": per_seed_summary,
        "spread": spreads,
        "stability_threshold": STABILITY_THRESHOLD,
        "stable": all(v <= STABILITY_THRESHOLD for v in spreads.values()),
    }


def build_seed_failure_stability(per_seed, gold):
    """Which failures are stable across DB seeds and which are seed-dependent.

    `per_seed` maps a DB seed to that seed's full result dict (as returned
    by `_run_single_seed`); `gold` is the gold set, in order. For each
    question and each system, the question fails under a subset of the
    seeds: under every seed it is a stable failure — a real weakness of
    the system, present whatever the data draw; under some seeds only it
    is seed-dependent — the answer flips with the data (a borderline
    query, a tie broken differently, an empty result on one draw), so
    fixing it means fixing the query's robustness, not a missing
    capability; under none it passes everywhere and is omitted from the
    per-question table.

    Returns the seeds, per-system counts and ids of stable and
    seed-dependent failures, and one row per question that fails under
    at least one seed for at least one system, with each system's
    failing seeds and status. Rows sort with questions carrying a
    stable failure first, then by question id, so the failures worth
    fixing first lead. Record ids must align with gold, as in
    build_split_half.
    """
    if not per_seed:
        raise ValueError(
            "cannot build seed failure stability: no seeds given")
    seeds = sorted(per_seed)
    n_seeds = len(seeds)

    failing = {}  # system -> question id -> seeds under which it fails
    for name in ("system_a", "system_b"):
        failing[name] = {}
        for seed in seeds:
            records = per_seed[seed]["systems"][name]["records"]
            if len(records) != len(gold):
                raise ValueError(
                    "cannot build seed failure stability: gold and record "
                    f"counts differ ({len(gold)} gold, {len(records)} "
                    f"{name} records for seed {seed})")
            for item, r in zip(gold, records):
                if r["id"] != item["id"]:
                    raise ValueError(
                        "cannot build seed failure stability: record ids "
                        f"misaligned with gold ({item['id']} vs "
                        f"{r['id']} for {name}, seed {seed})")
                if not r["execution_correct"]:
                    failing[name].setdefault(r["id"], []).append(seed)

    systems = {}
    for name in ("system_a", "system_b"):
        stable = sorted(qid for qid, s in failing[name].items()
                        if len(s) == n_seeds)
        dependent = sorted(qid for qid, s in failing[name].items()
                           if len(s) < n_seeds)
        systems[name] = {
            "stable_failure_count": len(stable),
            "seed_dependent_failure_count": len(dependent),
            "stable_failure_ids": stable,
            "seed_dependent_failure_ids": dependent,
        }

    rows = []
    for qid in sorted({qid for name in failing for qid in failing[name]}):
        item = next(g for g in gold if g["id"] == qid)
        row = {"id": qid, "category": item["category"],
               "difficulty": item["difficulty"]}
        for name in ("system_a", "system_b"):
            seeds_failed = failing[name].get(qid, [])
            if not seeds_failed:
                status = "passing"
            elif len(seeds_failed) == n_seeds:
                status = "stable_failure"
            else:
                status = "seed_dependent_failure"
            row[name] = {"failing_seeds": seeds_failed, "status": status}
        rows.append(row)
    rows.sort(key=lambda r: (
        0 if any(r[n]["status"] == "stable_failure"
                 for n in ("system_a", "system_b")) else 1,
        r["id"]))
    return {
        "seeds": seeds,
        "systems": systems,
        "questions": rows,
        "total_questions_with_any_failure": len(rows),
    }


# Gold-answer degeneracy kinds, in report order. The definitions are
# deliberately strict (see _gold_degeneracy_kind): a result mixing nulls,
# zeros and real values still discriminates, so it is not flagged.
GOLD_DEGENERACY_KINDS = ("empty", "all_null", "zero_only")


def _gold_degeneracy_kind(rows):
    """Classify a gold result that barely discriminates, or None.

    - "empty": no rows (or rows carrying no values at all) — any
      candidate returning nothing scores correct.
    - "all_null": at least one row and every cell is NULL — the
      aggregate-over-nothing shape (e.g. AVG over an empty filter).
    - "zero_only": at least one row and every cell is a numeric zero
      (booleans excluded) — a count/sum over nothing matching.

    Anything else returns None, including mixed null/zero results and
    results with text cells: those still carry information a wrong
    candidate is unlikely to reproduce by accident.
    """
    if not rows:
        return "empty"
    cells = [cell for row in rows for cell in row]
    if not cells:
        return "empty"
    if all(cell is None for cell in cells):
        return "all_null"
    if all(isinstance(cell, (int, float))
           and not isinstance(cell, bool) and cell == 0
           for cell in cells):
        return "zero_only"
    return None


def build_gold_degeneracy(conn, gold, seed=None):
    """Degenerate gold results under one DB seed.

    Executes every gold SQL on `conn` and flags the questions whose
    gold result is empty, all-null or zero-only. Such a question is
    weakly discriminating on this data draw: a candidate can score
    correct by returning the same trivial shape without answering the
    question, and a wrong candidate is barely distinguishable from a
    right one. Only flagged questions are listed, in gold order, with
    per-kind counts so the denominator stays auditable.
    """
    rows = []
    kind_counts = {kind: 0 for kind in GOLD_DEGENERACY_KINDS}
    for item in gold:
        gold_rows, gold_err = execute(conn, item["gold_sql"])
        if gold_err is not None:
            raise ValueError(
                f"gold SQL failed for {item['id']}: {gold_err}")
        kind = _gold_degeneracy_kind(gold_rows)
        if kind is None:
            continue
        kind_counts[kind] += 1
        rows.append({
            "id": item["id"],
            "category": item["category"],
            "difficulty": item["difficulty"],
            "kind": kind,
            "row_count": len(gold_rows),
        })
    return {
        "db_seed": seed,
        "gold_size": len(gold),
        "degenerate_count": len(rows),
        "degenerate_share": len(rows) / len(gold) if gold else 0.0,
        "kind_counts": kind_counts,
        "degenerate_ids": [row["id"] for row in rows],
        "rows": rows,
    }


def build_gold_degeneracy_audit(per_seed, gold):
    """Gold-answer degeneracy under each DB seed, summarised across seeds.

    `per_seed` maps a DB seed to that seed's full result dict (as
    returned by `_run_single_seed`, carrying its `gold_degeneracy`
    audit); `gold` is the gold set, in order. A question degenerate
    under every seed is always degenerate — the question or the data
    generator needs fixing, whatever the draw. One degenerate under
    some seeds only is sometimes degenerate — this draw happens to
    make it trivial, so its score contribution is seed luck. Rows
    list only questions degenerate under at least one seed, always-
    degenerate first, then by question id, with the kind under each
    seed (None where the gold result was healthy).
    """
    if not per_seed:
        raise ValueError(
            "cannot build gold degeneracy audit: no seeds given")
    seeds = sorted(per_seed)
    gold_by_id = {item["id"]: item for item in gold}

    kinds_by_id = {}  # question id -> {seed: kind}
    per_seed_summary = {}
    for seed in seeds:
        audit = per_seed[seed].get("gold_degeneracy")
        if audit is None:
            raise ValueError(
                "cannot build gold degeneracy audit: no gold degeneracy "
                f"audit for seed {seed}")
        if audit["gold_size"] != len(gold):
            raise ValueError(
                "cannot build gold degeneracy audit: gold and audit "
                f"counts differ ({len(gold)} gold, "
                f"{audit['gold_size']} audited for seed {seed})")
        per_seed_summary[str(seed)] = audit
        seen = set()
        for row in audit["rows"]:
            if row["id"] not in gold_by_id:
                raise ValueError(
                    "cannot build gold degeneracy audit: degenerate id "
                    f"{row['id']} for seed {seed} is not in the gold set")
            if row["id"] in seen:
                raise ValueError(
                    "cannot build gold degeneracy audit: duplicate "
                    f"degenerate id {row['id']} for seed {seed}")
            if row["kind"] not in GOLD_DEGENERACY_KINDS:
                raise ValueError(
                    "cannot build gold degeneracy audit: unknown "
                    f"degeneracy kind {row['kind']!r} for "
                    f"{row['id']}, seed {seed}")
            seen.add(row["id"])
            kinds_by_id.setdefault(row["id"], {})[seed] = row["kind"]

    questions = []
    for qid, kinds in kinds_by_id.items():
        item = gold_by_id[qid]
        degenerate_seeds = [s for s in seeds if s in kinds]
        questions.append({
            "id": qid,
            "category": item["category"],
            "difficulty": item["difficulty"],
            "status": ("always_degenerate"
                       if len(degenerate_seeds) == len(seeds)
                       else "sometimes_degenerate"),
            "degenerate_seeds": degenerate_seeds,
            "kinds_by_seed": {str(s): kinds.get(s) for s in seeds},
        })
    questions.sort(key=lambda q: (
        0 if q["status"] == "always_degenerate" else 1, q["id"]))
    always_ids = [q["id"] for q in questions
                  if q["status"] == "always_degenerate"]
    sometimes_ids = [q["id"] for q in questions
                     if q["status"] == "sometimes_degenerate"]
    return {
        "seeds": seeds,
        "kinds": list(GOLD_DEGENERACY_KINDS),
        "gold_size": len(gold),
        "per_seed": per_seed_summary,
        "questions": questions,
        "total_questions_with_any_degeneracy": len(questions),
        "always_degenerate_count": len(always_ids),
        "always_degenerate_ids": always_ids,
        "sometimes_degenerate_count": len(sometimes_ids),
        "sometimes_degenerate_ids": sometimes_ids,
    }


def build_win_loss(records_a, records_b):
    """Per-question win/loss table for the paired system comparison.

    Each question is one of four outcomes: both systems correct, both
    wrong, only A correct, or only B correct. The two discordant counts
    are exactly McNemar's b (A wrong, B right) and c (A right, B wrong),
    so this table is the auditable detail behind the test — it names the
    questions, not just the counts. Rows are ordered with the discordant
    questions first (B wins, then A wins), then both-wrong, then
    both-correct, each group sorted by question id.
    """
    if len(records_a) != len(records_b):
        raise ValueError(
            "cannot build win/loss table: record counts differ "
            f"({len(records_a)} vs {len(records_b)})")
    outcome_order = {"b_only": 0, "a_only": 1, "both_wrong": 2, "both_correct": 3}
    rows = []
    for ra, rb in zip(records_a, records_b):
        if ra["id"] != rb["id"]:
            raise ValueError(
                "cannot build win/loss table: record ids misaligned "
                f"({ra['id']} vs {rb['id']})")
        a_ok, b_ok = ra["execution_correct"], rb["execution_correct"]
        if a_ok and b_ok:
            outcome = "both_correct"
        elif not a_ok and not b_ok:
            outcome = "both_wrong"
        elif b_ok:
            outcome = "b_only"
        else:
            outcome = "a_only"
        rows.append({
            "id": ra["id"],
            "category": ra["category"],
            "difficulty": ra["difficulty"],
            "system_a_correct": a_ok,
            "system_b_correct": b_ok,
            "outcome": outcome,
        })
    rows.sort(key=lambda r: (outcome_order[r["outcome"]], r["id"]))
    counts = {k: sum(1 for r in rows if r["outcome"] == k)
              for k in outcome_order}
    return {"n": len(rows), "counts": counts, "rows": rows}


def build_split_half(gold, records_a, records_b):
    """Split-half reliability: per-system accuracy on each half of the
    gold set.

    The halves are interleaved by position (even-indexed questions in
    half 1, odd-indexed in half 2), not cut in the middle: gold.jsonl
    is grouped by category, so a contiguous cut would make the halves
    differ by category and conflate category difficulty with half
    difference. Interleaving keeps both halves spanning the whole set,
    so a gap between halves means the headline accuracy leans on one
    half of the questions, not on one kind of question.

    Returns per-half n and per-system accuracy, the B − A gap per half,
    and the largest half-to-half accuracy gap per system. A system is
    called balanced when its two halves agree within 5pp — the same
    smallest-difference threshold the sample-size estimator uses.
    """
    if len(records_a) != len(records_b) or len(records_a) != len(gold):
        raise ValueError(
            "cannot build split-half reliability: gold and record "
            f"counts differ ({len(gold)} gold, {len(records_a)} system_a, "
            f"{len(records_b)} system_b)")
    for item, ra, rb in zip(gold, records_a, records_b):
        if ra["id"] != item["id"] or rb["id"] != item["id"]:
            raise ValueError(
                "cannot build split-half reliability: record ids "
                f"misaligned with gold ({item['id']} vs {ra['id']} / "
                f"{rb['id']})")
    halves = {}
    for half, indices in (("half_1", range(0, len(gold), 2)),
                          ("half_2", range(1, len(gold), 2))):
        indices = list(indices)
        n = len(indices)
        a_correct = sum(1 for i in indices if records_a[i]["execution_correct"])
        b_correct = sum(1 for i in indices if records_b[i]["execution_correct"])
        halves[half] = {
            "n": n,
            "system_a_correct": a_correct,
            "system_b_correct": b_correct,
            "system_a_accuracy": a_correct / n if n else 0.0,
            "system_b_accuracy": b_correct / n if n else 0.0,
            "accuracy_difference_b_minus_a": (
                (b_correct - a_correct) / n if n else 0.0),
        }
    gaps = {
        "system_a": abs(halves["half_1"]["system_a_accuracy"]
                        - halves["half_2"]["system_a_accuracy"]),
        "system_b": abs(halves["half_1"]["system_b_accuracy"]
                        - halves["half_2"]["system_b_accuracy"]),
        "accuracy_difference_b_minus_a": abs(
            halves["half_1"]["accuracy_difference_b_minus_a"]
            - halves["half_2"]["accuracy_difference_b_minus_a"]),
    }
    return {
        "halves": halves,
        "gap": gaps,
        "balance_threshold": 0.05,
        "balanced": all(v <= 0.05 for v in gaps.values()),
    }


def build_flaky_questions(gold, per_question_correct, runs):
    """Questions correct on some repeated runs but not all.

    `per_question_correct[i]` counts how many of the `runs` repeated
    evaluations got gold[i] right. A question with 0 < count < runs is
    flaky: its contribution to the headline accuracy is luck, not
    capability. For a deterministic system the list is empty, which is
    itself the finding — the system is deterministic on this gold set.
    Rows are ordered least-consistent first, so the questions closest
    to a coin flip lead.
    """
    if runs < 1:
        raise ValueError("runs must be at least 1")
    if len(gold) != len(per_question_correct):
        raise ValueError(
            "cannot build flaky-question report: gold size and "
            f"per-question counts differ ({len(gold)} vs "
            f"{len(per_question_correct)})")
    rows = []
    for item, count in zip(gold, per_question_correct):
        if 0 < count < runs:
            rows.append({
                "id": item["id"],
                "category": item["category"],
                "difficulty": item["difficulty"],
                "correct_runs": count,
                "runs": runs,
                "fraction_correct": count / runs,
            })
    rows.sort(key=lambda r: (r["fraction_correct"], r["id"]))
    return {"runs": runs, "flaky_count": len(rows), "questions": rows}


def build_observed_difficulty(gold, per_question_correct_a,
                              per_question_correct_b, runs):
    """Observed difficulty index: how hard each question actually is.

    The declared difficulty (easy / medium / hard) is a label written
    when the gold question was authored; the observed difficulty is
    what the systems actually do with it. Each question's observed
    pass rate is the mean of the two systems' fractions correct over
    the `runs` repeated evaluations, so it ranges 0 (neither system
    ever passes it) to 1 (both systems pass it every time).

    Two flags follow from the extremes, where the label and the
    observation flatly disagree:

    * harder than labelled — labelled easy or medium, observed 0.0:
      no system ever passes it, so the label understates the question.
    * easier than labelled — labelled medium or hard, observed 1.0:
      both systems pass it every time, so the label overstates it.

    A flag is a candidate for re-labelling, not a verdict: a question
    can be hard for a system for the wrong reason (a blind spot, not
    intrinsic difficulty), which is why each flagged row carries its
    category. The per-difficulty mean pass rate is the aggregate
    version of the same check — if "medium" averages below "hard",
    the ladder itself is suspect, whatever any single question says.
    """
    if runs < 1:
        raise ValueError("runs must be at least 1")
    if not (len(gold) == len(per_question_correct_a)
            == len(per_question_correct_b)):
        raise ValueError(
            "cannot build observed-difficulty index: gold size and "
            f"per-question counts differ ({len(gold)} vs "
            f"{len(per_question_correct_a)} vs "
            f"{len(per_question_correct_b)})")
    questions = []
    for item, ca, cb in zip(gold, per_question_correct_a,
                            per_question_correct_b):
        frac_a = ca / runs
        frac_b = cb / runs
        questions.append({
            "id": item["id"],
            "category": item["category"],
            "difficulty": item["difficulty"],
            "system_a_fraction_correct": frac_a,
            "system_b_fraction_correct": frac_b,
            "observed_pass_rate": (frac_a + frac_b) / 2,
        })
    difficulty_order = {"easy": 0, "medium": 1, "hard": 2}
    by_difficulty = {}
    for q in questions:
        by_difficulty.setdefault(q["difficulty"], []).append(
            q["observed_pass_rate"])
    by_difficulty = {
        d: {"n": len(rates),
            "mean_observed_pass_rate": sum(rates) / len(rates)}
        for d, rates in sorted(
            by_difficulty.items(),
            key=lambda kv: (difficulty_order.get(kv[0], 99), kv[0]))}
    harder = [q for q in questions
              if q["difficulty"] in ("easy", "medium")
              and q["observed_pass_rate"] == 0.0]
    easier = [q for q in questions
              if q["difficulty"] in ("medium", "hard")
              and q["observed_pass_rate"] == 1.0]
    return {
        "runs": runs,
        "questions": questions,
        "by_difficulty": by_difficulty,
        "harder_than_labelled": harder,
        "easier_than_labelled": easier,
        "flagged_count": len(harder) + len(easier),
    }


# The fixed error taxonomy from metrics.categorise_error, in the order
# its docstring lists them: a missing answer, a crash, an empty answer,
# then the wrong-result split (join / aggregation / filter / generic).
ERROR_TYPES = ("no_sql_generated", "execution_error", "empty_result",
               "wrong_join", "wrong_aggregation", "wrong_filter",
               "wrong_result")


def _cross_tab_cells(records, groups, group_key):
    """Count one system's failures per group × error type.

    `groups` is the ordered list of group values (categories, or
    difficulties in easy → medium → hard order); every group × error
    cell exists, even when zero, so a column that is all zeros says
    that error never happens anywhere. `dominant_error[group]` is the
    error type with the most failures in that group — the failure mode
    to fix first for that kind of question — or None when the group
    has no failures; ties break in ERROR_TYPES order, so the result
    is deterministic.
    """
    cells = {g: {err: 0 for err in ERROR_TYPES} for g in groups}
    for r in records:
        if r["error"]:
            cells[r[group_key]][r["error"]] += 1
    group_totals = {g: sum(cells[g].values()) for g in groups}
    error_totals = {err: sum(cells[g][err] for g in groups)
                    for err in ERROR_TYPES}
    dominant = {}
    for g in groups:
        if group_totals[g] == 0:
            dominant[g] = None
        else:
            dominant[g] = max(ERROR_TYPES,
                              key=lambda e: cells[g][e])
    return {
        "cells": cells,
        "group_totals": group_totals,
        "error_totals": error_totals,
        "total_errors": sum(group_totals.values()),
        "dominant_error": dominant,
    }


def _cross_tab_for_records(records):
    """One system's error-type × category cross-tab."""
    categories = sorted({r["category"] for r in records})
    tab = _cross_tab_cells(records, categories, "category")
    tab["category_totals"] = tab.pop("group_totals")
    return tab


def build_error_cross_tab(records_a, records_b):
    """Error-type × category cross-tab for both systems.

    The per-category / per-difficulty tables say *where* a system is
    weak; this says *how* it is weak there — whether a category's
    failures are mostly wrong filters, wrong joins, wrong aggregations,
    or something else. A failure mode that clusters in one kind of
    question points at one fix; the same error spread evenly across
    categories points at a general weakness instead.
    """
    if len(records_a) != len(records_b):
        raise ValueError(
            "cannot build error cross-tab: record counts differ "
            f"({len(records_a)} vs {len(records_b)})")
    for ra, rb in zip(records_a, records_b):
        if ra["id"] != rb["id"]:
            raise ValueError(
                "cannot build error cross-tab: record ids misaligned "
                f"({ra['id']} vs {rb['id']})")
    categories = sorted({r["category"] for r in records_a}
                        | {r["category"] for r in records_b})
    return {
        "categories": categories,
        "error_types": list(ERROR_TYPES),
        "systems": {
            "system_a": _cross_tab_for_records(records_a),
            "system_b": _cross_tab_for_records(records_b),
        },
    }


# Difficulty order for the difficulty cross-tab: the ladder easy →
# medium → hard, with any unexpected label sorting after those,
# alphabetically.
DIFFICULTY_ORDER = {"easy": 0, "medium": 1, "hard": 2}


def _cross_tab_by_difficulty_for_records(records):
    """One system's error-type × difficulty cross-tab."""
    difficulties = sorted({r["difficulty"] for r in records},
                          key=lambda d: (DIFFICULTY_ORDER.get(d, 99), d))
    tab = _cross_tab_cells(records, difficulties, "difficulty")
    tab["difficulty_totals"] = tab.pop("group_totals")
    return tab


def build_error_cross_tab_by_difficulty(records_a, records_b):
    """Error-type × difficulty cross-tab for both systems.

    The category cross-tab says *how* a system is weak on each kind of
    question; this says whether that weakness is a hard-question problem
    or spans the whole ladder. A failure mode that dominates easy
    questions too is a basic capability gap, not a difficulty effect,
    while one that appears only at hard points at the reasoning the
    harder questions demand.
    """
    if len(records_a) != len(records_b):
        raise ValueError(
            "cannot build error cross-tab by difficulty: record counts "
            f"differ ({len(records_a)} vs {len(records_b)})")
    for ra, rb in zip(records_a, records_b):
        if ra["id"] != rb["id"]:
            raise ValueError(
                "cannot build error cross-tab by difficulty: record ids "
                f"misaligned ({ra['id']} vs {rb['id']})")
    difficulties = sorted({r["difficulty"] for r in records_a}
                          | {r["difficulty"] for r in records_b},
                          key=lambda d: (DIFFICULTY_ORDER.get(d, 99), d))
    return {
        "difficulties": difficulties,
        "error_types": list(ERROR_TYPES),
        "systems": {
            "system_a": _cross_tab_by_difficulty_for_records(records_a),
            "system_b": _cross_tab_by_difficulty_for_records(records_b),
        },
    }


# Relative-error bands for wrong scalar numeric answers. Sign flips and
# zero-gold answers are separate buckets: a sign flip is a direction
# error, not merely a large miss, and relative error is undefined when
# the gold answer is zero.
NEAR_MISS_BUCKETS = ("within_1pct", "within_5pct", "within_25pct",
                     "over_25pct", "sign_flip", "zero_gold")
NEAR_MISS_EXCLUSION_REASONS = ("candidate_execution_error",
                               "gold_not_scalar_numeric",
                               "candidate_not_scalar_numeric")


def _scalar_numeric(rows):
    """The single finite number in a one-row, one-column result.

    Returns None for empty, multi-row, multi-column, text, null, boolean,
    or non-finite results — the shapes a relative-error profile cannot
    describe honestly.
    """
    if not rows or len(rows) != 1 or len(rows[0]) != 1:
        return None
    value = rows[0][0]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value if math.isfinite(value) else None


def _numeric_near_miss_bucket(gold_value, candidate_value):
    """Bucket one wrong scalar numeric answer by relative error.

    Returns (bucket, relative_error). Relative error is None only for a
    zero gold answer, where the ratio is undefined. The small epsilon
    keeps mathematically exact 1% / 5% / 25% boundaries in their band
    despite binary floating-point representation.
    """
    if gold_value == 0:
        return "zero_gold", None
    relative_error = abs(candidate_value - gold_value) / abs(gold_value)
    if gold_value * candidate_value < 0:
        return "sign_flip", relative_error
    for threshold, bucket in ((0.01, "within_1pct"),
                              (0.05, "within_5pct"),
                              (0.25, "within_25pct")):
        if relative_error <= threshold + 1e-12:
            return bucket, relative_error
    return "over_25pct", relative_error


def build_numeric_near_misses(conn, records_a, records_b):
    """How close wrong scalar numeric answers were, per system.

    Execution accuracy is binary: an answer 1% off and an answer ten
    times too large are both simply wrong. For failures where both the
    gold and candidate results are a single finite number, this profile
    buckets the relative error (≤1%, ≤5%, ≤25%, >25%), separating sign
    flips and zero-gold answers, and reports the median relative error
    over nonzero-gold failures. Failures that cannot be described this
    way — candidate execution errors and non-scalar or non-numeric
    results — are counted by exclusion reason rather than silently
    dropped, so the eligible denominator is auditable.
    """
    if len(records_a) != len(records_b):
        raise ValueError(
            "cannot build numeric near-miss profile: record counts differ "
            f"({len(records_a)} vs {len(records_b)})")
    for ra, rb in zip(records_a, records_b):
        if ra["id"] != rb["id"]:
            raise ValueError(
                "cannot build numeric near-miss profile: record ids "
                f"misaligned ({ra['id']} vs {rb['id']})")

    def profile(records):
        rows = []
        excluded = Counter()
        total_wrong = 0
        for r in records:
            if r["execution_correct"]:
                continue
            total_wrong += 1
            gold_rows, gold_err = execute(conn, r["gold_sql"])
            if gold_err is not None:
                raise ValueError(
                    f"gold SQL failed for {r['id']}: {gold_err}")
            candidate_rows, candidate_err = execute(
                conn, r["candidate_sql"])
            gold_value = _scalar_numeric(gold_rows)
            candidate_value = _scalar_numeric(candidate_rows)
            if candidate_err is not None:
                excluded["candidate_execution_error"] += 1
                continue
            if gold_value is None:
                excluded["gold_not_scalar_numeric"] += 1
                continue
            if candidate_value is None:
                excluded["candidate_not_scalar_numeric"] += 1
                continue
            bucket, relative_error = _numeric_near_miss_bucket(
                gold_value, candidate_value)
            rows.append({
                "id": r["id"],
                "category": r["category"],
                "difficulty": r["difficulty"],
                "error": r.get("error"),
                "gold_value": gold_value,
                "candidate_value": candidate_value,
                "relative_error": relative_error,
                "bucket": bucket,
            })

        bucket_counts = {bucket: 0 for bucket in NEAR_MISS_BUCKETS}
        for row in rows:
            bucket_counts[row["bucket"]] += 1
        eligible = len(rows)
        relative_errors = [row["relative_error"] for row in rows
                           if row["relative_error"] is not None]
        near_rows = sorted(
            (row for row in rows
             if row["bucket"] in ("within_1pct", "within_5pct")),
            key=lambda row: (row["relative_error"], row["id"]))
        return {
            "total_wrong": total_wrong,
            "eligible_wrong": eligible,
            "excluded_wrong": total_wrong - eligible,
            "excluded_reasons": {
                reason: excluded[reason]
                for reason in NEAR_MISS_EXCLUSION_REASONS},
            "bucket_counts": bucket_counts,
            "bucket_shares": {
                bucket: (bucket_counts[bucket] / eligible
                         if eligible else 0.0)
                for bucket in NEAR_MISS_BUCKETS},
            "near_miss_count": len(near_rows),
            "near_miss_share": (len(near_rows) / eligible
                                if eligible else 0.0),
            "near_miss_ids": [row["id"] for row in near_rows],
            "median_relative_error": (
                statistics.median(relative_errors)
                if relative_errors else None),
            "rows": rows,
        }

    return {
        "buckets": list(NEAR_MISS_BUCKETS),
        "systems": {
            "system_a": profile(records_a),
            "system_b": profile(records_b),
        },
    }


def build_coverage_matrix(gold, thin_threshold=3):
    """Category × difficulty coverage of the gold set.

    Every observed category is crossed with every observed difficulty,
    so a category that never tests a difficulty shows up as an empty
    cell rather than silently disappearing. A cell with fewer than
    `thin_threshold` questions is thin: its per-category / per-difficulty
    accuracy rests on too few questions to mean much, and growing the
    gold set should start there. Difficulties order easy → medium →
    hard; any unexpected value sorts after those, alphabetically.
    """
    difficulty_order = {"easy": 0, "medium": 1, "hard": 2}
    categories = sorted({item["category"] for item in gold})
    difficulties = sorted({item["difficulty"] for item in gold},
                          key=lambda d: (difficulty_order.get(d, 99), d))
    cells = {cat: {diff: 0 for diff in difficulties} for cat in categories}
    for item in gold:
        cells[item["category"]][item["difficulty"]] += 1
    empty_cells = [{"category": cat, "difficulty": diff}
                   for cat in categories for diff in difficulties
                   if cells[cat][diff] == 0]
    thin_cells = [{"category": cat, "difficulty": diff,
                   "count": cells[cat][diff]}
                  for cat in categories for diff in difficulties
                  if 0 < cells[cat][diff] < thin_threshold]
    return {
        "thin_threshold": thin_threshold,
        "categories": categories,
        "difficulties": difficulties,
        "cells": cells,
        "total_cells": len(categories) * len(difficulties),
        "empty_cells": empty_cells,
        "thin_cells": thin_cells,
    }


def build_category_concentration(gold, dominance_threshold=0.25):
    """How concentrated the gold set is in its largest categories.

    Per-category accuracy only stratifies the headline if no one
    category carries it: a gold set that is half one category mostly
    measures that category, whatever the category count says. This
    profile makes the weighting explicit — each category's share of
    the questions, the largest share, and the Shannon entropy of the
    share distribution in bits. The effective number of categories,
    2 ** entropy, translates entropy back into category units: it
    equals the category count for a perfectly even set and falls
    toward 1 as one category takes over, so "20 categories, effective
    14.5" says the set behaves like fourteen-odd evenly sized ones.
    Normalised entropy divides by log2(category_count), the entropy
    of that even set, giving 1.0 for even and 0.0 for a single
    category. A set whose largest category exceeds
    `dominance_threshold` of all questions is flagged dominated.

    Categories sort by count descending, then name, so ties are
    stable. An empty gold set has no largest category and zero
    entropy / effective categories rather than a division by zero.
    Under `--category` the profile describes the filtered subset
    actually run, which is the weighting behind that run's headline.
    """
    counts = Counter(item["category"] for item in gold)
    total = len(gold)
    categories = {}
    for cat in sorted(counts, key=lambda c: (-counts[c], c)):
        categories[cat] = {
            "count": counts[cat],
            "share": counts[cat] / total if total else 0.0,
        }
    largest_count = max(counts.values()) if counts else 0
    largest_categories = [cat for cat in categories
                          if counts[cat] == largest_count] if counts else []
    largest_share = largest_count / total if total else 0.0
    entropy = -sum(v["share"] * math.log2(v["share"])
                   for v in categories.values() if v["share"] > 0)
    max_entropy = math.log2(len(counts)) if len(counts) > 1 else 0.0
    return {
        "dominance_threshold": dominance_threshold,
        "total_questions": total,
        "category_count": len(counts),
        "categories": categories,
        "largest_category": largest_categories[0] if largest_categories else None,
        "largest_categories": largest_categories,
        "largest_count": largest_count,
        "largest_share": largest_share,
        "shannon_entropy_bits": entropy,
        "max_entropy_bits": max_entropy,
        "normalised_entropy": entropy / max_entropy if max_entropy else 0.0,
        "effective_number_of_categories": 2 ** entropy if counts else 0.0,
        "dominated": largest_share > dominance_threshold,
    }


def build_label_coverage(gold, labels, thin_threshold=3):
    """Per-category human-label coverage of the gold set.

    The judge is calibrated on the human labels, so a category with
    no labels is a category the calibration says nothing about — the
    kappa there is unmeasured, not good. Each label carries the
    category of the gold question its gold answer mirrors (see
    judge.build_human_labels), so a category's label count is the
    count of labels mirroring its questions.

    `share` is labels per gold question in the category, not a
    fraction of questions covered: a mirrored gold answer usually
    carries two labels (one correct, one incorrect candidate), so a
    fully labelled category scores around 2.00, and a share above 1
    is normal, not an error. A category with no labels has status
    "none"; one with fewer than `thin_threshold` labels is "thin".

    Labels whose category has no gold question in this run — the
    `--category` case, where the run covers a subset of the gold
    set — are out of scope for this run's coverage and are not
    counted. The builder assumes schema-valid labels (see
    validate.validate_labels).
    """
    categories = sorted({item["category"] for item in gold})
    gold_counts = Counter(item["category"] for item in gold)
    label_counts = Counter(l.get("category") for l in labels
                           if l.get("category") in gold_counts)
    per_category = {}
    for cat in categories:
        n_labels = label_counts.get(cat, 0)
        n_gold = gold_counts[cat]
        if n_labels == 0:
            status = "none"
        elif n_labels < thin_threshold:
            status = "thin"
        else:
            status = "covered"
        per_category[cat] = {
            "gold_questions": n_gold,
            "label_count": n_labels,
            "share": n_labels / n_gold if n_gold else 0.0,
            "status": status,
        }
    counted = sum(label_counts.values())
    return {
        "thin_threshold": thin_threshold,
        "categories": per_category,
        "no_label_categories": [cat for cat in categories
                                if per_category[cat]["status"] == "none"],
        "thin_categories": [{"category": cat,
                             "label_count": per_category[cat]["label_count"]}
                            for cat in categories
                            if per_category[cat]["status"] == "thin"],
        "total_labels": counted,
        "total_gold_questions": len(gold),
        "overall_share": counted / len(gold) if gold else 0.0,
    }


def _normalise_question(question):
    """Question text with case, punctuation and whitespace ignored.

    "How many orders?" and "how many orders" are the same question
    typed twice; the normalisation makes that visible. Numbers and
    dates survive (they are part of what the question asks), so two
    questions over different date ranges stay distinct.
    """
    s = re.sub(r"[^\w\s]", "", (question or "").lower())
    return re.sub(r"\s+", " ", s).strip()


def profile_gold_sql(sql):
    """Complexity of one gold SQL statement: joins, filters, aggregates.

    `joins` counts JOIN keywords; `filters` counts the top-level
    conjuncts of the WHERE clause — a BETWEEN ... AND ... range counts
    as one filter, reusing metrics._where_conjuncts, whose BETWEEN
    protection keeps the range's inner AND from splitting the clause;
    `aggregates` counts COUNT / SUM / AVG / MIN / MAX calls, wherever
    they appear (SELECT, ORDER BY). Identical repeated conjuncts
    collapse to one, as in _where_conjuncts, and a statement with no
    WHERE clause has zero filters.
    """
    s = normalise_sql(sql)
    return {
        "joins": len(re.findall(r"\bjoin\b", s)),
        "filters": len(_where_conjuncts(s)),
        "aggregates": len(re.findall(
            r"\b(?:count|sum|avg|min|max)\s*\(", s)),
    }


def build_gold_complexity(gold):
    """Per-question SQL complexity, summarised per category.

    Each gold question is profiled by its gold SQL (see
    profile_gold_sql): how many joins, filters and aggregates it
    carries, and their sum as the question's total complexity. The
    per-category summary averages each component over the category's
    questions and records the maxima, so a category whose questions
    are join-heavy or filter-heavy shows up directly — and so the
    difficulty labels can be checked against what the SQL actually
    asks: a category labelled easy whose gold SQL joins two tables
    and filters twice is mislabelled, not easy. `most_complex` lists
    the five questions with the highest total complexity (ties broken
    by question id), the gold rows to re-check first when a category
    looks harder than its label says.
    """
    questions = []
    for item in gold:
        profile = profile_gold_sql(item.get("gold_sql", ""))
        questions.append({
            "id": item["id"],
            "category": item["category"],
            "difficulty": item["difficulty"],
            **profile,
            "total": (profile["joins"] + profile["filters"]
                      + profile["aggregates"]),
        })
    by_cat = {}
    for q in questions:
        by_cat.setdefault(q["category"], []).append(q)
    categories = {}
    for cat in sorted(by_cat):
        qs = by_cat[cat]
        n = len(qs)
        categories[cat] = {
            "n": n,
            "mean_joins": sum(q["joins"] for q in qs) / n,
            "mean_filters": sum(q["filters"] for q in qs) / n,
            "mean_aggregates": sum(q["aggregates"] for q in qs) / n,
            "mean_total": sum(q["total"] for q in qs) / n,
            "max_joins": max(q["joins"] for q in qs),
            "max_filters": max(q["filters"] for q in qs),
            "max_aggregates": max(q["aggregates"] for q in qs),
            "max_total": max(q["total"] for q in qs),
        }
    n = len(questions)
    most_complex = sorted(questions,
                          key=lambda q: (-q["total"], q["id"]))[:5]
    overall = {
        "n": n,
        "mean_joins": (sum(q["joins"] for q in questions) / n
                       if n else 0.0),
        "mean_filters": (sum(q["filters"] for q in questions) / n
                         if n else 0.0),
        "mean_aggregates": (sum(q["aggregates"] for q in questions) / n
                            if n else 0.0),
        "mean_total": (sum(q["total"] for q in questions) / n
                       if n else 0.0),
        "most_complex": [
            {"id": q["id"], "category": q["category"],
             "difficulty": q["difficulty"], "joins": q["joins"],
             "filters": q["filters"], "aggregates": q["aggregates"],
             "total": q["total"]}
            for q in most_complex],
    }
    return {"questions": questions, "categories": categories,
            "overall": overall}


COMPLEXITY_COMPONENTS = ("joins", "filters", "aggregates")


def _complexity_delta_summary(rows):
    """Candidate-minus-gold complexity summary for a row subset.

    Rows without candidate SQL are counted (`n_no_sql`) but excluded
    from every mean and share: no query at all is a generation
    failure, not an under-built query, and folding it in as a
    zero-complexity candidate would drag the delta down for a
    reason that has nothing to do with query shape. Means and
    shares are None (not 0.0) when no row carries SQL — there is
    no delta to report, and 0 would claim the candidate matched
    gold. `matched_total` (delta total exactly zero) and
    `profile_match` (every component delta zero) are kept apart:
    a candidate that drops a join and adds a filter matches on
    total while building a different query.
    """
    with_sql = [r for r in rows if r["has_sql"]]
    n = len(with_sql)

    def mean(values):
        return statistics.fmean(values) if values else None

    def share(count):
        return count / n if n else None

    over = sum(1 for r in with_sql
               if r["classification"] == "over_built")
    under = sum(1 for r in with_sql
                if r["classification"] == "under_built")
    matched = sum(1 for r in with_sql
                  if r["classification"] == "matched_total")
    profile = sum(1 for r in with_sql if r["profile_match"])
    summary = {
        "n": len(rows),
        "n_with_sql": n,
        "n_no_sql": len(rows) - n,
        "mean_delta_total": mean(
            [r["delta"]["total"] for r in with_sql]),
        "median_delta_total": (
            statistics.median([r["delta"]["total"] for r in with_sql])
            if with_sql else None),
        "mean_abs_delta_total": mean(
            [abs(r["delta"]["total"]) for r in with_sql]),
        "over_built_count": over,
        "over_built_share": share(over),
        "under_built_count": under,
        "under_built_share": share(under),
        "matched_total_count": matched,
        "matched_total_share": share(matched),
        "profile_match_count": profile,
        "profile_match_share": share(profile),
    }
    for component in COMPLEXITY_COMPONENTS:
        summary[f"mean_candidate_{component}"] = mean(
            [r["candidate"][component] for r in with_sql])
        summary[f"mean_gold_{component}"] = mean(
            [r["gold"][component] for r in with_sql])
        summary[f"mean_delta_{component}"] = mean(
            [r["delta"][component] for r in with_sql])
    summary["mean_candidate_total"] = mean(
        [r["candidate"]["total"] for r in with_sql])
    summary["mean_gold_total"] = mean(
        [r["gold"]["total"] for r in with_sql])
    return summary


def build_candidate_complexity_delta(gold, records_a, records_b):
    """Each system's SQL complexity against gold, by outcome.

    The gold complexity profile says what the questions demand; it
    does not say what the systems actually write. This profiles
    every candidate statement with the same joins / filters /
    aggregates counter as the gold SQL and takes the difference,
    candidate minus gold, per question. A positive total delta is
    an over-built query (extra joins, filters or aggregates the
    question did not need); a negative one is under-built (a
    dropped join or filter — the classic wrong_join / wrong_filter
    shape). Split by correct vs incorrect, the pattern separates
    harmless verbosity (over-built but still right) from the
    complexity gap that actually costs accuracy: failures whose
    mean delta sits well below the correct answers' are missing
    query parts, while failures well above are piling on parts
    that break the result.

    Candidate SQL that failed to execute is still profiled — it is
    a query the system built, however broken. No SQL at all is
    counted separately and excluded from the means (see
    _complexity_delta_summary). Records must align with gold by
    id, as in build_per_category. Under `--category` the profile
    describes the filtered subset actually run.
    """
    if len(records_a) != len(records_b) or len(records_a) != len(gold):
        raise ValueError(
            "cannot build candidate complexity delta: gold and record "
            f"counts differ ({len(gold)} gold, {len(records_a)} system_a, "
            f"{len(records_b)} system_b)")
    for item, ra, rb in zip(gold, records_a, records_b):
        if ra["id"] != item["id"] or rb["id"] != item["id"]:
            raise ValueError(
                "cannot build candidate complexity delta: record ids "
                f"misaligned with gold ({item['id']} vs {ra['id']} / "
                f"{rb['id']})")

    def profile_with_total(sql):
        profile = profile_gold_sql(sql)
        return {**profile,
                "total": sum(profile[c] for c in COMPLEXITY_COMPONENTS)}

    def system_block(records):
        questions = []
        for item, record in zip(gold, records):
            gold_profile = profile_with_total(item.get("gold_sql", ""))
            candidate_sql = record.get("candidate_sql") or ""
            has_sql = bool(candidate_sql.strip())
            candidate = profile_with_total(candidate_sql)
            if has_sql:
                delta = {c: candidate[c] - gold_profile[c]
                         for c in COMPLEXITY_COMPONENTS}
                delta["total"] = candidate["total"] - gold_profile["total"]
                if delta["total"] > 0:
                    classification = "over_built"
                elif delta["total"] < 0:
                    classification = "under_built"
                else:
                    classification = "matched_total"
                profile_match = all(delta[c] == 0
                                    for c in COMPLEXITY_COMPONENTS)
            else:
                delta = None
                classification = "no_sql"
                profile_match = False
            questions.append({
                "id": item["id"],
                "category": item["category"],
                "difficulty": item["difficulty"],
                "execution_correct": bool(record["execution_correct"]),
                "has_sql": has_sql,
                "candidate": candidate,
                "gold": gold_profile,
                "delta": delta,
                "classification": classification,
                "profile_match": profile_match,
            })
        correct = [q for q in questions if q["execution_correct"]]
        incorrect = [q for q in questions
                     if not q["execution_correct"]]
        summaries = {
            "overall": _complexity_delta_summary(questions),
            "correct": _complexity_delta_summary(correct),
            "incorrect": _complexity_delta_summary(incorrect),
        }

        def outcome_gap(key):
            inc = summaries["incorrect"][key]
            cor = summaries["correct"][key]
            if inc is None or cor is None:
                return None
            return inc - cor

        def extremes(sign):
            rows = [q for q in questions if q["has_sql"]
                    and sign * q["delta"]["total"] > 0]
            rows.sort(key=lambda q: (-sign * q["delta"]["total"],
                                     q["id"]))
            return [{
                "id": q["id"], "category": q["category"],
                "difficulty": q["difficulty"],
                "execution_correct": q["execution_correct"],
                "candidate_total": q["candidate"]["total"],
                "gold_total": q["gold"]["total"],
                "delta": q["delta"],
            } for q in rows[:5]]

        return {
            **summaries,
            "incorrect_minus_correct_mean_delta_total": outcome_gap(
                "mean_delta_total"),
            "incorrect_minus_correct_mean_abs_delta_total": outcome_gap(
                "mean_abs_delta_total"),
            "most_over_built": extremes(1),
            "most_under_built": extremes(-1),
            "questions": questions,
        }

    return {
        "total_questions": len(gold),
        "systems": {
            "system_a": system_block(records_a),
            "system_b": system_block(records_b),
        },
    }


# The SQL constructs a text-to-SQL gold set is expected to exercise.
# A construct no gold query uses is a capability the headline accuracy
# says nothing about — a system can score perfectly here and still be
# unable to write a HAVING clause. Patterns match against SQL with
# string literals, quoted identifiers and comments blanked out (see
# `_blank_sql_literals`), so a status value of 'group by' or a column
# named "order" cannot register as a clause.
SQL_CONSTRUCTS = (
    ("where_clause", "WHERE clause", r"\bwhere\b"),
    ("join", "JOIN", r"\bjoin\b"),
    ("aggregate_function", "aggregate function",
     r"\b(?:count|sum|avg|min|max)\s*\("),
    ("distinct", "DISTINCT", r"\bdistinct\b"),
    ("group_by", "GROUP BY", r"\bgroup\s+by\b"),
    ("having", "HAVING", r"\bhaving\b"),
    ("order_by", "ORDER BY", r"\border\s+by\b"),
    ("limit", "LIMIT", r"\blimit\b"),
    ("between", "BETWEEN", r"\bbetween\b"),
    ("in_list", "IN list", r"\bin\s*\("),
    ("like", "LIKE", r"\blike\b"),
    ("is_null", "IS NULL", r"\bis\s+(?:not\s+)?null\b"),
    ("case_expression", "CASE expression", r"\bcase\b"),
    ("subquery", "subquery", r"\(\s*select\b"),
    ("union", "UNION", r"\bunion\b"),
)


def _blank_sql_literals(sql):
    """SQL with literals, quoted identifiers and comments blanked.

    Single-quoted strings (with '' as an escaped quote), double-quoted
    / backtick / bracketed identifiers, and -- / /* */ comments are
    replaced by spaces, leaving only the statement's own keywords and
    punctuation for construct detection to match against.
    """
    s = sql or ""
    out = []
    i, n = 0, len(s)
    while i < n:
        ch = s[i]
        if ch in "'\"`":
            j = i + 1
            while j < n:
                if s[j] == ch:
                    if ch == "'" and j + 1 < n and s[j + 1] == "'":
                        j += 2
                        continue
                    j += 1
                    break
                j += 1
            out.append(" ")
            i = j
        elif ch == "[":
            j = s.find("]", i + 1)
            out.append(" ")
            i = n if j == -1 else j + 1
        elif s.startswith("--", i):
            j = s.find("\n", i)
            out.append(" ")
            i = n if j == -1 else j
        elif s.startswith("/*", i):
            j = s.find("*/", i + 2)
            out.append(" ")
            i = n if j == -1 else j + 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def detect_sql_constructs(sql):
    """Keys of the SQL_CONSTRUCTS present in one statement, in the
    defined order. `IN (SELECT ...)` registers as both an IN list and
    a subquery: both capabilities are exercised by that one query."""
    blanked = _blank_sql_literals(sql)
    return [key for key, _label, pattern in SQL_CONSTRUCTS
            if re.search(pattern, blanked, re.IGNORECASE)]


def build_gold_construct_coverage(gold, thin_threshold=3):
    """Which SQL constructs the gold set exercises, and which it never
    touches.

    Category and difficulty coverage say how the questions are
    distributed; they do not say what SQL a system must be able to
    write to answer them. A gold set with no HAVING, subquery or CASE
    anywhere measures none of those capabilities, however balanced its
    categories look. Each construct in SQL_CONSTRUCTS is counted over
    the gold SQL: absent (no question uses it — the capability is
    unmeasured), thin (fewer than `thin_threshold` questions — a
    per-construct reading would rest on too little), or covered.
    Constructs sort by count descending, then key, so the unmeasured
    ones sink to the bottom of the table where the verdict names
    them. The per-question construct list is kept so any count can be
    audited back to the questions behind it. Under `--category` the
    profile describes the filtered subset actually run.
    """
    questions = []
    counts = Counter()
    categories = {key: set() for key, _label, _p in SQL_CONSTRUCTS}
    for item in gold:
        constructs = detect_sql_constructs(item.get("gold_sql", ""))
        questions.append({
            "id": item["id"],
            "category": item["category"],
            "difficulty": item.get("difficulty"),
            "constructs": constructs,
        })
        for key in constructs:
            counts[key] += 1
            categories[key].add(item["category"])
    total = len(gold)
    constructs = {}
    for key, label, _pattern in sorted(
            SQL_CONSTRUCTS, key=lambda c: (-counts[c[0]], c[0])):
        count = counts[key]
        if count == 0:
            status = "absent"
        elif count < thin_threshold:
            status = "thin"
        else:
            status = "covered"
        constructs[key] = {
            "label": label,
            "count": count,
            "share": count / total if total else 0.0,
            "categories": sorted(categories[key]),
            "status": status,
        }
    return {
        "thin_threshold": thin_threshold,
        "total_questions": total,
        "construct_count": len(SQL_CONSTRUCTS),
        "covered_count": sum(1 for v in constructs.values()
                             if v["status"] == "covered"),
        "absent_constructs": [key for key, v in constructs.items()
                              if v["status"] == "absent"],
        "thin_constructs": [{"construct": key, "count": v["count"]}
                            for key, v in constructs.items()
                            if v["status"] == "thin"],
        "constructs": constructs,
        "questions": questions,
    }


def build_per_construct_accuracy(gold, records_a, records_b,
                                 thin_threshold=3):
    """Execution accuracy on the questions exercising each construct.

    Construct coverage counts how many gold questions use each SQL
    construct; it does not say whether either system can actually
    write that construct. This is the accuracy version: for each
    construct in SQL_CONSTRUCTS, the questions whose gold SQL uses
    it, and each system's accuracy on exactly those questions, with
    a Wilson 95% CI — a construct carried by three questions can
    show 100% while meaning almost nothing, and the interval says
    so. The B − A difference per construct shows where the
    improvement actually lives: a gain concentrated in JOIN
    questions is a join fix, not a general improvement.

    Constructs overlap — one question can carry WHERE, JOIN and an
    aggregate at once — so the per-construct counts sum to more
    than the gold-set size and the accuracies are readings on
    overlapping subsets, not a partition. Absent constructs (no
    gold question uses them) carry n = 0 and None accuracies: the
    capability is unmeasured, and None says that where 0% would
    claim the systems fail at it. Thin constructs (fewer than
    `thin_threshold` questions) are flagged with the same status
    vocabulary as construct coverage. Constructs keep the
    SQL_CONSTRUCTS defined order, so the table reads clause by
    clause rather than reshuffling as counts change. Records must
    align with gold by id, as in build_per_category. Under
    `--category` the table describes the filtered subset actually
    run.
    """
    if len(records_a) != len(records_b) or len(records_a) != len(gold):
        raise ValueError(
            "cannot build per-construct accuracy: gold and record "
            f"counts differ ({len(gold)} gold, {len(records_a)} system_a, "
            f"{len(records_b)} system_b)")
    for item, ra, rb in zip(gold, records_a, records_b):
        if ra["id"] != item["id"] or rb["id"] != item["id"]:
            raise ValueError(
                "cannot build per-construct accuracy: record ids "
                f"misaligned with gold ({item['id']} vs {ra['id']} / "
                f"{rb['id']})")
    tallies = {key: {"n": 0, "a": 0, "b": 0}
               for key, _label, _p in SQL_CONSTRUCTS}
    for item, ra, rb in zip(gold, records_a, records_b):
        for key in detect_sql_constructs(item.get("gold_sql", "")):
            t = tallies[key]
            t["n"] += 1
            t["a"] += int(ra["execution_correct"])
            t["b"] += int(rb["execution_correct"])
    total = len(gold)
    constructs = {}
    for key, label, _pattern in SQL_CONSTRUCTS:
        t = tallies[key]
        n = t["n"]
        if n == 0:
            status = "absent"
        elif n < thin_threshold:
            status = "thin"
        else:
            status = "covered"
        constructs[key] = {
            "label": label,
            "n": n,
            "share": n / total if total else 0.0,
            "status": status,
            "system_a_correct": t["a"],
            "system_b_correct": t["b"],
            "system_a_accuracy": t["a"] / n if n else None,
            "system_b_accuracy": t["b"] / n if n else None,
            "system_a_wilson_95ci": (wilson_interval(t["a"], n)
                                     if n else None),
            "system_b_wilson_95ci": (wilson_interval(t["b"], n)
                                     if n else None),
            "difference_b_minus_a": ((t["b"] - t["a"]) / n
                                     if n else None),
        }
    return {
        "thin_threshold": thin_threshold,
        "total_questions": total,
        "construct_count": len(SQL_CONSTRUCTS),
        "absent_constructs": [key for key, v in constructs.items()
                              if v["status"] == "absent"],
        "thin_constructs": [{"construct": key, "count": v["n"]}
                            for key, v in constructs.items()
                            if v["status"] == "thin"],
        "constructs": constructs,
    }


# Keywords that are never table or column references. Column names in
# the schema (name, side, status, ...) are deliberately absent: they
# are exactly what schema coverage looks for.
_SQL_KEYWORDS = frozenset("""
    select from where join left right inner outer full cross on group
    by having order limit offset distinct as and or not in is null
    like between case when then else end union all intersect except
    exists asc desc cast collate glob escape returning window over
    partition rows range unbounded preceding following current row
    """.split())


def _schema_from_conn(conn):
    """{table: [column, ...]} for the live database, in creation
    order, read from sqlite_master / PRAGMA table_info so the
    coverage profile follows the schema the gold SQL actually runs
    against instead of a copy that can drift."""
    schema = {}
    tables = [row[0] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' "
        "AND name NOT LIKE 'sqlite_%' ORDER BY rowid")]
    for table in tables:
        quoted = '"' + table.replace('"', '""') + '"'
        schema[table] = [row[1] for row in conn.execute(
            f"PRAGMA table_info({quoted})")]
    return schema


def _sql_tokens(sql):
    """Lowercased identifier / punctuation tokens of one statement.

    String literals and comments are dropped, so a status value of
    'orders' cannot register as a table reference; numeric literals
    collapse to a single "0" token so `2 * price` still reads as
    multiplication, not a wildcard;
    quoted identifiers ("symbol", `symbol`, [symbol]) are kept,
    unquoted, because they can be real references. Only the
    punctuation schema detection needs (. * ( ) ,) is kept.
    """
    s = sql or ""
    tokens = []
    i, n = 0, len(s)
    while i < n:
        ch = s[i]
        if ch == "'":
            i += 1
            while i < n:
                if s[i] == "'":
                    if i + 1 < n and s[i + 1] == "'":
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
        elif s.startswith("--", i):
            j = s.find("\n", i)
            i = n if j == -1 else j
        elif s.startswith("/*", i):
            j = s.find("*/", i + 2)
            i = n if j == -1 else j + 2
        elif ch in '"`':
            j = s.find(ch, i + 1)
            j = n if j == -1 else j
            tokens.append(s[i + 1:j].lower())
            i = j + 1
        elif ch == "[":
            j = s.find("]", i + 1)
            j = n if j == -1 else j
            tokens.append(s[i + 1:j].lower())
            i = j + 1
        elif ch.isalpha() or ch == "_":
            j = i + 1
            while j < n and (s[j].isalnum() or s[j] == "_"):
                j += 1
            tokens.append(s[i:j].lower())
            i = j
        elif ch.isdigit():
            j = i + 1
            while j < n and (s[j].isdigit() or s[j] == "."):
                j += 1
            tokens.append("0")
            i = j
        else:
            if ch in ".*(),":
                tokens.append(ch)
            i += 1
    return tokens


def detect_schema_references(sql, schema):
    """Tables and columns one statement references, against `schema`
    ({table: [column, ...]}, as from `_schema_from_conn`).

    Table references come from FROM / JOIN factors (including a
    comma-separated FROM list and tables inside subqueries), with
    their aliases remembered. A qualified `alias.column` resolves
    through that alias map; an unqualified column is attributed to
    the one referenced table that has it, looking at the tables of
    its own query level first so a subquery's columns are not made
    ambiguous by an outer join. `SELECT *` / `alias.*`
    expand to every column of the referenced table(s), but the `*`
    in COUNT(*) counts rows, not columns, and the `*` in
    `quantity * price` is multiplication — neither expands.
    A bare or AS alias definition is not a column reference, and
    neither is a function name.

    References that cannot be attributed — a qualified name whose
    table has no such column, an unqualified schema column none of
    the referenced tables has, or a column several referenced tables
    share (ambiguous SQL) — are returned as `unresolved` rather than
    counted for a table they may not belong to. Tables and columns
    come back in schema order, columns as "table.column".
    """
    tables_by_lower = {t.lower(): t for t in schema}
    columns_by_lower = {t: {c.lower(): c for c in cols}
                        for t, cols in schema.items()}
    tokens = _sql_tokens(sql)
    # Parenthesis depth per token, so an unqualified column inside a
    # subquery is attributed to the subquery's own tables first:
    # account_id in (SELECT account_id FROM positions) is positions',
    # not ambiguous against an outer accounts join.
    depths = []
    depth = 0
    for token in tokens:
        if token == ")":
            depth = max(0, depth - 1)
        depths.append(depth)
        if token == "(":
            depth += 1

    referenced = set()
    referenced_by_depth = {}
    aliases = {}
    unresolved = []

    def note_unresolved(name):
        if name not in unresolved:
            unresolved.append(name)

    def parse_table_factor(i, depth):
        """Parse the table factor starting at tokens[i]; return the
        index just past it (past any alias)."""
        if i >= len(tokens) or tokens[i] == "(":
            return i
        name = tokens[i]
        if name in _SQL_KEYWORDS or name in ".*(),":
            return i
        table = tables_by_lower.get(name)
        if table is None:
            note_unresolved(name)
        else:
            referenced.add(table)
            referenced_by_depth.setdefault(depth, set()).add(table)
        i += 1
        alias = None
        if i + 1 < len(tokens) and tokens[i] == "as":
            alias = tokens[i + 1]
            i += 2
        elif (i < len(tokens) and tokens[i] not in _SQL_KEYWORDS
              and tokens[i] not in ".*(),"):
            alias = tokens[i]
            i += 1
        if alias and table is not None:
            aliases[alias] = table
        return i

    i = 0
    while i < len(tokens):
        if tokens[i] in ("from", "join"):
            comma_list = tokens[i] == "from"
            i = parse_table_factor(i + 1, depths[i])
            while comma_list and i < len(tokens) and tokens[i] == ",":
                i = parse_table_factor(i + 1, depths[i])
        else:
            i += 1

    columns = set()
    consumed = set()
    for i, token in enumerate(tokens):
        if i in consumed:
            continue
        prev = tokens[i - 1] if i else None
        nxt = tokens[i + 1] if i + 1 < len(tokens) else None
        if token == "*":
            # A wildcard star follows SELECT / DISTINCT / a comma;
            # any other star is COUNT(*), alias.* (handled at the
            # qualifier) or multiplication.
            if prev not in ("select", "distinct", ","):
                continue
            scoped = referenced_by_depth.get(depths[i]) or referenced
            for table in scoped:
                columns.update(f"{table}.{c}" for c in schema[table])
            continue
        if token in ".*(),":
            continue
        if nxt == ".":
            # Qualified reference: alias.column, table.column, alias.*
            member = tokens[i + 2] if i + 2 < len(tokens) else None
            consumed.update((i + 1, i + 2))
            table = aliases.get(token) or tables_by_lower.get(token)
            if table is None:
                note_unresolved(f"{token}.{member}")
            elif member == "*":
                referenced.add(table)
                columns.update(f"{table}.{c}" for c in schema[table])
            elif member in columns_by_lower[table]:
                referenced.add(table)
                columns.add(f"{table}.{columns_by_lower[table][member]}")
            else:
                note_unresolved(f"{token}.{member}")
            continue
        if token == "as":
            consumed.add(i + 1)  # the alias being defined
            continue
        if nxt == "(":
            continue  # function name
        if token in _SQL_KEYWORDS or token in aliases:
            continue
        if token in tables_by_lower:
            continue  # the table name itself, already counted
        if prev == ")" or (
                prev is not None and prev not in _SQL_KEYWORDS
                and prev not in ".*(),"):
            # Bare alias definition: SELECT symbol sym. A preceding
            # "*" is multiplication (quantity * price), not an alias
            # position, so it is deliberately not in this list.
            continue
        scoped = referenced_by_depth.get(depths[i], set())
        owners = [t for t in scoped
                  if token in columns_by_lower[t]]
        if not owners:
            # No owner at this depth: a correlated reference to an
            # outer query's table, or a column of a table the
            # statement never references (unresolved below).
            owners = [t for t in referenced
                      if token in columns_by_lower[t]]
        if len(owners) == 1:
            table = owners[0]
            columns.add(f"{table}.{columns_by_lower[table][token]}")
        elif len(owners) > 1:
            note_unresolved(token)  # ambiguous across joined tables
        elif any(token in cols for cols in columns_by_lower.values()):
            note_unresolved(token)  # a schema column, but not here
        # Anything else is an output alias or unknown name: not a
        # schema reference either way.
    return {
        "tables": [t for t in schema if t in referenced],
        "columns": [f"{t}.{c}" for t in schema for c in schema[t]
                    if f"{t}.{c}" in columns],
        "unresolved": unresolved,
    }


def _coverage_status(count, thin_threshold):
    if count == 0:
        return "absent"
    if count < thin_threshold:
        return "thin"
    return "covered"


def build_gold_schema_coverage(conn, gold, thin_threshold=3):
    """Which tables and columns the gold SQL references, and which
    schema elements it never touches.

    Construct coverage says what SQL a system must write; it does
    not say what part of the schema the questions are about. A gold
    set that only ever reads one table measures nothing about the
    rest of the schema — a system can score perfectly here and
    still be unable to answer a question over the untouched table
    or column. The schema is introspected from the live database
    (`_schema_from_conn`) and each gold statement's references are
    resolved against it (`detect_schema_references`): absent (no
    question references it — unmeasured), thin (fewer than
    `thin_threshold` questions), or covered, with the same status
    vocabulary as construct coverage. Tables and columns keep
    schema order so the report reads like the schema; the
    per-question reference list is kept so any count can be audited
    back to the questions behind it, unresolved references included.
    Under `--category` the profile describes the filtered subset
    actually run.
    """
    schema = _schema_from_conn(conn)
    table_counts = Counter()
    column_counts = Counter()
    table_categories = {t: set() for t in schema}
    column_categories = {f"{t}.{c}": set()
                         for t in schema for c in schema[t]}
    questions = []
    for item in gold:
        refs = detect_schema_references(item.get("gold_sql", ""), schema)
        questions.append({
            "id": item["id"],
            "category": item["category"],
            "difficulty": item.get("difficulty"),
            "tables": refs["tables"],
            "columns": refs["columns"],
            "unresolved_references": refs["unresolved"],
        })
        for table in refs["tables"]:
            table_counts[table] += 1
            table_categories[table].add(item["category"])
        for column in refs["columns"]:
            column_counts[column] += 1
            column_categories[column].add(item["category"])
    total = len(gold)
    tables = {}
    for table, cols in schema.items():
        count = table_counts[table]
        columns = {}
        for col in cols:
            key = f"{table}.{col}"
            col_count = column_counts[key]
            columns[col] = {
                "count": col_count,
                "share": col_count / total if total else 0.0,
                "categories": sorted(column_categories[key]),
                "status": _coverage_status(col_count, thin_threshold),
            }
        tables[table] = {
            "count": count,
            "share": count / total if total else 0.0,
            "categories": sorted(table_categories[table]),
            "status": _coverage_status(count, thin_threshold),
            "column_count": len(cols),
            "covered_column_count": sum(
                1 for v in columns.values() if v["status"] == "covered"),
            "absent_columns": [c for c, v in columns.items()
                               if v["status"] == "absent"],
            "thin_columns": [{"column": c, "count": v["count"]}
                             for c, v in columns.items()
                             if v["status"] == "thin"],
            "columns": columns,
        }
    all_columns = [(f"{t}.{c}", tables[t]["columns"][c])
                   for t in schema for c in schema[t]]
    return {
        "thin_threshold": thin_threshold,
        "total_questions": total,
        "table_count": len(schema),
        "column_count": len(all_columns),
        "covered_table_count": sum(
            1 for v in tables.values() if v["status"] == "covered"),
        "covered_column_count": sum(
            1 for _key, v in all_columns if v["status"] == "covered"),
        "absent_tables": [t for t, v in tables.items()
                          if v["status"] == "absent"],
        "thin_tables": [{"table": t, "count": v["count"]}
                        for t, v in tables.items()
                        if v["status"] == "thin"],
        "absent_columns": [key for key, v in all_columns
                           if v["status"] == "absent"],
        "thin_columns": [{"column": key, "count": v["count"]}
                         for key, v in all_columns
                         if v["status"] == "thin"],
        "tables": tables,
        "questions": questions,
    }


# Gold answer shapes, in report order. The shapes are mutually
# exclusive: a scalar is not also counted as single-row, so the four
# counts always sum to the gold-set size.
GOLD_ANSWER_SHAPES = ("empty", "scalar", "single_row", "multi_row")


def classify_gold_answer_shape(row_count, column_count):
    """Shape of one gold result from its dimensions.

    - "empty": no rows. The column count is still recorded separately
      (from the cursor description), so an empty two-column result is
      not confused with a zero-column one.
    - "scalar": exactly one row and one column — a single number or
      label.
    - "single_row": exactly one row with any other column count.
    - "multi_row": more than one row, whatever the column count.
    """
    if row_count == 0:
        return "empty"
    if row_count == 1 and column_count == 1:
        return "scalar"
    if row_count == 1:
        return "single_row"
    return "multi_row"


def _answer_shape_summary(questions):
    """Shape counts/shares and row/column stats for a question subset."""
    total = len(questions)
    shape_counts = {shape: 0 for shape in GOLD_ANSWER_SHAPES}
    column_counts = Counter()
    for q in questions:
        shape_counts[q["shape"]] += 1
        column_counts[q["column_count"]] += 1
    rows = [q["row_count"] for q in questions]
    cols = [q["column_count"] for q in questions]
    return {
        "n": total,
        "shape_counts": shape_counts,
        "shape_shares": {
            shape: shape_counts[shape] / total if total else 0.0
            for shape in GOLD_ANSWER_SHAPES},
        "scalar_share": shape_counts["scalar"] / total if total else 0.0,
        "column_counts": {str(c): column_counts[c]
                          for c in sorted(column_counts)},
        "mean_rows": statistics.fmean(rows) if rows else 0.0,
        "median_rows": statistics.median(rows) if rows else 0.0,
        "max_rows": max(rows) if rows else 0,
        "mean_columns": statistics.fmean(cols) if cols else 0.0,
        "median_columns": statistics.median(cols) if cols else 0.0,
        "max_columns": max(cols) if cols else 0,
    }


def build_gold_answer_shape(conn, gold, seed=None,
                            scalar_dominance_threshold=0.8):
    """What shape the gold answers take on this database draw.

    Construct coverage says what SQL a system must write; this says
    what result it must return. A gold set whose answers are almost
    all scalars measures single-number aggregation well and says
    little about returning a table — the right rows in the right
    columns, several of them — however balanced its categories look.
    Each gold SQL is executed on `conn` and classified by
    `classify_gold_answer_shape`; the column count comes from the
    cursor description, so empty results keep their true width.

    The set is flagged scalar-dominated when scalars make up at
    least `scalar_dominance_threshold` of all questions. Per-category
    summaries carry the same shape counts plus the column-count
    distribution, and `all_scalar_categories` names the categories
    with no non-scalar answer at all. Shapes are a property of the
    data draw (a GROUP BY result can gain or lose rows between
    seeds), so the seed is recorded and the profile describes the
    primary seed's answers; under `--category` it describes the
    filtered subset actually run. The per-question rows are kept so
    any count can be audited back to the questions behind it.
    """
    if not 0 < scalar_dominance_threshold <= 1:
        raise ValueError(
            "scalar_dominance_threshold must be in (0, 1], got "
            f"{scalar_dominance_threshold!r}")
    questions = []
    for item in gold:
        sql = item.get("gold_sql")
        if not sql:
            raise ValueError(f"gold SQL missing for {item['id']}")
        try:
            cursor = conn.execute(sql)
            rows = cursor.fetchall()
        except sqlite3.Error as e:
            raise ValueError(
                f"gold SQL failed for {item['id']}: {e}") from e
        column_count = len(cursor.description or ())
        questions.append({
            "id": item["id"],
            "category": item["category"],
            "difficulty": item.get("difficulty"),
            "shape": classify_gold_answer_shape(len(rows), column_count),
            "row_count": len(rows),
            "column_count": column_count,
        })
    overall = _answer_shape_summary(questions)
    by_category = defaultdict(list)
    for q in questions:
        by_category[q["category"]].append(q)
    categories = {}
    for cat in sorted(by_category):
        summary = _answer_shape_summary(by_category[cat])
        summary["all_scalar"] = (
            summary["shape_counts"]["scalar"] == summary["n"])
        categories[cat] = summary
    total = len(questions)
    scalar_count = overall["shape_counts"]["scalar"]
    return {
        "db_seed": seed,
        "scalar_dominance_threshold": scalar_dominance_threshold,
        "total_questions": total,
        "shapes": list(GOLD_ANSWER_SHAPES),
        "shape_counts": overall["shape_counts"],
        "shape_shares": overall["shape_shares"],
        "scalar_count": scalar_count,
        "scalar_share": overall["scalar_share"],
        "non_scalar_count": total - scalar_count,
        "scalar_dominated": (
            total > 0
            and overall["scalar_share"] >= scalar_dominance_threshold),
        "column_counts": overall["column_counts"],
        "mean_rows": overall["mean_rows"],
        "median_rows": overall["median_rows"],
        "max_rows": overall["max_rows"],
        "mean_columns": overall["mean_columns"],
        "median_columns": overall["median_columns"],
        "max_columns": overall["max_columns"],
        "categories": categories,
        "all_scalar_categories": [
            cat for cat, v in categories.items() if v["all_scalar"]],
        "categories_without_multi_row": [
            cat for cat, v in categories.items()
            if v["shape_counts"]["multi_row"] == 0],
        "questions": questions,
    }


GOLD_ANSWER_SHAPE_LABELS = {
    "empty": "Empty",
    "scalar": "Scalar",
    "single_row": "Single-row",
    "multi_row": "Multi-row",
}


def _shape_accuracy_row(label, n, correct_a, correct_b, total,
                        thin_threshold):
    """One accuracy row (a shape, or the non-scalar aggregate)."""
    if n == 0:
        status = "absent"
    elif n < thin_threshold:
        status = "thin"
    else:
        status = "covered"
    return {
        "label": label,
        "n": n,
        "share": n / total if total else 0.0,
        "status": status,
        "system_a_correct": correct_a,
        "system_b_correct": correct_b,
        "system_a_accuracy": correct_a / n if n else None,
        "system_b_accuracy": correct_b / n if n else None,
        "system_a_wilson_95ci": (wilson_interval(correct_a, n)
                                 if n else None),
        "system_b_wilson_95ci": (wilson_interval(correct_b, n)
                                 if n else None),
        "difference_b_minus_a": ((correct_b - correct_a) / n
                                 if n else None),
    }


def build_accuracy_by_gold_answer_shape(shape_profile, records_a,
                                        records_b, thin_threshold=3):
    """Execution accuracy split by the shape of the gold answer.

    The answer-shape profile counts how many gold answers are
    scalar, single-row, multi-row or empty; it does not say whether
    either system can actually return each shape. This is the
    accuracy version: each system's accuracy, with a Wilson 95%
    CI, on exactly the questions whose gold answer has that shape
    on the primary seed, plus the B − A difference per shape — a
    system that aggregates to one number reliably but cannot
    return a table shows up here where the headline averages the
    two together.

    Unlike per-construct accuracy the shapes partition the gold
    set (every question has exactly one shape), so the counts sum
    to the gold-set size and the headline is their weighted mean.
    A shape with no questions carries n = 0 and None accuracies:
    returning that shape is unmeasured, and None says that where
    0% would claim the systems fail at it. Thin shapes (fewer
    than `thin_threshold` questions) are flagged with the same
    status vocabulary as the other profiles. The non-scalar
    aggregate (single-row + multi-row + empty) is the direct
    contrast with the scalar row: when it is absent, the headline
    is purely a single-number accuracy. `shape_profile` is the
    dict from build_gold_answer_shape, so the shapes and the
    accuracies always describe the same seed and the same
    (possibly category-filtered) subset; records must align with
    its per-question rows by id.
    """
    questions = shape_profile["questions"]
    if len(records_a) != len(records_b) \
            or len(records_a) != len(questions):
        raise ValueError(
            "cannot build accuracy by gold answer shape: shape and "
            f"record counts differ ({len(questions)} shaped, "
            f"{len(records_a)} system_a, {len(records_b)} system_b)")
    tallies = {shape: {"n": 0, "a": 0, "b": 0}
               for shape in GOLD_ANSWER_SHAPES}
    for q, ra, rb in zip(questions, records_a, records_b):
        if ra["id"] != q["id"] or rb["id"] != q["id"]:
            raise ValueError(
                "cannot build accuracy by gold answer shape: record "
                f"ids misaligned with shaped questions ({q['id']} "
                f"vs {ra['id']} / {rb['id']})")
        if q["shape"] not in tallies:
            raise ValueError(
                "cannot build accuracy by gold answer shape: "
                f"unknown shape {q['shape']!r} for {q['id']}")
        t = tallies[q["shape"]]
        t["n"] += 1
        t["a"] += int(ra["execution_correct"])
        t["b"] += int(rb["execution_correct"])
    total = len(questions)
    shapes = {
        shape: _shape_accuracy_row(
            GOLD_ANSWER_SHAPE_LABELS[shape], tallies[shape]["n"],
            tallies[shape]["a"], tallies[shape]["b"], total,
            thin_threshold)
        for shape in GOLD_ANSWER_SHAPES
    }
    non_scalar = _shape_accuracy_row(
        "Non-scalar",
        sum(tallies[s]["n"] for s in GOLD_ANSWER_SHAPES
            if s != "scalar"),
        sum(tallies[s]["a"] for s in GOLD_ANSWER_SHAPES
            if s != "scalar"),
        sum(tallies[s]["b"] for s in GOLD_ANSWER_SHAPES
            if s != "scalar"),
        total, thin_threshold)
    return {
        "thin_threshold": thin_threshold,
        "db_seed": shape_profile.get("db_seed"),
        "total_questions": total,
        "shapes": shapes,
        "non_scalar": non_scalar,
        "absent_shapes": [shape for shape, v in shapes.items()
                          if v["status"] == "absent"],
        "thin_shapes": [{"shape": shape, "count": v["n"]}
                        for shape, v in shapes.items()
                        if v["status"] == "thin"],
        "only_scalar_measured": (
            total > 0 and non_scalar["n"] == 0),
    }


def question_word_count(question):
    """Words in one gold question.

    A word is a whitespace-separated token containing at least one
    alphanumeric character, so punctuation attached to a word does
    not split it ("orders?" is one word), a date or hyphenated term
    stays one token ("2025-05-01", "first-quarter"), and a
    standalone dash or other punctuation-only token is not a word.
    Empty or missing text counts as zero.
    """
    return sum(1 for token in (question or "").split()
               if any(ch.isalnum() for ch in token))


def _question_length_summary(questions):
    """Word-count distribution for a subset of gold questions."""
    counts = [q["word_count"] for q in questions]
    distribution = Counter(counts)
    q1 = percentile(counts, 25)
    q3 = percentile(counts, 75)
    return {
        "n": len(counts),
        "mean_words": statistics.fmean(counts) if counts else 0.0,
        "median_words": statistics.median(counts) if counts else 0.0,
        "min_words": min(counts) if counts else 0,
        "max_words": max(counts) if counts else 0,
        "q1_words": q1,
        "q3_words": q3,
        "iqr_words": q3 - q1,
        "stdev_words": statistics.pstdev(counts) if counts else 0.0,
        "word_count_counts": {str(c): distribution[c]
                              for c in sorted(distribution)},
    }


def build_question_length_profile(gold, outlier_iqr_factor=1.5,
                                  min_outlier_group_size=4,
                                  min_outlier_deviation_words=2):
    """How long the gold questions are, per difficulty and category.

    Difficulty is a label about the SQL a question needs, but the
    wording carries part of the load: a long, condition-stacked
    question labelled easy and a terse one labelled hard are both
    worth re-reading, because the label may describe the query the
    author had in mind rather than the question actually asked.
    Length alone proves nothing — a date range legitimately takes
    more words than a plain count — so this profile flags outliers
    for review, not relabelling.

    Outliers are Tukey fences within the question's own difficulty:
    below Q1 - `outlier_iqr_factor` * IQR (`short_for_difficulty`)
    or above Q3 + `outlier_iqr_factor` * IQR
    (`long_for_difficulty`), with quartiles by the same nearest-rank
    percentile the latency summary uses. Two guards keep the flag
    meaningful on a small, templated gold set: a difficulty with
    fewer than `min_outlier_group_size` questions has no reliable
    quartiles and flags nothing, and a question must also sit at
    least `min_outlier_deviation_words` from its difficulty median,
    so a zero IQR cannot flag a question for being one word longer
    than its identical neighbours.

    `mean_length_increases_with_difficulty` checks the easy →
    medium → hard ladder (None when fewer than two rungs are
    present): when mean length does not rise at every step, wording
    length is not tracking the declared difficulty, whatever the
    individual outliers say. Under `--category` the profile
    describes the filtered subset actually run. The per-question
    word counts are kept so any summary can be audited back to the
    questions behind it.
    """
    if outlier_iqr_factor <= 0:
        raise ValueError(
            "outlier_iqr_factor must be positive, got "
            f"{outlier_iqr_factor!r}")
    if min_outlier_group_size < 1:
        raise ValueError(
            "min_outlier_group_size must be at least 1, got "
            f"{min_outlier_group_size!r}")
    if min_outlier_deviation_words < 0:
        raise ValueError(
            "min_outlier_deviation_words must be non-negative, got "
            f"{min_outlier_deviation_words!r}")
    questions = [{
        "id": item["id"],
        "category": item["category"],
        "difficulty": item.get("difficulty"),
        "word_count": question_word_count(item.get("question", "")),
    } for item in gold]

    difficulty_order = {"easy": 0, "medium": 1, "hard": 2}
    by_difficulty_questions = defaultdict(list)
    by_category_questions = defaultdict(list)
    for q in questions:
        by_difficulty_questions[q["difficulty"]].append(q)
        by_category_questions[q["category"]].append(q)

    outliers = []
    by_difficulty = {}
    for diff in sorted(by_difficulty_questions,
                       key=lambda d: (difficulty_order.get(d, 99),
                                      str(d))):
        qs = by_difficulty_questions[diff]
        summary = _question_length_summary(qs)
        lower_fence = (summary["q1_words"]
                       - outlier_iqr_factor * summary["iqr_words"])
        upper_fence = (summary["q3_words"]
                       + outlier_iqr_factor * summary["iqr_words"])
        summary["lower_fence_words"] = lower_fence
        summary["upper_fence_words"] = upper_fence
        outlier_ids = []
        if len(qs) >= min_outlier_group_size:
            for q in qs:
                if abs(q["word_count"] - summary["median_words"]) \
                        < min_outlier_deviation_words:
                    continue
                if q["word_count"] > upper_fence:
                    kind = "long_for_difficulty"
                elif q["word_count"] < lower_fence:
                    kind = "short_for_difficulty"
                else:
                    continue
                outlier_ids.append(q["id"])
                outliers.append({
                    "id": q["id"],
                    "category": q["category"],
                    "difficulty": diff,
                    "word_count": q["word_count"],
                    "kind": kind,
                    "difficulty_median_words": summary["median_words"],
                    "lower_fence_words": lower_fence,
                    "upper_fence_words": upper_fence,
                })
        summary["outlier_ids"] = outlier_ids
        by_difficulty[diff] = summary

    ladder = [d for d in ("easy", "medium", "hard")
              if d in by_difficulty]
    if len(ladder) < 2:
        increases = None
    else:
        means = [by_difficulty[d]["mean_words"] for d in ladder]
        increases = all(later > earlier
                        for earlier, later in zip(means, means[1:]))

    return {
        "outlier_iqr_factor": outlier_iqr_factor,
        "min_outlier_group_size": min_outlier_group_size,
        "min_outlier_deviation_words": min_outlier_deviation_words,
        "total_questions": len(questions),
        "overall": _question_length_summary(questions),
        "by_difficulty": by_difficulty,
        "by_category": {
            cat: _question_length_summary(by_category_questions[cat])
            for cat in sorted(by_category_questions)},
        "mean_length_increases_with_difficulty": increases,
        "outliers": outliers,
        "outlier_count": len(outliers),
        "long_outlier_count": sum(
            1 for o in outliers if o["kind"] == "long_for_difficulty"),
        "short_outlier_count": sum(
            1 for o in outliers if o["kind"] == "short_for_difficulty"),
        "questions": questions,
    }


def build_gold_duplicates(gold):
    """Groups of gold questions that measure the same thing twice.

    Two items are near-duplicates when they share a normalised
    question (see `_normalise_question`), the same normalised gold
    SQL (see `metrics.normalise_sql`), or the same canonical gold SQL
    (see `metrics.canonicalise_sql` — aliases and quoting stripped).
    Exact duplicate question text is already a schema error in
    `validate_gold`; this catches the cases that slip past it — the
    same question retyped with different punctuation, two differently
    worded questions with identical gold SQL (a paraphrase, or an
    accidental repeat), and two gold statements that are the same
    query written with different table aliases or quoted identifiers.

    A gold-SQL group whose id set exactly matches a question group is
    dropped, and a canonical-form group whose id set exactly matches
    a question or gold-SQL group is dropped the same way: the same
    pair reported twice adds noise, not information. A group that
    extends an existing one (a third question sharing only the
    canonical form) is kept — it adds information.
    Returns {"groups": [...], "total_groups": n, "duplicate_ids": [...]}.
    """
    def groups_for(field, normalise, kind):
        seen = {}
        for item in gold:
            key = normalise(item.get(field, ""))
            if key:
                seen.setdefault(key, []).append(item["id"])
        return [{"kind": kind, "ids": ids, "shared": key}
                for key, ids in seen.items() if len(ids) > 1]

    q_groups = groups_for("question", _normalise_question, "question")
    sql_groups = groups_for("gold_sql", normalise_sql, "gold_sql")
    q_id_sets = {frozenset(g["ids"]) for g in q_groups}
    sql_groups = [g for g in sql_groups
                  if frozenset(g["ids"]) not in q_id_sets]
    canon_groups = groups_for("gold_sql", canonicalise_sql,
                              "gold_sql_canonical")
    known_id_sets = {frozenset(g["ids"])
                     for g in q_groups + sql_groups}
    canon_groups = [g for g in canon_groups
                    if frozenset(g["ids"]) not in known_id_sets]
    groups = sorted(q_groups + sql_groups + canon_groups,
                    key=lambda g: g["ids"])
    return {
        "groups": groups,
        "total_groups": len(groups),
        "duplicate_ids": sorted({i for g in groups for i in g["ids"]}),
    }


def build_difficulty_monotonicity(per_difficulty):
    """Check accuracy falls easy -> medium -> hard, per system.

    `per_difficulty` is the per-difficulty breakdown built in
    `_run_single_seed` (accuracy and n per difficulty per system).
    Only the known ladder easy / medium / hard is checked, in that
    order, and only the difficulties actually present: a missing
    difficulty is skipped, so a gold set with no medium questions
    compares easy against hard directly. Any other difficulty label
    has no place in the ladder and is ignored. Adjacent pairs are
    enough — any inversion in the ladder implies an adjacent one.

    A violation is a harder difficulty scored *above* an easier one.
    That is a warning, not a failure: it usually means the difficulty
    labels are wrong for those questions, or the system has a blind
    spot on the "easier" kind — often a small-n cell, which is why
    each violation carries both n's so the reader can judge whether
    the gap is a handful of questions or a real pattern.
    """
    ladder = ["easy", "medium", "hard"]
    present = [d for d in ladder if d in per_difficulty]
    systems = {}
    for name in ("system_a", "system_b"):
        violations = []
        for easier, harder in zip(present, present[1:]):
            acc_easier = per_difficulty[easier][f"{name}_accuracy"]
            acc_harder = per_difficulty[harder][f"{name}_accuracy"]
            if acc_harder > acc_easier:
                violations.append({
                    "easier": easier,
                    "harder": harder,
                    "easier_accuracy": acc_easier,
                    "harder_accuracy": acc_harder,
                    "easier_n": per_difficulty[easier]["n"],
                    "harder_n": per_difficulty[harder]["n"],
                    "gap": acc_harder - acc_easier,
                })
        systems[name] = {
            "monotonic": not violations,
            "violations": violations,
        }
    return {
        "difficulties": present,
        "systems": systems,
        "monotonic": all(s["monotonic"] for s in systems.values()),
    }


def build_per_category(gold, records_a, records_b):
    """Per-category accuracy with a Wilson 95% CI per system, plus a
    paired bootstrap 95% CI for the B − A accuracy difference, plus the
    exact-match gap per system.

    The CI is the point of this table: a category's headline
    percentage alone overstates how much is known when the category
    holds only a handful of questions — 100% on n=4 has a Wilson
    interval roughly [0.40, 1.00], which says almost nothing. The
    interval is computed from the same counts as the accuracy, so
    the two can never disagree. Categories sort alphabetically;
    records must align with gold by id, as in build_split_half.

    The per-category difference CI is the paired version of the
    headline difference CI in `comparison`: the two systems answer
    the same questions, so the paired interval on the per-question
    differences is narrower than the two Wilson intervals would
    suggest, and an interval that excludes 0 is evidence B really is
    better (or worse) than A *in that category*, not just overall.
    Each category's bootstrap uses a deterministic seed (123 plus
    its position in the sorted category order), so repeated runs
    reproduce the same interval.

    The exact-match gap is the count of questions a system got
    execution-correct but with SQL different from gold — the same
    answer reached by a different query. Execution accuracy says
    the answer is right; exact match says the SQL is the gold SQL;
    the gap is the distance between the two. A gap concentrated in
    one category means the gold SQL there is one of several
    equivalent forms (a month written as strftime instead of
    BETWEEN, say), so exact-match rate understates the system
    there; a zero gap means that when the system is right it
    writes exactly the gold query.
    """
    if len(records_a) != len(records_b) or len(records_a) != len(gold):
        raise ValueError(
            "cannot build per-category breakdown: gold and record "
            f"counts differ ({len(gold)} gold, {len(records_a)} system_a, "
            f"{len(records_b)} system_b)")
    for item, ra, rb in zip(gold, records_a, records_b):
        if ra["id"] != item["id"] or rb["id"] != item["id"]:
            raise ValueError(
                "cannot build per-category breakdown: record ids "
                f"misaligned with gold ({item['id']} vs {ra['id']} / "
                f"{rb['id']})")
    by_cat = defaultdict(lambda: {"n": 0, "a": 0, "b": 0, "a_flags": [],
                                  "b_flags": [], "a_em": 0, "b_em": 0,
                                  "a_gap": 0, "b_gap": 0})
    for item, ra, rb in zip(gold, records_a, records_b):
        c = by_cat[item["category"]]
        c["n"] += 1
        c["a"] += int(ra["execution_correct"])
        c["b"] += int(rb["execution_correct"])
        c["a_flags"].append(int(ra["execution_correct"]))
        c["b_flags"].append(int(rb["execution_correct"]))
        c["a_em"] += int(ra.get("exact_match", False))
        c["b_em"] += int(rb.get("exact_match", False))
        # Exact match implies execution-correct (identical SQL on the
        # same data returns identical rows), so the gap count is
        # exactly the correct-but-not-exact count — computed directly
        # from the flags rather than by subtraction, so a record that
        # somehow broke that implication would show up as a mismatch
        # instead of being silently absorbed. Records built before
        # the exact_match flag existed carry no key and count as not
        # exact, so the older per-category tests keep working.
        c["a_gap"] += int(ra["execution_correct"]
                          and not ra.get("exact_match", False))
        c["b_gap"] += int(rb["execution_correct"]
                          and not rb.get("exact_match", False))
    out = {}
    for i, (cat, v) in enumerate(sorted(by_cat.items())):
        diff_ci = bootstrap_diff_ci(v["a_flags"], v["b_flags"],
                                    seed=123 + i)
        out[cat] = {"n": v["n"],
                    "system_a_correct": v["a"],
                    "system_b_correct": v["b"],
                    "system_a_accuracy": v["a"] / v["n"],
                    "system_b_accuracy": v["b"] / v["n"],
                    "system_a_wilson_95ci": wilson_interval(v["a"], v["n"]),
                    "system_b_wilson_95ci": wilson_interval(v["b"], v["n"]),
                    "difference_b_minus_a": (v["b"] - v["a"]) / v["n"],
                    "difference_bootstrap_95ci": diff_ci,
                    "system_a_exact_match": v["a_em"],
                    "system_b_exact_match": v["b_em"],
                    "system_a_exact_match_rate": v["a_em"] / v["n"],
                    "system_b_exact_match_rate": v["b_em"] / v["n"],
                    "system_a_exact_match_gap": v["a_gap"],
                    "system_b_exact_match_gap": v["b_gap"],
                    "system_a_exact_match_gap_rate": v["a_gap"] / v["n"],
                    "system_b_exact_match_gap_rate": v["b_gap"] / v["n"]}
    return out


def build_per_category_mcnemar(gold, records_a, records_b, alpha=0.05):
    """Per-category McNemar tests with Holm–Bonferroni correction.

    The headline McNemar test says whether B beats A overall; it
    cannot say *where*. Running the same paired test inside each
    category locates the improvement — but testing many categories
    at once manufactures false positives: at alpha = 0.05 a family
    of twenty categories expects about one "significant" category
    by chance alone, even when the systems are identical. So the
    raw per-category p-values are Holm–Bonferroni adjusted across
    the whole family (every category in the gold set, including
    categories with no discordant questions whose p-value is 1 —
    they were still tested, so they still count toward the family
    size), and significance after correction is the adjusted
    p-value falling below alpha. Holm controls the family-wise
    error rate without assuming independence and is less
    conservative than plain Bonferroni, which matters here because
    most categories hold only a handful of questions and their raw
    p-values are already coarse.

    Each category carries n, McNemar's b (A wrong, B right) and c
    (A right, B wrong), the discordant count b + c the test
    actually runs on, the statistic, the raw and adjusted
    p-values, both significance flags, and which system the
    discordant questions favour. Categories sort alphabetically,
    as in build_per_category, whose flags these tests reuse — the
    per-category b/c counts sum to the headline McNemar b/c, so
    the breakdown and the headline can never disagree. The
    significant-category lists rank by p-value (adjusted for the
    corrected list), ties broken by name. Records must align with
    gold by id, as in build_per_category.
    """
    if not 0.0 < alpha < 1.0:
        raise ValueError(
            f"cannot run per-category McNemar tests: alpha must be "
            f"inside (0, 1), got {alpha!r}")
    if len(records_a) != len(records_b) or len(records_a) != len(gold):
        raise ValueError(
            "cannot build per-category McNemar tests: gold and record "
            f"counts differ ({len(gold)} gold, {len(records_a)} system_a, "
            f"{len(records_b)} system_b)")
    for item, ra, rb in zip(gold, records_a, records_b):
        if ra["id"] != item["id"] or rb["id"] != item["id"]:
            raise ValueError(
                "cannot build per-category McNemar tests: record ids "
                f"misaligned with gold ({item['id']} vs {ra['id']} / "
                f"{rb['id']})")
    by_cat = defaultdict(lambda: {"a_flags": [], "b_flags": []})
    for item, ra, rb in zip(gold, records_a, records_b):
        c = by_cat[item["category"]]
        c["a_flags"].append(int(ra["execution_correct"]))
        c["b_flags"].append(int(rb["execution_correct"]))
    names = sorted(by_cat)
    tests = {cat: mcnemar(by_cat[cat]["a_flags"], by_cat[cat]["b_flags"])
             for cat in names}
    adjusted = holm_bonferroni([tests[cat]["p_value"] for cat in names])
    categories = {}
    for cat, adj_p in zip(names, adjusted):
        mc = tests[cat]
        categories[cat] = {
            "n": len(by_cat[cat]["a_flags"]),
            "b": mc["b"],
            "c": mc["c"],
            "discordant": mc["b"] + mc["c"],
            "statistic": mc["statistic"],
            "p_value": mc["p_value"],
            "holm_adjusted_p_value": adj_p,
            "significant_raw": mc["p_value"] < alpha,
            "significant_holm": adj_p < alpha,
            "favours": ("system_b" if mc["b"] > mc["c"] else
                        "system_a" if mc["c"] > mc["b"] else "neither"),
        }
    significant_raw = sorted(
        (cat for cat in names if categories[cat]["significant_raw"]),
        key=lambda cat: (categories[cat]["p_value"], cat))
    significant_holm = sorted(
        (cat for cat in names if categories[cat]["significant_holm"]),
        key=lambda cat: (categories[cat]["holm_adjusted_p_value"], cat))
    return {
        "alpha": alpha,
        "correction": "holm-bonferroni",
        "category_count": len(names),
        "categories": categories,
        "significant_raw_categories": significant_raw,
        "significant_holm_categories": significant_holm,
        "raw_significant_count": len(significant_raw),
        "holm_significant_count": len(significant_holm),
    }


def build_per_difficulty(gold, records_a, records_b):
    """Per-difficulty accuracy with a Wilson 95% CI per system, plus a
    paired bootstrap 95% CI for the B − A accuracy difference.

    Same argument as the per-category table, which already carries
    CIs: a difficulty's headline percentage overstates how much is
    known when the difficulty holds only a handful of questions —
    100% on hard n=4 has a Wilson interval roughly [0.40, 1.00].
    Difficulties order easy -> medium -> hard; any unexpected value
    sorts after those, alphabetically, rather than crashing the
    report. Records must align with gold by id, as in
    build_per_category.

    The per-difficulty difference CI is the paired version of the
    headline difference CI in `comparison`: the two systems answer
    the same questions, so the paired interval on the per-question
    differences is narrower than the two Wilson intervals would
    suggest, and an interval that excludes 0 is evidence B really is
    better (or worse) than A *at that difficulty*, not just overall.
    Each difficulty's bootstrap uses a deterministic seed (123 plus
    its position in the difficulty order), so repeated runs
    reproduce the same interval.
    """
    if len(records_a) != len(records_b) or len(records_a) != len(gold):
        raise ValueError(
            "cannot build per-difficulty breakdown: gold and record "
            f"counts differ ({len(gold)} gold, {len(records_a)} system_a, "
            f"{len(records_b)} system_b)")
    for item, ra, rb in zip(gold, records_a, records_b):
        if ra["id"] != item["id"] or rb["id"] != item["id"]:
            raise ValueError(
                "cannot build per-difficulty breakdown: record ids "
                f"misaligned with gold ({item['id']} vs {ra['id']} / "
                f"{rb['id']})")
    difficulty_order = {"easy": 0, "medium": 1, "hard": 2}
    by_diff = defaultdict(lambda: {"n": 0, "a": 0, "b": 0, "a_flags": [],
                                   "b_flags": []})
    for item, ra, rb in zip(gold, records_a, records_b):
        d = by_diff[item["difficulty"]]
        d["n"] += 1
        d["a"] += int(ra["execution_correct"])
        d["b"] += int(rb["execution_correct"])
        d["a_flags"].append(int(ra["execution_correct"]))
        d["b_flags"].append(int(rb["execution_correct"]))
    out = {}
    ordered = sorted(by_diff.items(),
                     key=lambda kv: (difficulty_order.get(kv[0], 99), kv[0]))
    for i, (diff, v) in enumerate(ordered):
        diff_ci = bootstrap_diff_ci(v["a_flags"], v["b_flags"],
                                    seed=123 + i)
        out[diff] = {"n": v["n"],
                     "system_a_correct": v["a"],
                     "system_b_correct": v["b"],
                     "system_a_accuracy": v["a"] / v["n"],
                     "system_b_accuracy": v["b"] / v["n"],
                     "system_a_wilson_95ci": wilson_interval(v["a"], v["n"]),
                     "system_b_wilson_95ci": wilson_interval(v["b"], v["n"]),
                     "difference_b_minus_a": (v["b"] - v["a"]) / v["n"],
                     "difference_bootstrap_95ci": diff_ci}
    return out


def build_stratified_accuracy(per_difficulty):
    """Stratified headline accuracy: equal-weight mean of the
    per-difficulty accuracies, per system.

    The headline accuracy weights every question equally, so a gold
    set heavy in easy questions inflates it — easy questions carry
    the headline. The stratified accuracy weights every difficulty
    equally instead: it is the plain mean of the per-difficulty
    accuracies, so a difficulty's share of the headline is 1 / (number
    of difficulties), not its share of the questions. A system that is
    strong only on easy questions scores lower here than in the
    headline; a system equally strong everywhere scores the same.

    `per_difficulty` is the breakdown built by build_per_difficulty;
    every difficulty present is averaged, in the breakdown's order.
    Returns the difficulties averaged over, the stratified accuracy
    per system, and the stratified B − A difference. An empty
    breakdown stratifies to 0.0 for both systems.
    """
    difficulties = list(per_difficulty)

    def strat(name):
        if not difficulties:
            return 0.0
        return sum(per_difficulty[d][f"{name}_accuracy"]
                   for d in difficulties) / len(difficulties)

    a = strat("system_a")
    b = strat("system_b")
    return {
        "difficulties": difficulties,
        "system_a_stratified_accuracy": a,
        "system_b_stratified_accuracy": b,
        "stratified_difference_b_minus_a": b - a,
    }


def build_category_stratified_accuracy(gold, records_a, records_b):
    """Category-stratified headline accuracy: equal weight per category.

    The difficulty-stratified accuracy above stops a gold set heavy
    in easy questions from inflating the headline; this is the same
    guard on the other axis. Categories here run from one question
    to ten, so the question-weighted headline lets the largest
    category speak ten times as loudly as the smallest — a system
    strong only where the questions happen to be numerous looks
    better overall than it is across the kinds of question asked.
    The category-stratified accuracy is the plain mean of the
    per-category accuracies: every category carries weight
    1 / (number of categories), whatever its size.

    Each system carries its overall (question-weighted) accuracy,
    its category-stratified accuracy, and the inflation between
    them (overall − stratified: positive means the big categories
    flatter the system, negative means they drag it down). The
    stratified B − A difference carries a paired bootstrap CI that
    resamples within each category at fixed category sizes
    (stats.bootstrap_group_stratified_diff_ci), so the interval is
    for the equal-weight difference actually reported, not the
    pooled one. The smallest and largest categories are named with
    their headline weight (n / total) against the equal weight, so
    how far the headline weighting sits from equal is auditable.

    Equal weighting is not free: a one-question category counts as
    much as a ten-question one, so its 0% or 100% swings the
    stratified number on a single question — read it next to the
    per-category Wilson intervals, not instead of them. The count
    of categories whose per-question B − A difference is constant
    is carried too: when every category is constant (each system
    unanimously right or wrong inside it, as templated categories
    tend to be), within-category resampling cannot move the
    stratified difference at all and its bootstrap CI collapses to
    a point — a property of the gold set's unanimity, not proof
    the difference is known exactly. Records must align with gold
    by id, as in build_per_category. An empty gold set stratifies
    to 0.0 for both systems, with no smallest or largest category.
    """
    if len(records_a) != len(records_b) or len(records_a) != len(gold):
        raise ValueError(
            "cannot build category-stratified accuracy: gold and "
            f"record counts differ ({len(gold)} gold, "
            f"{len(records_a)} system_a, {len(records_b)} system_b)")
    for item, ra, rb in zip(gold, records_a, records_b):
        if ra["id"] != item["id"] or rb["id"] != item["id"]:
            raise ValueError(
                "cannot build category-stratified accuracy: record "
                f"ids misaligned with gold ({item['id']} vs "
                f"{ra['id']} / {rb['id']})")
    by_cat = defaultdict(lambda: {"a_flags": [], "b_flags": []})
    for item, ra, rb in zip(gold, records_a, records_b):
        c = by_cat[item["category"]]
        c["a_flags"].append(int(ra["execution_correct"]))
        c["b_flags"].append(int(rb["execution_correct"]))
    categories = sorted(by_cat)
    total = len(gold)

    def system_block(flag_key):
        correct = sum(sum(by_cat[cat][flag_key]) for cat in categories)
        overall = correct / total if total else 0.0
        stratified = (
            sum(sum(by_cat[cat][flag_key]) / len(by_cat[cat][flag_key])
                for cat in categories) / len(categories)
            if categories else 0.0)
        return {
            "overall_accuracy": overall,
            "category_stratified_accuracy": stratified,
            "inflation_overall_minus_stratified": overall - stratified,
        }

    def extreme(pick):
        if not categories:
            return None
        # Ties break alphabetically: categories is sorted and both
        # min and max keep the first extremum they see.
        cat = pick(categories, key=lambda c: len(by_cat[c]["a_flags"]))
        n = len(by_cat[cat]["a_flags"])
        return {
            "category": cat,
            "n": n,
            "headline_weight": n / total,
            "equal_weight": 1 / len(categories),
            "headline_to_equal_weight_ratio": (
                (n / total) / (1 / len(categories))),
        }

    a = system_block("a_flags")
    b = system_block("b_flags")
    return {
        "categories": categories,
        "category_count": len(categories),
        "total_questions": total,
        "system_a": a,
        "system_b": b,
        "overall_difference_b_minus_a": (
            b["overall_accuracy"] - a["overall_accuracy"]),
        "stratified_difference_b_minus_a": (
            b["category_stratified_accuracy"]
            - a["category_stratified_accuracy"]),
        "stratified_difference_bootstrap_95ci":
            bootstrap_group_stratified_diff_ci(
                [(by_cat[cat]["a_flags"], by_cat[cat]["b_flags"])
                 for cat in categories]),
        "categories_with_constant_difference": sum(
            1 for cat in categories
            if len({b - a for a, b in zip(by_cat[cat]["a_flags"],
                                          by_cat[cat]["b_flags"])}) == 1),
        "smallest_category": extreme(min),
        "largest_category": extreme(max),
    }


def build_worst_group_accuracy(per_category, per_difficulty,
                               thin_threshold=3):
    """Worst-group accuracy: each system's lowest per-category and
    per-difficulty accuracy, next to its headline.

    The headline is an average, and an average can look healthy
    while one kind of question is completely broken — 90% overall
    with 0% on date ranges is a system that cannot do date ranges,
    not a system that is 90% done. The per-category and
    per-difficulty tables already contain that fact, but buried in
    twenty rows; this pulls the minimum of each table up next to
    the headline, with the gap between the two, so the weakest
    group is read at the same time as the average it drags on.

    `per_category` and `per_difficulty` are the breakdowns built by
    build_per_category and build_per_difficulty. The headline is
    recomputed from the category counts (correct over n), so it can
    never disagree with the tables it summarises; the difficulty
    breakdown must cover the same questions, and a mismatch raises
    rather than silently summarising two different gold sets.

    Ties at the minimum are common — several categories at 0%, or
    every category at 100% for a perfect system — so the worst
    group is the tied group with the largest n (the minimum backed
    by the most evidence: 0/10 says more than 0/1), breaking any
    remaining tie by breakdown order, and every tied group is
    listed so "the worst category" is never mistaken for the only
    broken one. Each worst group carries its Wilson interval from
    the breakdown and a thin flag when n is below `thin_threshold`,
    because a minimum over many small groups is partly a
    small-sample artefact and the reader should see that. The
    single worst group across both kinds follows the same rule,
    preferring the category on an exact tie. An empty breakdown
    has no headline and no worst group: None, never a fake 0%.
    """
    def totals(breakdown, name):
        return (sum(v["n"] for v in breakdown.values()),
                sum(v[f"{name}_correct"] for v in breakdown.values()))

    for name in ("system_a", "system_b"):
        if totals(per_category, name) != totals(per_difficulty, name):
            raise ValueError(
                "cannot build worst-group accuracy: per-category and "
                f"per-difficulty breakdowns disagree for {name} "
                f"({totals(per_category, name)} vs "
                f"{totals(per_difficulty, name)})")

    def worst(breakdown, name, headline):
        if not breakdown:
            return None
        lowest = min(v[f"{name}_accuracy"] for v in breakdown.values())
        tied = [group for group, v in breakdown.items()
                if v[f"{name}_accuracy"] == lowest]
        # Largest n first; breakdown order breaks any remaining tie.
        group = max(tied, key=lambda g: breakdown[g]["n"])
        v = breakdown[group]
        return {
            "group": group,
            "n": v["n"],
            "correct": v[f"{name}_correct"],
            "accuracy": v[f"{name}_accuracy"],
            "wilson_95ci": list(v[f"{name}_wilson_95ci"]),
            "gap_below_headline": headline - v[f"{name}_accuracy"],
            "thin": v["n"] < thin_threshold,
            "tied_groups": tied,
            "tie_count": len(tied),
        }

    systems = {}
    for name in ("system_a", "system_b"):
        n, correct = totals(per_category, name)
        headline = correct / n if n else None
        worst_category = worst(per_category, name, headline)
        worst_difficulty = worst(per_difficulty, name, headline)
        candidates = [dict(w, kind=kind) for kind, w in
                      (("category", worst_category),
                       ("difficulty", worst_difficulty)) if w]
        # Lowest accuracy, then largest n; category wins an exact
        # tie because it is considered first and min is stable.
        worst_group = (min(candidates,
                           key=lambda w: (w["accuracy"], -w["n"]))
                       if candidates else None)
        systems[name] = {
            "headline_n": n,
            "headline_correct": correct,
            "headline_accuracy": headline,
            "worst_category": worst_category,
            "worst_difficulty": worst_difficulty,
            "worst_group": worst_group,
        }
    return {
        "thin_threshold": thin_threshold,
        "category_count": len(per_category),
        "difficulty_count": len(per_difficulty),
        "systems": systems,
    }


def _leave_one_out_series(values, ids):
    """Sensitivity of a per-question mean to dropping one question.

    `values` is one number per question (0/1 correct flags for a
    system, or the per-question B − A difference in {-1, 0, 1});
    `ids` are the question ids in the same order. Returns the overall
    mean, the largest absolute move when any single question is
    dropped, the sorted ids attaining that move, and the mean without
    the first of them. The mean-without depends only on the dropped
    question's value, so every tied question shares it unless two
    different values happen to move the mean by exactly the same
    amount — the first id is then the representative, and the tie
    count says how many questions share the maximum.

    With fewer than 2 questions there is nothing to leave out, so the
    influence is 0.0 and the mean-without is None.
    """
    n = len(values)
    if n < 2:
        return {
            "n": n,
            "overall": sum(values) / n if n else 0.0,
            "max_influence": 0.0,
            "most_influential_ids": [],
            "value_without": None,
        }
    total = sum(values)
    overall = total / n
    scored = []
    for value, qid in zip(values, ids):
        without = (total - value) / (n - 1)
        scored.append((abs(overall - without), qid, without))
    max_influence = max(s[0] for s in scored)
    tied = sorted(qid for inf, qid, _ in scored if inf == max_influence)
    without = next(w for _, qid, w in scored if qid == tied[0])
    return {
        "n": n,
        "overall": overall,
        "max_influence": max_influence,
        "most_influential_ids": tied,
        "value_without": without,
    }


def build_leave_one_out(records_a, records_b):
    """Leave-one-out sensitivity of the headline numbers.

    Each question is dropped in turn and the headline numbers
    recomputed: each system's accuracy and the B − A difference.
    The largest move is the headline's sensitivity to a single
    question — with n questions one question can move an accuracy by
    at most 1/n, so a headline that moves much more than that on one
    question is a headline carried by that question, and the most
    influential question is the gold row to re-check first. Records
    must align with each other by id, as in build_split_half.
    """
    if len(records_a) != len(records_b):
        raise ValueError(
            "cannot build leave-one-out sensitivity: record counts "
            f"differ ({len(records_a)} vs {len(records_b)})")
    for ra, rb in zip(records_a, records_b):
        if ra["id"] != rb["id"]:
            raise ValueError(
                "cannot build leave-one-out sensitivity: record ids "
                f"misaligned ({ra['id']} vs {rb['id']})")
    ids = [r["id"] for r in records_a]
    a_flags = [int(r["execution_correct"]) for r in records_a]
    b_flags = [int(r["execution_correct"]) for r in records_b]
    diffs = [b - a for a, b in zip(a_flags, b_flags)]
    return {
        "n": len(records_a),
        "system_a": _leave_one_out_series(a_flags, ids),
        "system_b": _leave_one_out_series(b_flags, ids),
        "difference_b_minus_a": _leave_one_out_series(diffs, ids),
    }


def _git_output(args, cwd):
    """Stdout of a read-only git command, or None when git fails.

    Git is missing, `cwd` is not a checkout, or the command errors —
    provenance degrades to "unknown" instead of crashing the eval.
    A missing git binary and a timeout are the same kind of failure
    here, so both return None.
    """
    try:
        proc = subprocess.run(["git", "-C", cwd] + args,
                              capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout.strip()


def build_provenance(gold_path, repo_root=ROOT):
    """Provenance for one eval run: what gold set and what code.

    `gold_sha256` is the SHA-256 of the raw bytes of the gold file, so
    any edit to a question, an answer, or even a trailing newline
    changes it — a results file can be matched to the exact gold set
    that produced it. `harness_commit` is the git HEAD the harness
    ran from; `harness_dirty` says whether the working tree had
    uncommitted changes at that moment, because a commit hash alone
    does not identify code that was edited after the commit. Both
    git fields are None when the repo is not a git checkout (or git
    is unavailable), so provenance degrades instead of failing.
    """
    with open(gold_path, "rb") as f:
        gold_sha256 = hashlib.sha256(f.read()).hexdigest()
    commit = _git_output(["rev-parse", "HEAD"], repo_root)
    status = _git_output(["status", "--porcelain"], repo_root)
    return {
        "gold_path": os.path.relpath(gold_path, repo_root),
        "gold_sha256": gold_sha256,
        "harness_commit": commit,
        "harness_dirty": bool(status) if status is not None else None,
    }


def results_staleness_warning(res, repo_root=ROOT):
    """Warning when `res` was produced by a different harness commit.

    Provenance records the commit that produced a results file, but
    nothing stops that file being re-rendered (or quoted) after the
    harness has moved on — the numbers then describe code that is no
    longer checked out. Compare the recorded commit with the current
    HEAD and warn when they differ. When the recorded commit is an
    ancestor of HEAD the numbers plainly predate the current harness;
    a recorded commit that is not an ancestor (a newer or divergent
    checkout, or a commit this repo does not know) only supports the
    weaker claim that the current harness did not produce them, so
    the wording says that instead. No warning when either side is
    unknown — old results without provenance, or rendering outside a
    git checkout — because staleness cannot be established then, and
    the provenance line already says the commit is unknown.
    """
    prov = res.get("provenance")
    if not isinstance(prov, dict):
        return None
    recorded = prov.get("harness_commit")
    if not isinstance(recorded, str):
        return None
    recorded = recorded.strip()
    if not recorded:
        return None
    current = _git_output(["rev-parse", "HEAD"], repo_root)
    if not current:
        return None
    # Resolve an abbreviated recorded hash so the same commit written
    # short does not warn. A hash this repo cannot resolve stays as
    # recorded: it still differs from HEAD.
    resolved = None
    if re.fullmatch(r"[0-9a-fA-F]{7,40}", recorded):
        resolved = _git_output(
            ["rev-parse", "--verify", f"{recorded}^{{commit}}"], repo_root)
    if (resolved or recorded) == current:
        return None
    # `merge-base --is-ancestor` exits 0 with empty stdout exactly
    # when the recorded commit is an ancestor of HEAD.
    is_ancestor = resolved is not None and _git_output(
        ["merge-base", "--is-ancestor", resolved, current],
        repo_root) is not None
    relation = ("these numbers predate the current harness"
                if is_ancestor else
                "these numbers were not produced by the current harness")
    return (f"⚠ Stale results: recorded harness commit `{recorded}` "
            f"differs from the current checkout `{current}` — "
            f"{relation}; re-run the eval before quoting them.")


def _run_single_seed(runs, seed, gold, calibrate_judge=True):
    """Full evaluation under one DB seed. Judge calibration is
    seed-independent (it grades human labels, not DB rows), so only the
    primary seed computes it; extra seeds get judge_calibration=None."""
    conn = build_db(seed=seed)

    per_system = {}
    correctness = {}
    per_question_correct = {}
    for name, fn in SYSTEMS.items():
        result = evaluate_system(conn, fn, gold)
        correct_flags = [r["execution_correct"] for r in result["records"]]
        correctness[name] = correct_flags

        # Repeated-run stability: each question attempted `runs` times.
        per_question_correct[name] = [0] * len(gold)
        for _ in range(runs):
            again = evaluate_system(conn, fn, gold)
            for i, r in enumerate(again["records"]):
                per_question_correct[name][i] += int(r["execution_correct"])
        frac = [c / runs for c in per_question_correct[name]]

        n, k = result["n"], sum(correct_flags)
        per_system[name] = {
            "n": n,
            "correct": k,
            "execution_accuracy": result["execution_accuracy"],
            "wilson_95ci": wilson_interval(k, n),
            "bootstrap_95ci": bootstrap_ci([int(x) for x in correct_flags]),
            "exact_match_rate": result["exact_match_rate"],
            # Latencies are from the first (recorded) pass only; the
            # repeated runs measure pass-consistency, not timing.
            "latency": result["latency"],
            "pass_consistency_mean": sum(frac) / len(frac) if frac else 0.0,
            "questions_correct_on_every_run": (
                sum(1 for c in per_question_correct[name] if c == runs) / len(gold)),
            "flaky_questions": build_flaky_questions(
                gold, per_question_correct[name], runs),
            "error_counts": dict(Counter(
                r["error"] for r in result["records"] if r["error"])),
            "records": result["records"],
        }

    a_flags, b_flags = correctness["system_a"], correctness["system_b"]
    mc = mcnemar(a_flags, b_flags)
    diff_ci = bootstrap_diff_ci(a_flags, b_flags)
    # Effect size with its own paired bootstrap interval: the
    # difference CI above gives the precision of the
    # percentage-point gap, this gives the precision of h itself,
    # so the magnitude label is not read as more settled than the
    # gold set supports.
    effect_size = paired_effect_size(a_flags, b_flags)
    effect_size["cohens_h_bootstrap_95ci"] = bootstrap_cohens_h_ci(
        a_flags, b_flags)

    # Per-category breakdown, with a Wilson 95% CI per system: a
    # category's headline percentage alone overstates how much is
    # known when the category holds only a handful of questions.
    categories = build_per_category(
        gold, per_system["system_a"]["records"],
        per_system["system_b"]["records"])

    # Per-category McNemar tests, Holm–Bonferroni corrected across
    # the category family: where the headline improvement lives,
    # without the false positives that testing many categories at
    # 5% apiece would manufacture.
    category_mcnemar = build_per_category_mcnemar(
        gold, per_system["system_a"]["records"],
        per_system["system_b"]["records"])

    # Per-difficulty breakdown (easy / medium / hard), with a Wilson
    # 95% CI per system: the same reason as the per-category table —
    # a difficulty's headline percentage alone overstates how much is
    # known when the difficulty holds only a handful of questions.
    difficulties = build_per_difficulty(
        gold, per_system["system_a"]["records"],
        per_system["system_b"]["records"])

    # Stratified headline accuracy: the plain mean of the per-difficulty
    # accuracies, so a gold set heavy in easy questions cannot inflate
    # the headline by volume alone.
    stratified = build_stratified_accuracy(difficulties)

    # Category-stratified headline accuracy: the same guard on the
    # category axis — equal weight per category, so the largest
    # category cannot carry the headline by volume alone.
    category_stratified = build_category_stratified_accuracy(
        gold, per_system["system_a"]["records"],
        per_system["system_b"]["records"])

    # Leave-one-out sensitivity: how much the headline numbers move
    # when any single question is dropped — one bad gold row should
    # not carry the headline.
    leave_one_out = build_leave_one_out(
        per_system["system_a"]["records"],
        per_system["system_b"]["records"])

    # Gold answer shapes on this seed, and accuracy split by shape:
    # the profile counts the shapes, the split says whether either
    # system can return each one. Built once here so both describe
    # the same questions on the same seed.
    gold_answer_shape = build_gold_answer_shape(conn, gold, seed=seed)
    accuracy_by_shape = build_accuracy_by_gold_answer_shape(
        gold_answer_shape, per_system["system_a"]["records"],
        per_system["system_b"]["records"])

    errors_a = [r for r in per_system["system_a"]["records"] if r["error"]]

    judge_result = None
    label_coverage = None
    if calibrate_judge:
        labels_path = os.path.join(ROOT, "data", "human_labels.jsonl")
        if os.path.exists(labels_path):
            labels = load_jsonl(labels_path)
            label_errors = validate_labels(labels)
            if label_errors:
                raise ValueError("human_labels.jsonl failed schema validation:\n"
                                 + "\n".join(label_errors))
            judge_result = calibrate(labels)
            judge_result["disagreements"] = [
                {k: d[k] for k in ("id", "gold_answer", "candidate_answer",
                                   "human_label", "judge_label", "pattern")}
                for d in judge_result["disagreements"]]
            label_coverage = build_label_coverage(gold, labels)

    try:
        n_needed = sample_size_for_difference(
            per_system["system_a"]["execution_accuracy"], 0.05)
    except ValueError:
        n_needed = None

    return {
        "gold_size": len(gold),
        "runs_per_system": runs,
        "db_seed": seed,
        "systems": per_system,
        "comparison": {
            "accuracy_difference_b_minus_a": (
                per_system["system_b"]["execution_accuracy"]
                - per_system["system_a"]["execution_accuracy"]),
            "difference_bootstrap_95ci": diff_ci,
            "mcnemar": mc,
            # How big the difference is, next to whether it is real:
            # Cohen's h (with its paired bootstrap CI) and the
            # discordant-pair odds ratio.
            "effect_size": effect_size,
            # How much the systems overlap, next to how much they
            # differ: raw agreement and Cohen's kappa between their
            # correctness, with a constant marginal (a perfect or
            # always-wrong system) flagged — there kappa collapses
            # and the both-wrong count is the readable number.
            "system_agreement": system_agreement(a_flags, b_flags),
            "win_loss": build_win_loss(
                per_system["system_a"]["records"],
                per_system["system_b"]["records"]),
            "sample_size_to_detect_5pp_from_a": n_needed,
        },
        "per_category": categories,
        "per_category_mcnemar": category_mcnemar,
        "per_difficulty": difficulties,
        "stratified_accuracy": stratified,
        "category_stratified_accuracy": category_stratified,
        "worst_group_accuracy": build_worst_group_accuracy(
            categories, difficulties),
        "leave_one_out": leave_one_out,
        "difficulty_monotonicity": build_difficulty_monotonicity(difficulties),
        "observed_difficulty": build_observed_difficulty(
            gold, per_question_correct["system_a"],
            per_question_correct["system_b"], runs),
        "coverage_matrix": build_coverage_matrix(gold),
        "category_concentration": build_category_concentration(gold),
        "gold_duplicates": build_gold_duplicates(gold),
        "gold_complexity": build_gold_complexity(gold),
        "candidate_complexity_delta": build_candidate_complexity_delta(
            gold, per_system["system_a"]["records"],
            per_system["system_b"]["records"]),
        "gold_construct_coverage": build_gold_construct_coverage(gold),
        "per_construct_accuracy": build_per_construct_accuracy(
            gold, per_system["system_a"]["records"],
            per_system["system_b"]["records"]),
        "gold_schema_coverage": build_gold_schema_coverage(conn, gold),
        "gold_answer_shape": gold_answer_shape,
        "accuracy_by_gold_answer_shape": accuracy_by_shape,
        "question_length_profile": build_question_length_profile(gold),
        "gold_degeneracy": build_gold_degeneracy(conn, gold, seed=seed),
        "split_half": build_split_half(
            gold, per_system["system_a"]["records"],
            per_system["system_b"]["records"]),
        "error_cross_tab": build_error_cross_tab(
            per_system["system_a"]["records"],
            per_system["system_b"]["records"]),
        "error_cross_tab_by_difficulty": build_error_cross_tab_by_difficulty(
            per_system["system_a"]["records"],
            per_system["system_b"]["records"]),
        "numeric_near_misses": build_numeric_near_misses(
            conn, per_system["system_a"]["records"],
            per_system["system_b"]["records"]),
        "system_a_errors": errors_a,
        "judge_calibration": judge_result,
        "label_coverage": label_coverage,
    }


def filter_gold_by_category(gold, categories):
    """Restrict the gold set to the named categories.

    `categories` is a list of category names (an empty list or None
    means no filtering). A name that matches no gold question is an
    error, not an empty run: a typo in `--category` should fail loudly
    instead of producing a report over zero questions. Returns the
    filtered gold list, in the original order.
    """
    if not categories:
        return gold
    available = sorted({item["category"] for item in gold})
    unknown = sorted(set(categories) - set(available))
    if unknown:
        raise ValueError(
            "unknown categor" + ("y" if len(unknown) == 1 else "ies") + ": "
            + ", ".join(unknown) + ". Available categories: "
            + ", ".join(available))
    wanted = set(categories)
    return [item for item in gold if item["category"] in wanted]


def run(runs=3, seed=42, seeds=None, categories=None):
    """Evaluate under one or more DB seeds.

    `seeds` wins over `seed` when given; otherwise `seed` alone is used,
    so `run(runs=1)` keeps its old single-seed behaviour. The first seed
    is the primary one: its full results are the top-level `systems`
    block, so the regression gate and `--compare` keep working unchanged.
    With more than one seed the result also carries `db_seeds` and a
    `seed_sensitivity` summary of headline-metric stability.

    `categories` restricts the gold set to the named categories, for
    targeted iteration on one kind of question (e.g. date ranges).
    The result records the filter and the full gold-set size, so a
    filtered results.json is never mistaken for a full run — and the
    regression gate must only be run against unfiltered results,
    because a subset's accuracy is not comparable to the full-set
    baseline.
    """
    if seeds is None:
        seeds = (seed,)
    seeds = tuple(seeds)
    if not seeds:
        raise ValueError("at least one DB seed is required")
    gold_path = os.path.join(ROOT, "data", "gold.jsonl")
    gold = load_jsonl(gold_path)
    # Fail fast on a broken ground truth: a malformed gold row would
    # otherwise silently skew every metric the harness reports.
    gold_errors = validate_gold(gold)
    if gold_errors:
        raise ValueError("gold.jsonl failed schema validation:\n"
                         + "\n".join(gold_errors))
    gold_total = len(gold)
    gold = filter_gold_by_category(gold, categories)
    provenance = build_provenance(gold_path)

    per_seed = {}
    for i, s in enumerate(seeds):
        per_seed[s] = _run_single_seed(runs, s, gold, calibrate_judge=(i == 0))

    primary = per_seed[seeds[0]]
    # Provenance is seed-independent (same gold set, same code), so it
    # is recorded once, on the primary result.
    primary["provenance"] = provenance
    primary["db_seeds"] = list(seeds)
    primary["category_filter"] = sorted(categories) if categories else None
    primary["gold_total"] = gold_total
    primary["seed_sensitivity"] = (
        build_seed_sensitivity(per_seed) if len(seeds) > 1 else None)
    primary["seed_failure_stability"] = (
        build_seed_failure_stability(per_seed, gold)
        if len(seeds) > 1 else None)
    # Unlike the seed comparisons above, the degeneracy audit is
    # meaningful under a single seed too, so it is always recorded.
    primary["gold_degeneracy_audit"] = build_gold_degeneracy_audit(
        per_seed, gold)
    return primary


def _wilson_cell(ci):
    """Render a Wilson CI as [lo, hi]; "—" when a results file predates
    the per-category CIs, so old results still render."""
    if not ci:
        return "—"
    return f"[{ci[0]:.3f}, {ci[1]:.3f}]"


def _bootstrap_cell_ms(ci):
    """Render a bootstrap CI over milliseconds as [lo, hi] ms; "—" when a
    results file predates the latency CIs, so old results still render."""
    if not ci:
        return "—"
    return f"[{ci[0]:.2f}, {ci[1]:.2f}] ms"


def _ms_cell(value):
    """Render a latency in milliseconds; "—" when a results file predates
    the latency tail profile, so old results still render."""
    if value is None:
        return "—"
    return f"{value:.2f} ms"


def _signed_ms_cell(value):
    """Render a signed latency difference in milliseconds; "—" when
    there is no difference to show (one outcome never happened)."""
    if value is None:
        return "—"
    text = f"{value:+.2f}"
    # A tiny negative difference rounds to "-0.00", which reads as a
    # sign error; at the displayed precision it is zero.
    if text == "-0.00":
        text = "+0.00"
    return f"{text} ms"


def _delta_cell(value):
    """Render a signed complexity delta; "—" when there is no delta
    to show (no candidate SQL in that outcome)."""
    if value is None:
        return "—"
    text = f"{value:+.2f}"
    if text == "-0.00":
        text = "+0.00"
    return text


def render_report(res, failures_csv=None, repo_root=ROOT):
    a, b = res["systems"]["system_a"], res["systems"]["system_b"]
    cmp_ = res["comparison"]
    j = res["judge_calibration"]
    L = []
    L.append("# Evaluation Report — Brokerage Text-to-SQL Agent\n")
    prov = res.get("provenance")
    if prov:
        commit = prov.get("harness_commit")
        commit_text = (f"`{commit}`" if commit
                       else "unknown (not a git checkout)")
        dirty = prov.get("harness_dirty")
        tree = (" — ⚠ working tree had uncommitted changes" if dirty else
                " — clean working tree" if dirty is False else
                " — working-tree state unknown")
        L.append(f"Provenance: gold set `{prov.get('gold_path', 'data/gold.jsonl')}` "
                 f"SHA-256 `{prov['gold_sha256']}` · harness commit "
                 f"{commit_text}{tree}\n")
        warning = results_staleness_warning(res, repo_root=repo_root)
        if warning:
            L.append(warning + "\n")
    L.append(f"Gold set: **{res['gold_size']} questions** · DB seed: {res['db_seed']} · "
             f"Runs per system: {res['runs_per_system']}\n")
    category_filter = res.get("category_filter")
    if category_filter:
        total = res.get("gold_total", res["gold_size"])
        L.append(f"Filtered to {len(category_filter)} "
                 f"{'category' if len(category_filter) == 1 else 'categories'} "
                 f"({', '.join(category_filter)}): {res['gold_size']} of "
                 f"{total} gold questions. Headline numbers here are for "
                 f"that subset only — compare them against a run on the "
                 f"same subset, not against the full-set baseline.\n")
    L.append("## Headline results\n")
    L.append("| System | Execution accuracy | 95% Wilson CI | 95% bootstrap CI | Exact match | Pass-consistency |")
    L.append("|---|---|---|---|---|---|")
    for name, s in (("system_a (baseline)", a), ("system_b (improved)", b)):
        L.append(f"| {name} | {s['execution_accuracy']:.1%} ({s['correct']}/{s['n']}) "
                 f"| [{s['wilson_95ci'][0]:.3f}, {s['wilson_95ci'][1]:.3f}] "
                 f"| [{s['bootstrap_95ci'][0]:.3f}, {s['bootstrap_95ci'][1]:.3f}] "
                 f"| {s['exact_match_rate']:.1%} | {s['pass_consistency_mean']:.3f} |")
    L.append("")
    strat = res.get("stratified_accuracy")
    if strat:
        L.append("## Stratified headline accuracy\n")
        diffs = res.get("per_difficulty", {})
        counts = ", ".join(
            f"{d} n={diffs[d]['n']}" for d in strat["difficulties"]
            if d in diffs)
        L.append("The headline accuracy above weights every question "
                 "equally, so a gold set heavy in easy questions inflates "
                 f"it — this set has {counts}. The stratified accuracy "
                 "weights every difficulty equally instead: it is the "
                 "plain mean of the per-difficulty accuracies, so no "
                 "difficulty can dominate the headline by volume alone. "
                 "A system that is strong only where the questions are "
                 "most numerous scores lower here than in the headline; "
                 "a system equally strong everywhere scores the same.\n")
        L.append("| System | Overall accuracy | Stratified accuracy | Inflation (overall − stratified) |")
        L.append("|---|---|---|---|")
        for name, s in (("system_a", a), ("system_b", b)):
            sa = strat[f"{name}_stratified_accuracy"]
            infl = s["execution_accuracy"] - sa
            L.append(f"| {name} | {s['execution_accuracy']:.1%} "
                     f"({s['correct']}/{s['n']}) | {sa:.1%} | {infl:+.1%} |")
        L.append("")
        L.append(f"The stratified B − A difference is "
                 f"{strat['stratified_difference_b_minus_a']:+.1%}, against "
                 f"{cmp_['accuracy_difference_b_minus_a']:+.1%} overall. "
                 f"When the two disagree, the stratified number is the one "
                 f"that survives rebalancing the gold set.")
        L.append("")
    cat_strat = res.get("category_stratified_accuracy")
    if cat_strat and cat_strat["category_count"]:
        largest = cat_strat["largest_category"]
        smallest = cat_strat["smallest_category"]
        L.append("## Category-stratified headline accuracy\\n")
        L.append("The same guard on the category axis: the headline "
                 "weights every question equally, so a category's "
                 "voice is its share of the questions — here the "
                 f"largest category, {largest['category']} "
                 f"(n={largest['n']}), carries "
                 f"{largest['headline_weight']:.1%} of the headline "
                 f"against an equal weight of "
                 f"{largest['equal_weight']:.1%} "
                 f"({largest['headline_to_equal_weight_ratio']:.1f}×), "
                 f"while the smallest, {smallest['category']} "
                 f"(n={smallest['n']}), carries "
                 f"{smallest['headline_weight']:.1%}. The "
                 "category-stratified accuracy weights every one of "
                 f"the {cat_strat['category_count']} categories "
                 "equally instead — the plain mean of the "
                 "per-category accuracies — so no category can carry "
                 "the headline by volume alone. Equal weighting is "
                 "not free: a one-question category counts as much "
                 "as the largest, so read this next to the "
                 "per-category Wilson intervals below, not instead "
                 "of them.\\n")
        L.append("| System | Overall accuracy | Category-stratified "
                 "accuracy | Inflation (overall − stratified) |")
        L.append("|---|---|---|---|")
        for name, s in (("system_a", a), ("system_b", b)):
            block = cat_strat[name]
            L.append(f"| {name} | {block['overall_accuracy']:.1%} "
                     f"({s['correct']}/{s['n']}) | "
                     f"{block['category_stratified_accuracy']:.1%} | "
                     f"{block['inflation_overall_minus_stratified']:+.1%} |")
        L.append("")
        ci = cat_strat["stratified_difference_bootstrap_95ci"]
        L.append(f"The category-stratified B − A difference is "
                 f"{cat_strat['stratified_difference_b_minus_a']:+.1%} "
                 f"(paired bootstrap 95% CI [{ci[0]:+.3f}, "
                 f"{ci[1]:+.3f}], resampling within each category at "
                 f"fixed category sizes), against "
                 f"{cat_strat['overall_difference_b_minus_a']:+.1%} "
                 f"overall. When the two disagree, the stratified "
                 f"number is the one that survives rebalancing the "
                 f"categories; a positive inflation means the big "
                 f"categories flatter that system, a negative one "
                 f"means they drag it down.")
        if (cat_strat.get("categories_with_constant_difference")
                == cat_strat["category_count"]):
            L.append("The interval has zero width because every "
                     "category's per-question B − A difference is "
                     "constant — inside each category the systems "
                     "are unanimous — so resampling within "
                     "categories cannot move the stratified "
                     "difference. That is a property of this gold "
                     "set's unanimity, not proof the difference is "
                     "known exactly; the per-category Wilson "
                     "intervals still carry the small-n uncertainty.")
            L.append("")
        L.append("")
    worst = res.get("worst_group_accuracy")
    if worst:
        L.append("## Worst-group accuracy\n")
        L.append("The headline is an average, and an average can look "
                 "healthy while one kind of question is completely "
                 "broken. This is each system's lowest per-category and "
                 "per-difficulty accuracy next to that headline, with "
                 "the gap between them. Where several groups tie at "
                 "the minimum, the one shown is the largest — the "
                 "minimum backed by the most evidence — and every tied "
                 "group is named below the table. A worst group under "
                 f"{worst['thin_threshold']} questions is flagged thin: "
                 "a minimum over many small groups is partly a "
                 "small-sample artefact, which is also why each cell "
                 "carries its Wilson interval.\n")
        L.append("| System | Headline | Worst category | Worst difficulty |")
        L.append("|---|---|---|---|")

        def worst_cell(w):
            if w is None:
                return "—"
            # A zero gap would format as "-0.0%"; it is not below
            # the headline at all.
            vs_headline = (-w["gap_below_headline"]
                           if w["gap_below_headline"] else 0.0)
            cell = (f"{w['group']} — {w['accuracy']:.1%} "
                    f"({w['correct']}/{w['n']}), Wilson CI "
                    f"[{w['wilson_95ci'][0]:.3f}, {w['wilson_95ci'][1]:.3f}], "
                    f"{vs_headline:+.1%} vs headline")
            if w["thin"]:
                cell += " ⚠ thin"
            return cell

        for name in ("system_a", "system_b"):
            s = worst["systems"][name]
            headline = (f"{s['headline_accuracy']:.1%} "
                        f"({s['headline_correct']}/{s['headline_n']})"
                        if s["headline_accuracy"] is not None else "—")
            L.append(f"| {name} | {headline} | "
                     f"{worst_cell(s['worst_category'])} | "
                     f"{worst_cell(s['worst_difficulty'])} |")
        L.append("")
        for name in ("system_a", "system_b"):
            s = worst["systems"][name]
            for kind in ("category", "difficulty"):
                w = s[f"worst_{kind}"]
                if w and w["tie_count"] > 1:
                    L.append(f"- {name}'s worst {kind} accuracy "
                             f"({w['accuracy']:.1%}) is tied across "
                             f"{w['tie_count']} "
                             f"{'categories' if kind == 'category' else 'difficulties'}: "
                             f"{', '.join(w['tied_groups'])}.")
            group = s["worst_group"]
            if group:
                L.append(f"- {name}'s single worst group is the "
                         f"{group['kind']} {group['group']} at "
                         f"{group['accuracy']:.1%} "
                         f"({group['correct']}/{group['n']}), "
                         f"{group['gap_below_headline']:.1%} below its "
                         f"headline.")
        L.append("")
    L.append("## Is the improvement real? (paired comparison)\n")
    L.append(f"- Accuracy difference (B − A): **{cmp_['accuracy_difference_b_minus_a']:+.1%}**, "
             f"bootstrap 95% CI [{cmp_['difference_bootstrap_95ci'][0]:+.3f}, "
             f"{cmp_['difference_bootstrap_95ci'][1]:+.3f}]")
    mc = cmp_["mcnemar"]
    L.append(f"- McNemar's test (paired, same questions): b = {mc['b']} (A wrong, B right), "
             f"c = {mc['c']} (A right, B wrong), p = {mc['p_value']:.4g}")
    es = cmp_.get("effect_size")
    if es:
        # Results files written before the bootstrap CI existed
        # have no cohens_h_bootstrap_95ci: render h without it
        # rather than failing on an old file.
        h_ci = es.get("cohens_h_bootstrap_95ci")
        h_ci_text = ""
        if h_ci:
            position = ("the whole interval is above zero"
                        if h_ci[0] > 0 else
                        "the whole interval is below zero"
                        if h_ci[1] < 0 else
                        "the interval reaches across zero, so the "
                        "magnitude label above is not yet settled")
            h_ci_text = (f" Its paired bootstrap 95% CI is "
                         f"[{h_ci[0]:+.3f}, {h_ci[1]:+.3f}] "
                         f"(whole questions resampled, so both "
                         f"systems' outcomes on a question move "
                         f"together) — {position}.")
        L.append(f"- Effect size: Cohen's h = **{es['cohens_h']:+.3f}** "
                 f"({es['cohens_h_magnitude']} by Cohen's rough 0.2 / 0.5 / "
                 f"0.8 conventions).{h_ci_text} The p-value above says "
                 f"whether the difference is distinguishable from "
                 f"noise; h says how big it is, on an arcsine scale "
                 f"that stays comparable across baselines where a raw "
                 f"percentage-point gap does not.")
        odds = es["discordant_odds_ratio"]
        if odds is not None:
            L.append(f"- Discordant-pair odds ratio (b/c): **{odds:.2f}** — "
                     f"for every question only A gets right, B alone gets "
                     f"{odds:.2f} right.")
        elif es["b_only"]:
            L.append(f"- Discordant-pair odds ratio (b/c): **∞** "
                     f"(b = {es['b_only']}, c = 0 — B wins every discordant "
                     f"question, so the raw ratio divides by zero; the "
                     f"Haldane–Anscombe corrected estimate "
                     f"(b + 0.5)/(c + 0.5) is "
                     f"{es['discordant_odds_ratio_corrected']:.1f}).")
        else:
            L.append("- Discordant-pair odds ratio (b/c): undefined — "
                     "there are no discordant questions, so the systems "
                     "agree on every question and the ratio carries no "
                     "information.")
    sa = cmp_.get("system_agreement")
    if sa:
        # Overlap next to difference: raw agreement counts the
        # concordant questions, kappa corrects it for the agreement
        # the two accuracies alone predict. A constant marginal
        # (perfect or always-wrong system) collapses kappa to 0 —
        # or leaves it undefined when both are constant alike — so
        # that case is flagged and the both-wrong count, the shared
        # failure set, is foregrounded instead.
        kappa = sa["cohens_kappa"]
        kappa_text = (f"Cohen's kappa = **{kappa:.3f}**"
                      if kappa is not None else
                      "Cohen's kappa is **undefined** (expected "
                      "agreement is 100%, so kappa is 0/0)")
        L.append(f"- System-vs-system agreement: raw agreement "
                 f"**{sa['agreement']:.1%}** ({sa['both_correct'] + sa['both_wrong']}"
                 f"/{sa['n']}: {sa['both_correct']} both correct, "
                 f"{sa['both_wrong']} both wrong, {sa['b_only']} B only, "
                 f"{sa['a_only']} A only); {kappa_text}, against "
                 f"{sa['expected_agreement']:.1%} agreement expected "
                 f"from the two accuracies alone.")
        if sa["constant_marginal"]:
            constant = []
            for name in sa["constant_systems"]:
                hits = (sa["both_correct"] + sa["a_only"]
                        if name == "system_a"
                        else sa["both_correct"] + sa["b_only"])
                constant.append(
                    f"{name} is {'correct' if hits else 'wrong'} on "
                    f"every question")
            L.append(f"  - ⚠ Constant marginal: {'; '.join(constant)}, "
                     f"so kappa "
                     f"{'collapses to 0 whatever the other system does' if kappa is not None else 'has no variance to work with'} "
                     f"— do not read it as agreement no better than "
                     f"chance. The readable numbers here are the raw "
                     f"agreement and the both-wrong count "
                     f"({sa['both_wrong']}), the shared failures "
                     f"neither system solves.")
        elif sa["both_wrong"]:
            L.append(f"  - The {sa['both_wrong']} both-wrong questions "
                     f"are shared failures neither system solves — "
                     f"invisible to the difference statistics above, "
                     f"which only see the discordant questions.")
    verdict = ("statistically significant at the 5% level"
               if mc["p_value"] < 0.05 else "not significant at the 5% level")
    L.append(f"- Verdict: the difference is **{verdict}**.")
    if cmp_["sample_size_to_detect_5pp_from_a"]:
        L.append(f"- To detect a further 5pp improvement over system_a with 80% power "
                 f"would need ~{cmp_['sample_size_to_detect_5pp_from_a']} gold questions per system "
                 f"(normal approximation) — a concrete argument for growing the gold set.")
    L.append("")
    wl = cmp_.get("win_loss")
    if wl:
        outcome_label = {"b_only": "B wins", "a_only": "A wins",
                         "both_correct": "Both correct", "both_wrong": "Both wrong"}
        c = wl["counts"]
        L.append("## Per-question win/loss (paired comparison)\n")
        L.append(f"Every question, one row: {c['both_correct']} both correct, "
                 f"{c['both_wrong']} both wrong, {c['b_only']} B only "
                 f"(McNemar b), {c['a_only']} A only (McNemar c). "
                 f"Discordant questions come first — they are the whole "
                 f"paired difference; the rest is agreement.\n")
        L.append("| ID | Category | Difficulty | system_a | system_b | Outcome |")
        L.append("|---|---|---|---|---|---|")
        for r in wl["rows"]:
            L.append(f"| {r['id']} | {r['category']} | {r['difficulty']} | "
                     f"{'✓' if r['system_a_correct'] else '✗'} | "
                     f"{'✓' if r['system_b_correct'] else '✗'} | "
                     f"{outcome_label[r['outcome']]} |")
        L.append("")
    sens = res.get("seed_sensitivity")
    if sens:
        L.append("## Seed sensitivity\n")
        L.append(f"Same systems, same {res['gold_size']} questions, re-evaluated on "
                 f"{len(sens['seeds'])} database seeds "
                 f"({', '.join(str(s) for s in sens['seeds'])}). The gold SQL is "
                 f"re-executed on each seed's data, so the ground truth moves with "
                 f"the data — what varies is only the database contents, never the "
                 f"questions.\n")
        L.append("| DB seed | system_a | system_b | B − A | McNemar p |")
        L.append("|---|---|---|---|---|")
        for seed in sens["seeds"]:
            s = sens["per_seed"][str(seed)]
            L.append(f"| {seed} | {s['system_a_accuracy']:.1%} "
                     f"({s['system_a_correct']}/{s['n']}) | "
                     f"{s['system_b_accuracy']:.1%} ({s['system_b_correct']}/{s['n']}) | "
                     f"{s['accuracy_difference_b_minus_a']:+.1%} | "
                     f"{s['mcnemar_p_value']:.4g} |")
        sp = sens["spread"]
        L.append("")
        L.append(f"Largest swing across seeds: system_a {sp['system_a_accuracy']:.1%}, "
                 f"system_b {sp['system_b_accuracy']:.1%}, "
                 f"B − A difference {sp['accuracy_difference_b_minus_a']:.1%}.")
        verdict = ("stable — every headline metric moves at most "
                   f"{sens['stability_threshold']:.0%} across seeds, so the headline "
                   f"numbers are a property of the systems, not of one database draw"
                   if sens["stable"] else
                   "seed-sensitive — at least one headline metric moves more than "
                   f"{sens['stability_threshold']:.0%} across seeds, so a headline "
                   f"difference that small could be database luck, not a system "
                   f"improvement")
        L.append(f"Verdict: the headline metrics are **{verdict}**.")
        L.append("")
    stab = res.get("seed_failure_stability")
    if stab:
        L.append("## Stable vs seed-dependent failures\n")
        L.append(f"The seed-sensitivity table above says whether the "
                 f"headline numbers move across seeds; this table says "
                 f"which questions move. A question is a **stable "
                 f"failure** for a system when it fails under every seed "
                 f"({', '.join(str(s) for s in stab['seeds'])}): a real "
                 f"weakness, present whatever the data draw — fix these "
                 f"first. It is **seed-dependent** when it fails under "
                 f"some seeds only: the answer flips with the data, so "
                 f"the query is borderline on that draw (a tie broken "
                 f"differently, an empty result on one seed) and the fix "
                 f"is robustness, not a missing capability.\n")
        for name in ("system_a", "system_b"):
            s = stab["systems"][name]
            L.append(f"- {name}: **{s['stable_failure_count']} stable "
                     f"failure(s)**, **{s['seed_dependent_failure_count']} "
                     f"seed-dependent failure(s)**.")
        L.append("")
        if stab["questions"]:
            L.append("| ID | Category | Difficulty | system_a | system_b |")
            L.append("|---|---|---|---|---|")

            def _stab_cell(entry):
                if entry["status"] == "passing":
                    return "passing"
                if entry["status"] == "stable_failure":
                    return "stable failure (all seeds)"
                seeds_text = ", ".join(str(s)
                                       for s in entry["failing_seeds"])
                return (f"seed-dependent (fails under seed "
                        f"{seeds_text})")

            for q in stab["questions"]:
                L.append(f"| {q['id']} | {q['category']} | "
                         f"{q['difficulty']} | "
                         f"{_stab_cell(q['system_a'])} | "
                         f"{_stab_cell(q['system_b'])} |")
            L.append("")
            L.append("Reading: if a system shows only seed-dependent "
                     "failures, its headline accuracy is a property of "
                     "the data draw as much as of the system — more seeds "
                     "would move it. Stable failures are the ones a fix "
                     "can reliably remove, whatever the next database "
                     "draw looks like.")
        else:
            L.append("No question failed under any seed for either system.")
        L.append("")
    degeneracy = res.get("gold_degeneracy_audit")
    if degeneracy:
        L.append("## Gold-answer degeneracy audit\n")
        L.append("A gold result can itself be weakly discriminating: "
                 "**empty** (no rows), **all-null** (every cell NULL) "
                 "or **zero-only** (every cell a numeric zero). A "
                 "candidate returning the same trivial shape scores "
                 "correct without answering the question, so such a "
                 "question says little about either system on that "
                 "data draw. The definitions are strict — a result "
                 "mixing nulls, zeros and real values still "
                 "discriminates and is not flagged. Gold SQL is "
                 "re-executed under each DB seed "
                 f"({', '.join(str(s) for s in degeneracy['seeds'])}).\n")
        L.append("| DB seed | Gold questions | Degenerate | Empty | "
                 "All-null | Zero-only |")
        L.append("|---|---:|---:|---:|---:|---:|")
        for seed in degeneracy["seeds"]:
            audit = degeneracy["per_seed"][str(seed)]
            counts = audit["kind_counts"]
            L.append(f"| {seed} | {audit['gold_size']} | "
                     f"{audit['degenerate_count']} "
                     f"({audit['degenerate_share']:.0%}) | "
                     f"{counts['empty']} | {counts['all_null']} | "
                     f"{counts['zero_only']} |")
        L.append("")
        if degeneracy["questions"]:
            L.append(f"{degeneracy['total_questions_with_any_degeneracy']} "
                     f"question(s) degenerate under at least one seed: "
                     f"**{degeneracy['always_degenerate_count']} under "
                     f"every seed**, "
                     f"**{degeneracy['sometimes_degenerate_count']} "
                     f"under some seeds only**.\n")
            L.append("| ID | Category | Difficulty | Status | "
                     "Kind by seed |")
            L.append("|---|---|---|---|---|")
            for q in degeneracy["questions"]:
                status = ("degenerate (all seeds)"
                          if q["status"] == "always_degenerate"
                          else "degenerate (some seeds)")
                kinds = "; ".join(
                    f"{seed}: {q['kinds_by_seed'][str(seed)] or '—'}"
                    for seed in degeneracy["seeds"])
                L.append(f"| {q['id']} | {q['category']} | "
                         f"{q['difficulty']} | {status} | {kinds} |")
            L.append("")
            L.append("Reading: a question degenerate under every seed "
                     "needs fixing in the gold set or the data "
                     "generator — it cannot discriminate on any draw. "
                     "One degenerate under some seeds only is seed "
                     "luck: its score contribution moves with the "
                     "database contents, so read its pass/fail next "
                     "to the seed-sensitivity table, not as a system "
                     "property.")
        else:
            L.append("No gold result was empty, all-null or zero-only "
                     "under any seed — every question's gold answer "
                     "carries information a candidate must reproduce.")
        L.append("")
    L.append("## Latency (per-question generation time, first pass)\n")
    L.append("| System | Mean | Mean 95% bootstrap CI | p95 | p99 | Max |")
    L.append("|---|---|---|---|---|---|")
    for name, s in (("system_a", a), ("system_b", b)):
        lat = s["latency"]
        L.append(f"| {name} | {lat['mean_ms']:.2f} ms | "
                 f"{_bootstrap_cell_ms(lat.get('mean_bootstrap_95ci'))} | "
                 f"{lat['p95_ms']:.2f} ms | "
                 f"{_ms_cell(lat.get('p99_ms'))} | "
                 f"{_ms_cell(lat.get('max_ms'))} |")
    L.append("")
    L.append("The p99 and maximum are the tail profile: p95 covers the "
             "slowest 5% of questions, p99 the slowest 1%, and the maximum "
             "is the single slowest question, so a good mean cannot hide a "
             "bad tail. The slowest questions behind each tail:")
    L.append("")
    for name, s in (("system_a", a), ("system_b", b)):
        slowest = s["latency"].get("slowest_questions")
        if slowest is None:
            continue
        if not slowest:
            L.append(f"- {name}: no questions timed.")
            continue
        listed = ", ".join(
            f"{q['id']} ({q['category']}, {q['difficulty']}, "
            f"{q['latency_ms']:.2f} ms)" for q in slowest)
        L.append(f"- {name} slowest: {listed}.")
    L.append("")
    by_outcome = {name: s["latency"].get("by_outcome")
                  for name, s in (("system_a", a), ("system_b", b))}
    if any(by_outcome.values()):
        L.append("Latency by outcome — the same latencies split by "
                 "whether the answer was correct, so slow failures "
                 "and fast wrong answers are visible next to the "
                 "tail. A positive difference means incorrect answers "
                 "are slower than correct ones; \"—\" means that "
                 "outcome never happened, so there is no latency "
                 "for it (not a 0 ms latency).")
        L.append("")
        L.append("| System | Correct n | Correct mean | Correct median | "
                 "Incorrect n | Incorrect mean | Incorrect median | "
                 "Mean diff (incorrect − correct) | "
                 "Median diff (incorrect − correct) |")
        L.append("|---|---|---|---|---|---|---|---|---|")
        for name in ("system_a", "system_b"):
            outcome = by_outcome[name]
            if not outcome:
                L.append(f"| {name} | — | — | — | — | — | — | — | — |")
                continue
            correct, incorrect = outcome["correct"], outcome["incorrect"]
            L.append(
                f"| {name} | {correct['n']} | "
                f"{_ms_cell(correct['mean_ms'])} | "
                f"{_ms_cell(correct['median_ms'])} | "
                f"{incorrect['n']} | "
                f"{_ms_cell(incorrect['mean_ms'])} | "
                f"{_ms_cell(incorrect['median_ms'])} | "
                f"{_signed_ms_cell(outcome['incorrect_minus_correct_mean_ms'])} | "
                f"{_signed_ms_cell(outcome['incorrect_minus_correct_median_ms'])} |")
        L.append("")
        L.append("Reading: incorrect answers much slower than correct "
                 "ones mean the system spends its time budget on "
                 "questions it still gets wrong; incorrect answers "
                 "much faster can mean it gives up or guesses quickly "
                 "on the hard questions instead of working on them. "
                 "Read the median next to the mean — a mean gap with "
                 "no median gap is a few very slow failures, not a "
                 "typical failure being slow.")
        L.append("")
    L.append("The rule-based systems here answer in well under a millisecond, so "
             "these numbers are a floor, not a finding: they exist so that when an "
             "LLM-backed system is dropped into the same harness boundary, its "
             "latency cost shows up next to its accuracy gain instead of hiding "
             "behind it. A system that is 5 points more accurate but 100x slower "
             "is a different trade-off, and this table is where it becomes visible.")
    L.append("")
    L.append("The bootstrap CI is the uncertainty on the mean: it resamples the "
             "per-question latencies, so a handful of very slow questions widens "
             "it. Read the interval next to the p95 — a mean whose interval is "
             "wide while the p95 sits far above it is a mean driven by its tail, "
             "not by typical questions, and the two systems' intervals say "
             "whether a mean-latency gap between them is real or just a few "
             "slow questions landing on one side.")
    L.append("")
    flaky_a = a.get("flaky_questions")
    flaky_b = b.get("flaky_questions")
    if flaky_a is not None and flaky_b is not None:
        runs = flaky_a["runs"]
        L.append("## Flaky questions (pass-consistency across repeated runs)\n")
        L.append(f"Each system answered every question {runs} times in the "
                 f"repeated runs (plus the recorded first pass). A question "
                 f"that is right on some runs and wrong on others is flaky: "
                 f"its contribution to the headline accuracy is luck, not "
                 f"capability. For a deterministic system this list is empty "
                 f"— which is itself the finding. A non-deterministic system "
                 f"(for example an LLM-backed one) will show its wobble here "
                 f"first, before it shows up as noise in the headline number.\n")
        for name, flaky in (("system_a", flaky_a), ("system_b", flaky_b)):
            if flaky["flaky_count"] == 0:
                L.append(f"- {name}: **0 flaky questions** — every question "
                         f"was correct on every run or wrong on every run.")
            else:
                L.append(f"- {name}: **{flaky['flaky_count']} flaky "
                         f"question(s)** (least consistent first):\n")
                L.append("| ID | Category | Difficulty | Correct runs |")
                L.append("|---|---|---|---|")
                for q in flaky["questions"]:
                    L.append(f"| {q['id']} | {q['category']} | "
                             f"{q['difficulty']} | {q['correct_runs']}/"
                             f"{q['runs']} |")
                L.append("")
        L.append("")
    L.append("## Per-category accuracy\n")
    L.append("A category's headline percentage alone overstates how much "
             "is known when the category holds only a handful of "
             "questions: 100% on n=4 has a Wilson interval roughly "
             "[0.40, 1.00]. Read the interval, not just the point "
             "estimate — a wide interval means the category needs more "
             "questions before its accuracy can be trusted.\n")
    L.append("The B − A column is the paired difference inside the "
             "category, with its own bootstrap 95% CI: both systems "
             "answer the same questions, so this interval is narrower "
             "than the two Wilson intervals would suggest, and an "
             "interval that excludes 0 is evidence B really is better "
             "(or worse) than A *on that kind of question* — the "
             "headline difference alone cannot say where the "
             "improvement lives.\n")
    L.append("| Category | n | system_a | system_a 95% Wilson CI | system_b | system_b 95% Wilson CI | B − A | B − A 95% bootstrap CI |")
    L.append("|---|---|---|---|---|---|---|---|")
    for cat, v in res["per_category"].items():
        diff = v.get("difference_b_minus_a")
        diff_text = f"{diff:+.0%}" if diff is not None else "—"
        L.append(f"| {cat} | {v['n']} | {v['system_a_accuracy']:.0%} | "
                 f"{_wilson_cell(v.get('system_a_wilson_95ci'))} | "
                 f"{v['system_b_accuracy']:.0%} | "
                 f"{_wilson_cell(v.get('system_b_wilson_95ci'))} | "
                 f"{diff_text} | "
                 f"{_wilson_cell(v.get('difference_bootstrap_95ci'))} |")
    L.append("")
    pcm = res.get("per_category_mcnemar")
    if pcm:
        alpha = pcm["alpha"]
        m = pcm["category_count"]
        L.append("## Per-category McNemar tests "
                 "(Holm–Bonferroni corrected)\n")
        L.append("The headline McNemar test says whether B beats A "
                 "overall; these paired tests run inside each "
                 "category to say where. Testing many categories at "
                 f"once manufactures false positives — at "
                 f"alpha = {alpha:g}, a family of {m} "
                 f"{'category' if m == 1 else 'categories'} expects "
                 f"about {m * alpha:.1f} \"significant\" "
                 f"{'category' if m * alpha == 1 else 'categories'} "
                 "by chance alone even when the systems are "
                 "identical — so the raw p-values are "
                 "Holm–Bonferroni adjusted across the whole family "
                 "(including categories with no discordant "
                 "questions, which were still tested) and only the "
                 "adjusted column decides significance. Holm "
                 "controls the family-wise error rate without "
                 "assuming the categories are independent, and is "
                 "less conservative than plain Bonferroni, which "
                 "matters when most categories hold only a handful "
                 "of questions. The b/c counts are the discordant "
                 "questions the test runs on (b: A wrong, B right; "
                 "c: A right, B wrong) and sum to the headline "
                 "McNemar b/c above.\n")
        L.append("| Category | n | b (A wrong, B right) | "
                 "c (A right, B wrong) | Raw p | Holm-adjusted p | "
                 "Significant after correction? |")
        L.append("|---|---|---|---|---|---|---|")
        for cat, v in pcm["categories"].items():
            L.append(f"| {cat} | {v['n']} | {v['b']} | {v['c']} | "
                     f"{v['p_value']:.4g} | "
                     f"{v['holm_adjusted_p_value']:.4g} | "
                     f"{'yes' if v['significant_holm'] else 'no'} |")
        L.append("")
        raw_only = [cat for cat in pcm["significant_raw_categories"]
                    if cat not in pcm["significant_holm_categories"]]
        L.append(f"{pcm['raw_significant_count']} of {m} categories "
                 f"are significant at alpha = {alpha:g} before "
                 f"correction; **{pcm['holm_significant_count']} "
                 f"{'remains' if pcm['holm_significant_count'] == 1 else 'remain'} "
                 f"significant after Holm–Bonferroni "
                 f"correction**"
                 + (f": {', '.join(pcm['significant_holm_categories'])}"
                    if pcm["significant_holm_categories"] else "")
                 + ".")
        if raw_only:
            L.append(f"Significant raw but not after correction: "
                     f"{', '.join(raw_only)} — exactly the "
                     f"false-positive risk the correction exists "
                     f"for; treat those categories as unproven, "
                     f"not as wins, until they hold more questions.")
        no_discordant = [cat for cat, v in pcm["categories"].items()
                         if v["discordant"] == 0]
        if no_discordant:
            L.append(f"{len(no_discordant)} "
                     f"{'category has' if len(no_discordant) == 1 else 'categories have'} "
                     f"no discordant questions (b = c = 0, p = 1): "
                     f"{', '.join(no_discordant)} — the systems "
                     f"agree there, so there is no difference for "
                     f"the test to find.")
        L.append("")
    L.append("## Exact-match gap by category\n")
    L.append("Execution accuracy says the answer is right; exact match "
             "says the SQL is the gold SQL. The gap is the questions a "
             "system got right by a different query — the same answer "
             "reached another way. A gap concentrated in one category "
             "means the gold SQL there is one of several equivalent "
             "forms, so exact-match rate understates the system there; "
             "a zero gap means that when the system is right it writes "
             "exactly the gold query. Read the gap before trusting "
             "exact match as a proxy for correctness: a system can be "
             "100% execution-correct in a category and still show a "
             "large gap, and that is a property of the gold SQL, not a "
             "failure of the system.\n")
    L.append("| Category | n | system_a exec | system_a exact | system_a gap | system_b exec | system_b exact | system_b gap |")
    L.append("|---|---|---|---|---|---|---|---|")

    def _gap_cell(v, name):
        em = v.get(f"{name}_exact_match")
        gap = v.get(f"{name}_exact_match_gap")
        if em is None or gap is None:
            return "—"
        return f"{gap} ({gap / v['n']:.0%})"

    def _count_cell(v, key, acc_key):
        n = v.get(key)
        if n is None:
            return "—"
        return f"{n} ({v[acc_key]:.0%})"

    total_gap = {"system_a": 0, "system_b": 0}
    total_n = 0
    for cat, v in res["per_category"].items():
        total_n += v["n"]
        for name in ("system_a", "system_b"):
            gap = v.get(f"{name}_exact_match_gap")
            if gap is not None:
                total_gap[name] += gap
        L.append(f"| {cat} | {v['n']} | "
                 f"{_count_cell(v, 'system_a_correct', 'system_a_accuracy')} | "
                 f"{_count_cell(v, 'system_a_exact_match', 'system_a_exact_match_rate')} | "
                 f"{_gap_cell(v, 'system_a')} | "
                 f"{_count_cell(v, 'system_b_correct', 'system_b_accuracy')} | "
                 f"{_count_cell(v, 'system_b_exact_match', 'system_b_exact_match_rate')} | "
                 f"{_gap_cell(v, 'system_b')} |")
    L.append("")
    if all(v.get("system_a_exact_match_gap") is not None
           and v.get("system_b_exact_match_gap") is not None
           for v in res["per_category"].values()):
        L.append(f"Overall gap: system_a {total_gap['system_a']} of "
                 f"{total_n} ({total_gap['system_a'] / total_n:.0%}), "
                 f"system_b {total_gap['system_b']} of {total_n} "
                 f"({total_gap['system_b'] / total_n:.0%}).")
        worst = sorted(res["per_category"].items(),
                       key=lambda kv: (-kv[1]["system_b_exact_match_gap"],
                                       kv[0]))
        top_cat, top_v = worst[0]
        if top_v["system_b_exact_match_gap"]:
            sentence = (f"The gap is concentrated: "
                        f"{top_v['system_b_exact_match_gap']} of system_b's "
                        f"{total_gap['system_b']} gap questions sit in "
                        f"{top_cat}")
            if top_cat == "count_by_date_range":
                sentence += (" — its month questions are written with "
                             "`strftime('%Y-%m', order_date)` where the gold "
                             "SQL uses `BETWEEN`, the same filter in "
                             "another form")
            L.append(sentence + ".")
    L.append("")
    L.append("## Per-difficulty accuracy\n")
    L.append("Same reading as the per-category table: a difficulty's "
             "headline percentage alone overstates how much is known "
             "when the difficulty holds only a handful of questions. "
             "Read the interval, not just the point estimate — a wide "
             "interval means the difficulty needs more questions before "
             "its accuracy can be trusted.\n")
    L.append("The B − A column is the paired difference inside the "
             "difficulty, with its own bootstrap 95% CI — the same "
             "reading as in the per-category table: an interval that "
             "excludes 0 is evidence B really is better (or worse) "
             "than A *at that difficulty*, so the improvement can be "
             "located by difficulty as well as by category. A "
             "difficulty where the interval covers 0 is one where the "
             "headline gap could be a handful of questions either way.\n")
    L.append("| Difficulty | n | system_a | system_a 95% Wilson CI | system_b | system_b 95% Wilson CI | B − A | B − A 95% bootstrap CI |")
    L.append("|---|---|---|---|---|---|---|---|")
    for diff, v in res["per_difficulty"].items():
        diff_val = v.get("difference_b_minus_a")
        diff_text = f"{diff_val:+.0%}" if diff_val is not None else "—"
        L.append(f"| {diff} | {v['n']} | {v['system_a_accuracy']:.0%} | "
                 f"{_wilson_cell(v.get('system_a_wilson_95ci'))} | "
                 f"{v['system_b_accuracy']:.0%} | "
                 f"{_wilson_cell(v.get('system_b_wilson_95ci'))} | "
                 f"{diff_text} | "
                 f"{_wilson_cell(v.get('difference_bootstrap_95ci'))} |")
    L.append("")
    mono = res.get("difficulty_monotonicity")
    if mono:
        L.append("## Difficulty monotonicity\n")
        L.append("Accuracy should fall easy → medium → hard: harder "
                 "questions should be harder. A system that scores "
                 "higher on a harder difficulty than on an easier one "
                 "is a warning — either the difficulty labels are "
                 "wrong for those questions, or the system has a "
                 "blind spot on the \"easier\" kind. Check the n in "
                 "the table above before reading much into a gap: a "
                 "violation on a 4-question cell is a handful of "
                 "questions, not a pattern.\n")
        for name in ("system_a", "system_b"):
            s = mono["systems"][name]
            if s["monotonic"]:
                L.append(f"- {name}: **monotonic** — accuracy falls "
                         f"{' → '.join(mono['difficulties'])} as it should.")
            else:
                parts = []
                for v in s["violations"]:
                    parts.append(
                        f"{v['harder']} {v['harder_accuracy']:.0%} "
                        f"(n={v['harder_n']}) beats {v['easier']} "
                        f"{v['easier_accuracy']:.0%} (n={v['easier_n']}) "
                        f"by {v['gap']:.0%}")
                L.append(f"- {name}: **not monotonic** — "
                         + "; ".join(parts) + ".")
        L.append("")
    observed = res.get("observed_difficulty")
    if observed:
        L.append("## Observed difficulty index\n")
        L.append("The declared difficulty is a label written when the "
                 "question was authored; the observed difficulty is what "
                 "the systems actually do with it. A question's observed "
                 "pass rate is the mean of the two systems' fractions "
                 "correct over the repeated runs, so 0 means neither "
                 "system ever passes it and 1 means both pass it every "
                 "time. Read the per-difficulty means against the "
                 "labels: if a harder difficulty averages above an "
                 "easier one, the ladder itself is suspect — and the "
                 "flagged questions are the individual labels to "
                 "re-check first. A flag is a candidate for "
                 "re-labelling, not a verdict: a question can be hard "
                 "for a system because of a blind spot rather than "
                 "intrinsic difficulty.\n")
        L.append("| Difficulty | n | Mean observed pass rate |")
        L.append("|---|---|---|")
        for diff, v in observed["by_difficulty"].items():
            L.append(f"| {diff} | {v['n']} | "
                     f"{v['mean_observed_pass_rate']:.2f} |")
        L.append("")
        harder = observed["harder_than_labelled"]
        easier = observed["easier_than_labelled"]
        if not harder and not easier:
            L.append("No question is flagged: every easy / medium "
                     "question is passed at least sometimes, and no "
                     "medium / hard question is passed every time by "
                     "both systems — the labels survive this check.")
        else:
            if harder:
                L.append(f"**{len(harder)} harder than labelled** "
                         f"(labelled easy / medium, observed pass rate "
                         f"0.00 — neither system ever passes them):\n")
                L.append("| ID | Category | Labelled |")
                L.append("|---|---|---|")
                for q in harder:
                    L.append(f"| {q['id']} | {q['category']} | "
                             f"{q['difficulty']} |")
                L.append("")
            if easier:
                L.append(f"**{len(easier)} easier than labelled** "
                         f"(labelled medium / hard, observed pass rate "
                         f"1.00 — both systems pass them every time):\n")
                L.append("| ID | Category | Labelled |")
                L.append("|---|---|---|")
                for q in easier:
                    L.append(f"| {q['id']} | {q['category']} | "
                             f"{q['difficulty']} |")
                L.append("")
        L.append("")
    matrix = res.get("coverage_matrix")
    if matrix:
        L.append("## Gold-set coverage matrix\n")
        L.append(f"Every category × difficulty cell should hold enough "
                 f"questions for its per-category and per-difficulty "
                 f"numbers to mean something. A cell with fewer than "
                 f"{matrix['thin_threshold']} questions is **thin**; an "
                 f"empty cell means that difficulty is unmeasured for "
                 f"that category at all. Growing the gold set should "
                 f"start with the empty cells, then the thin ones.\n")
        diffs = matrix["difficulties"]
        L.append("| Category | " + " | ".join(diffs) + " |")
        L.append("|---|" + "---|" * len(diffs))
        for cat in matrix["categories"]:
            row = matrix["cells"][cat]
            cells = [f"{row[d]} ⚠ empty" if row[d] == 0
                     else f"{row[d]} ⚠ thin" if row[d] < matrix["thin_threshold"]
                     else str(row[d])
                     for d in diffs]
            L.append(f"| {cat} | " + " | ".join(cells) + " |")
        L.append("")
        n_empty = len(matrix["empty_cells"])
        n_thin = len(matrix["thin_cells"])
        L.append(f"Coverage: {matrix['total_cells'] - n_empty - n_thin} of "
                 f"{matrix['total_cells']} cells have at least "
                 f"{matrix['thin_threshold']} questions, "
                 f"{n_thin} thin, {n_empty} empty.")
        if n_empty:
            L.append("Empty cells: " + ", ".join(
                f"{c['category']} / {c['difficulty']}"
                for c in matrix["empty_cells"]) + ".")
        if n_thin:
            L.append("Thin cells: " + ", ".join(
                f"{c['category']} / {c['difficulty']} ({c['count']})"
                for c in matrix["thin_cells"]) + ".")
        L.append("")
    concentration = res.get("category_concentration")
    if concentration:
        L.append("## Category concentration profile\n")
        L.append("Per-category accuracy only stratifies the headline if "
                 "no one category carries it. This profile weights the "
                 "categories by their share of the gold set: the largest "
                 "share, the Shannon entropy of the shares, and the "
                 "effective number of categories (2 ** entropy) — the "
                 "number of evenly sized categories this set behaves "
                 "like. A largest share above "
                 f"{concentration['dominance_threshold']:.0%} is flagged "
                 "**dominated**: the headline then mostly measures that "
                 "one category, however many categories exist.\n")
        if concentration["total_questions"] == 0:
            L.append("No gold questions — there is nothing to "
                     "concentrate.")
        else:
            L.append("| Category | n | Share |")
            L.append("|---|---|---|")
            for cat, v in concentration["categories"].items():
                flag = (" ⚠ largest"
                        if cat in concentration["largest_categories"]
                        else "")
                L.append(f"| {cat} | {v['count']} | "
                         f"{v['share']:.1%}{flag} |")
            L.append("")
            L.append(f"Largest category: "
                     f"{', '.join(concentration['largest_categories'])} "
                     f"with {concentration['largest_count']} of "
                     f"{concentration['total_questions']} questions "
                     f"({concentration['largest_share']:.1%}). "
                     f"Shannon entropy "
                     f"{concentration['shannon_entropy_bits']:.2f} bits "
                     f"of a maximum "
                     f"{concentration['max_entropy_bits']:.2f} bits for "
                     f"{concentration['category_count']} categories "
                     f"(normalised "
                     f"{concentration['normalised_entropy']:.2f}); "
                     f"effective number of categories "
                     f"{concentration['effective_number_of_categories']:.1f}.")
            verdict = (
                f"dominated — the largest category exceeds "
                f"{concentration['dominance_threshold']:.0%} of the gold "
                f"set, so the headline accuracy mostly measures it; "
                f"growing the other categories is what would change "
                f"that"
                if concentration["dominated"] else
                f"not dominated — no category exceeds "
                f"{concentration['dominance_threshold']:.0%} of the gold "
                f"set, so the headline is not carried by one category "
                f"by volume alone")
            L.append(f"Verdict: the gold set is **{verdict}**.")
        L.append("")
    complexity = res.get("gold_complexity")
    if complexity:
        L.append("## Gold SQL complexity profile\n")
        L.append("Each gold question is profiled by its gold SQL: how many "
                 "joins, how many WHERE filters, and how many aggregate "
                 "calls (COUNT / SUM / AVG / MIN / MAX) it carries. A "
                 "BETWEEN range counts as one filter. The table summarises "
                 "each category; the per-question profile is in "
                 "results.json. Read it against the difficulty labels: a "
                 "category labelled easy whose SQL joins two tables and "
                 "filters twice is mislabelled, not easy — and a category "
                 "whose failures cluster where its SQL is most complex "
                 "points at a capability gap, not a labelling one.\n")
        L.append("| Category | n | Mean joins | Mean filters | Mean aggregates | Mean total | Max total |")
        L.append("|---|---|---|---|---|---|---|")
        for cat, v in complexity["categories"].items():
            L.append(f"| {cat} | {v['n']} | {v['mean_joins']:.2f} | "
                     f"{v['mean_filters']:.2f} | "
                     f"{v['mean_aggregates']:.2f} | "
                     f"{v['mean_total']:.2f} | {v['max_total']} |")
        L.append("")
        overall = complexity["overall"]
        L.append(f"Overall across {overall['n']} questions: mean "
                 f"{overall['mean_joins']:.2f} joins, "
                 f"{overall['mean_filters']:.2f} filters, "
                 f"{overall['mean_aggregates']:.2f} aggregates per question "
                 f"(mean total {overall['mean_total']:.2f}).\n")
        most = overall["most_complex"]
        if most:
            L.append("Most complex questions: " + ", ".join(
                f"{q['id']} ({q['category']}, {q['joins']} join(s), "
                f"{q['filters']} filter(s), {q['aggregates']} aggregate(s))"
                for q in most) + ".")
        L.append("")
    cand_delta = res.get("candidate_complexity_delta")
    if cand_delta:
        L.append("## Candidate-vs-gold SQL complexity delta\n")
        L.append("The gold profile above says what the questions demand; "
                 "this says what each system actually writes. Every "
                 "candidate statement is profiled with the same joins / "
                 "filters / aggregates counter and the delta is "
                 "candidate minus gold: positive is **over-built** "
                 "(extra parts the question did not need), negative "
                 "is **under-built** (a dropped join or filter). "
                 "Split by outcome, harmless verbosity (over-built "
                 "but correct) separates from the gap that costs "
                 "accuracy. Matched total is not an exact profile "
                 "match — dropping a join and adding a filter nets "
                 "to zero while building a different query. Answers "
                 "with no SQL are counted but excluded from the "
                 "means: no query is a generation failure, not an "
                 "under-built one.\n")
        if cand_delta["total_questions"] == 0:
            L.append("No gold questions — no candidate SQL to profile.")
        else:
            L.append("| System | Outcome | n | With SQL | Mean Δ joins | "
                     "Mean Δ filters | Mean Δ aggregates | "
                     "Mean Δ total | Mean |Δ total| | Over-built | "
                     "Under-built | Matched total | Exact profile |")
            L.append("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
            for name in ("system_a", "system_b"):
                block = cand_delta["systems"][name]
                for outcome in ("overall", "correct", "incorrect"):
                    v = block[outcome]
                    mean_abs = ("—" if v["mean_abs_delta_total"] is None
                                else f"{v['mean_abs_delta_total']:.2f}")
                    L.append(
                        f"| {name} | {outcome} | {v['n']} | "
                        f"{v['n_with_sql']} | "
                        f"{_delta_cell(v['mean_delta_joins'])} | "
                        f"{_delta_cell(v['mean_delta_filters'])} | "
                        f"{_delta_cell(v['mean_delta_aggregates'])} | "
                        f"{_delta_cell(v['mean_delta_total'])} | "
                        f"{mean_abs} | {v['over_built_count']} | "
                        f"{v['under_built_count']} | "
                        f"{v['matched_total_count']} | "
                        f"{v['profile_match_count']} |")
            L.append("")
            for name in ("system_a", "system_b"):
                block = cand_delta["systems"][name]
                gap = block["incorrect_minus_correct_mean_delta_total"]
                abs_gap = block[
                    "incorrect_minus_correct_mean_abs_delta_total"]
                if gap is None:
                    L.append(f"{name}: no correct-vs-incorrect delta "
                             "comparison — one outcome produced no "
                             "candidate SQL.")
                else:
                    if gap < -0.005:
                        reading = ("failures are under-built relative "
                                   "to correct answers — missing query "
                                   "parts, not extra ones")
                    elif gap > 0.005:
                        reading = ("failures are over-built relative "
                                   "to correct answers — extra query "
                                   "parts are part of what breaks them")
                    else:
                        reading = ("failures match correct answers on "
                                   "mean complexity — the gap is in "
                                   "which parts, not how many")
                    L.append(
                        f"{name}: incorrect mean Δ total "
                        f"{_delta_cell(block['incorrect']['mean_delta_total'])} "
                        f"vs correct "
                        f"{_delta_cell(block['correct']['mean_delta_total'])} "
                        f"(incorrect − correct {_delta_cell(gap)}; "
                        f"mean |Δ total| gap {_delta_cell(abs_gap)}) — "
                        f"{reading}.")
                for label, key in (("most over-built",
                                    "most_over_built"),
                                   ("most under-built",
                                    "most_under_built")):
                    rows = block[key]
                    if rows:
                        L.append(f"{name} {label}: " + ", ".join(
                            f"{q['id']} ({q['category']}, Δ total "
                            f"{q['delta']['total']:+d}, "
                            f"{'correct' if q['execution_correct'] else 'incorrect'})"
                            for q in rows) + ".")
        L.append("")
    constructs = res.get("gold_construct_coverage")
    if constructs:
        L.append("## Gold SQL construct coverage\\n")
        L.append("Category balance does not say what SQL a system must "
                 "be able to write. This profile counts, over the gold "
                 "SQL, how many questions exercise each construct: "
                 "**absent** means no gold query uses it, so the "
                 "headline accuracy measures nothing about that "
                 "capability; **thin** (fewer than "
                 f"{constructs['thin_threshold']} questions) means a "
                 "reading on it would rest on too little. Growing the "
                 "gold set should start with the absent constructs.\\n")
        if constructs["total_questions"] == 0:
            L.append("No gold questions — no construct is exercised.")
        else:
            L.append("| Construct | Questions | Share | Categories | Status |")
            L.append("|---|---|---|---|---|")
            for v in constructs["constructs"].values():
                flag = " ⚠" if v["status"] != "covered" else ""
                L.append(f"| {v['label']} | {v['count']} | "
                         f"{v['share']:.1%} | {len(v['categories'])} | "
                         f"{v['status']}{flag} |")
            L.append("")
            absent = [constructs["constructs"][key]["label"]
                      for key in constructs["absent_constructs"]]
            thin = [f"{constructs['constructs'][t['construct']]['label']} "
                    f"({t['count']})"
                    for t in constructs["thin_constructs"]]
            L.append(f"{constructs['covered_count']} of "
                     f"{constructs['construct_count']} constructs are "
                     f"covered by at least "
                     f"{constructs['thin_threshold']} of the "
                     f"{constructs['total_questions']} gold questions.")
            if absent:
                L.append("Absent — unmeasured by this gold set: "
                         + ", ".join(absent) + ".")
            if thin:
                L.append("Thin: " + ", ".join(thin) + ".")
            if not absent and not thin:
                L.append("Every construct is exercised — no SQL "
                         "capability in the list is unmeasured.")
        L.append("")
    per_construct = res.get("per_construct_accuracy")
    if per_construct:
        L.append("## Per-construct accuracy\n")
        L.append("Construct coverage above counts the questions "
                 "exercising each construct; this says whether the "
                 "systems can write it. Each row is the accuracy on "
                 "exactly the questions whose gold SQL uses that "
                 "construct, with a Wilson 95% CI — a construct "
                 "carried by a handful of questions can show 100% "
                 "while meaning almost nothing. Constructs overlap "
                 "(one question can carry WHERE, JOIN and an "
                 "aggregate at once), so the rows are readings on "
                 "overlapping subsets, not a partition of the gold "
                 "set. **Absent** rows are unmeasured capabilities, "
                 "not failures; **thin** rows (fewer than "
                 f"{per_construct['thin_threshold']} questions) rest "
                 "on too little to read.\n")
        if per_construct["total_questions"] == 0:
            L.append("No gold questions — no construct accuracy to "
                     "report.")
        else:
            L.append("| Construct | n | system_a | 95% Wilson CI | "
                     "system_b | 95% Wilson CI | B − A | Status |")
            L.append("|---|---|---|---|---|---|---|---|")
            for v in per_construct["constructs"].values():
                flag = " ⚠" if v["status"] != "covered" else ""
                if v["n"] == 0:
                    L.append(f"| {v['label']} | 0 | — | — | — | — | — "
                             f"| {v['status']}{flag} |")
                else:
                    L.append(
                        f"| {v['label']} | {v['n']} "
                        f"| {v['system_a_accuracy']:.1%} "
                        f"({v['system_a_correct']}/{v['n']}) "
                        f"| {_wilson_cell(v['system_a_wilson_95ci'])} "
                        f"| {v['system_b_accuracy']:.1%} "
                        f"({v['system_b_correct']}/{v['n']}) "
                        f"| {_wilson_cell(v['system_b_wilson_95ci'])} "
                        f"| {v['difference_b_minus_a']:+.1%} "
                        f"| {v['status']}{flag} |")
            L.append("")
            absent = [per_construct["constructs"][key]["label"]
                      for key in per_construct["absent_constructs"]]
            thin = [f"{per_construct['constructs'][t['construct']]['label']} "
                    f"({t['count']})"
                    for t in per_construct["thin_constructs"]]
            if absent:
                L.append("Absent — no accuracy exists to report: "
                         + ", ".join(absent) + ".")
            if thin:
                L.append("Thin — read the interval, not the "
                         "percentage: " + ", ".join(thin) + ".")
            if not absent and not thin:
                L.append("Every construct carries enough questions "
                         "for its accuracy row to mean something.")
        L.append("")
    schema_cov = res.get("gold_schema_coverage")
    if schema_cov:
        L.append("## Gold schema coverage\n")
        L.append("Construct coverage says what SQL a system must "
                 "write; this says what part of the schema the "
                 "questions are about. Each table and column of the "
                 "live schema is counted over the gold SQL: "
                 "**absent** means no gold query references it, so "
                 "the headline accuracy measures nothing about "
                 "answering over it; **thin** (fewer than "
                 f"{schema_cov['thin_threshold']} questions) means "
                 "a reading on it would rest on too little. "
                 "`SELECT *` counts every column it returns; "
                 "COUNT(*) counts the table only. Growing the gold "
                 "set should start with the absent tables and "
                 "columns.\n")
        if schema_cov["total_questions"] == 0:
            L.append("No gold questions — no table or column is "
                     "exercised.")
        else:
            L.append("| Table | Questions | Share | Columns covered "
                     "| Status |")
            L.append("|---|---|---|---|---|")
            for table, v in schema_cov["tables"].items():
                flag = " ⚠" if v["status"] != "covered" else ""
                L.append(f"| {table} | {v['count']} | "
                         f"{v['share']:.1%} | "
                         f"{v['covered_column_count']}/"
                         f"{v['column_count']} | "
                         f"{v['status']}{flag} |")
            L.append("")
            L.append("| Column | Questions | Share | Status |")
            L.append("|---|---|---|---|")
            for table, v in schema_cov["tables"].items():
                for col, cv in v["columns"].items():
                    flag = " ⚠" if cv["status"] != "covered" else ""
                    L.append(f"| {table}.{col} | {cv['count']} | "
                             f"{cv['share']:.1%} | "
                             f"{cv['status']}{flag} |")
            L.append("")
            L.append(f"{schema_cov['covered_table_count']} of "
                     f"{schema_cov['table_count']} tables and "
                     f"{schema_cov['covered_column_count']} of "
                     f"{schema_cov['column_count']} columns are "
                     f"covered by at least "
                     f"{schema_cov['thin_threshold']} of the "
                     f"{schema_cov['total_questions']} gold "
                     f"questions.")
            if schema_cov["absent_tables"]:
                L.append("Absent tables — unmeasured by this gold "
                         "set: "
                         + ", ".join(schema_cov["absent_tables"])
                         + ".")
            thin_tables = [f"{t['table']} ({t['count']})"
                           for t in schema_cov["thin_tables"]]
            if thin_tables:
                L.append("Thin tables: " + ", ".join(thin_tables)
                         + ".")
            if schema_cov["absent_columns"]:
                L.append("Absent columns: "
                         + ", ".join(schema_cov["absent_columns"])
                         + ".")
            thin_columns = [f"{t['column']} ({t['count']})"
                            for t in schema_cov["thin_columns"]]
            if thin_columns:
                L.append("Thin columns: " + ", ".join(thin_columns)
                         + ".")
            if not (schema_cov["absent_tables"]
                    or schema_cov["thin_tables"]
                    or schema_cov["absent_columns"]
                    or schema_cov["thin_columns"]):
                L.append("Every table and column is exercised — no "
                         "part of the schema is unmeasured.")
        L.append("")
    shape = res.get("gold_answer_shape")
    if shape:
        L.append("## Gold answer-shape profile\n")
        L.append("Construct coverage says what SQL a system must write; "
                 "this says what result it must return. Each gold "
                 "answer on the primary seed"
                 + (f" ({shape['db_seed']})"
                    if shape.get("db_seed") is not None else "")
                 + " is classified as **empty** (no rows), **scalar** "
                 "(one row, one column), **single-row** (one row, any "
                 "other width) or **multi-row**. A set that is at "
                 f"least {shape['scalar_dominance_threshold']:.0%} "
                 "scalars is flagged **scalar-dominated**: it measures "
                 "single-number aggregation, and says little about "
                 "returning the right rows in the right columns, "
                 "several of them.\n")
        if shape["total_questions"] == 0:
            L.append("No gold questions — there are no gold answers "
                     "to profile.")
        else:
            L.append("| Category | n | Scalar | Single-row | Multi-row "
                     "| Empty | Scalar share | Columns | Mean rows |")
            L.append("|---|---|---|---|---|---|---|---|---|")
            for cat, v in shape["categories"].items():
                counts = v["shape_counts"]
                cols = ", ".join(
                    f"{c}×{n}" for c, n in v["column_counts"].items())
                flag = " ⚠ all scalar" if v["all_scalar"] else ""
                L.append(f"| {cat} | {v['n']} | {counts['scalar']} | "
                         f"{counts['single_row']} | "
                         f"{counts['multi_row']} | {counts['empty']} | "
                         f"{v['scalar_share']:.1%}{flag} | {cols} | "
                         f"{v['mean_rows']:.2f} |")
            L.append("")
            counts = shape["shape_counts"]
            L.append(f"Overall: {counts['scalar']} scalar, "
                     f"{counts['single_row']} single-row, "
                     f"{counts['multi_row']} multi-row and "
                     f"{counts['empty']} empty of "
                     f"{shape['total_questions']} gold answers "
                     f"({shape['scalar_share']:.1%} scalar); mean "
                     f"{shape['mean_rows']:.2f} rows (max "
                     f"{shape['max_rows']}) and mean "
                     f"{shape['mean_columns']:.2f} columns (max "
                     f"{shape['max_columns']}).")
            if shape["all_scalar_categories"]:
                L.append("All-scalar categories: "
                         + ", ".join(shape["all_scalar_categories"])
                         + ".")
            verdict = (
                f"scalar-dominated — at least "
                f"{shape['scalar_dominance_threshold']:.0%} of gold "
                f"answers are a single value, so the headline mostly "
                f"measures aggregation to one number; multi-row and "
                f"multi-column questions are what would measure "
                f"returning a table"
                if shape["scalar_dominated"] else
                f"not scalar-dominated — scalars are under "
                f"{shape['scalar_dominance_threshold']:.0%} of gold "
                f"answers, so the headline also exercises returning "
                f"rows and columns, not only single values")
            L.append(f"Verdict: the gold set is **{verdict}**.")
        L.append("")
    by_shape = res.get("accuracy_by_gold_answer_shape")
    if by_shape:
        L.append("## Accuracy by gold answer shape\n")
        L.append("The profile above counts the shapes; this says "
                 "whether the systems can return each one. Each row "
                 "is the accuracy on exactly the questions whose "
                 "gold answer has that shape on the primary seed"
                 + (f" ({by_shape['db_seed']})"
                    if by_shape.get("db_seed") is not None else "")
                 + ", with a Wilson 95% CI. Unlike constructs, the "
                 "shapes partition the gold set — every question "
                 "has exactly one — so the counts sum to the "
                 "gold-set size and the headline is their weighted "
                 "mean. **Absent** rows are unmeasured: no gold "
                 "answer has that shape, so nothing here says the "
                 "systems can or cannot return it. **Thin** rows "
                 "(fewer than "
                 f"{by_shape['thin_threshold']} questions) rest on "
                 "too little to read.\n")
        if by_shape["total_questions"] == 0:
            L.append("No gold questions — no shape accuracy to "
                     "report.")
        else:
            L.append("| Gold answer shape | n | Share | system_a | "
                     "95% Wilson CI | system_b | 95% Wilson CI | "
                     "B − A | Status |")
            L.append("|---|---|---|---|---|---|---|---|---|")
            for v in by_shape["shapes"].values():
                flag = " ⚠" if v["status"] != "covered" else ""
                if v["n"] == 0:
                    L.append(f"| {v['label']} | 0 | 0.0% | — | — | "
                             f"— | — | — | {v['status']}{flag} |")
                else:
                    L.append(
                        f"| {v['label']} | {v['n']} "
                        f"| {v['share']:.1%} "
                        f"| {v['system_a_accuracy']:.1%} "
                        f"({v['system_a_correct']}/{v['n']}) "
                        f"| {_wilson_cell(v['system_a_wilson_95ci'])} "
                        f"| {v['system_b_accuracy']:.1%} "
                        f"({v['system_b_correct']}/{v['n']}) "
                        f"| {_wilson_cell(v['system_b_wilson_95ci'])} "
                        f"| {v['difference_b_minus_a']:+.1%} "
                        f"| {v['status']}{flag} |")
            L.append("")
            non_scalar = by_shape["non_scalar"]
            if non_scalar["n"] == 0:
                L.append("Non-scalar aggregate: no non-scalar gold "
                         "answers — only scalar accuracy is "
                         "measured, so the headline says nothing "
                         "about returning rows or columns.")
            else:
                scalar = by_shape["shapes"]["scalar"]
                scalar_text = (
                    f"scalar system_a "
                    f"{scalar['system_a_accuracy']:.1%}, system_b "
                    f"{scalar['system_b_accuracy']:.1%}"
                    if scalar["n"] else "no scalar gold answers")
                L.append(
                    f"Non-scalar aggregate (single-row + multi-row "
                    f"+ empty): system_a "
                    f"{non_scalar['system_a_accuracy']:.1%} "
                    f"({non_scalar['system_a_correct']}/"
                    f"{non_scalar['n']}), system_b "
                    f"{non_scalar['system_b_accuracy']:.1%} "
                    f"({non_scalar['system_b_correct']}/"
                    f"{non_scalar['n']}), B − A "
                    f"{non_scalar['difference_b_minus_a']:+.1%} — "
                    f"against {scalar_text}.")
            absent = [by_shape["shapes"][key]["label"]
                      for key in by_shape["absent_shapes"]]
            thin = [f"{by_shape['shapes'][t['shape']]['label']} "
                    f"({t['count']})"
                    for t in by_shape["thin_shapes"]]
            if absent:
                L.append("Absent — no accuracy exists to report: "
                         + ", ".join(absent) + ".")
            if thin:
                L.append("Thin — read the interval, not the "
                         "percentage: " + ", ".join(thin) + ".")
            if not absent and not thin:
                L.append("Every shape carries enough questions "
                         "for its accuracy row to mean something.")
        L.append("")
    lengths = res.get("question_length_profile")
    if lengths:
        L.append("## Question-length profile\n")
        L.append("Difficulty labels the SQL a question needs, but the "
                 "wording carries part of the load. This profile "
                 "counts words per gold question (a date or "
                 "hyphenated term is one token) per difficulty and "
                 "category, and flags **outlier-length** questions "
                 "by Tukey fences within their own difficulty — "
                 f"beyond Q1/Q3 ± {lengths['outlier_iqr_factor']:g} × "
                 "IQR, at least "
                 f"{lengths['min_outlier_deviation_words']:g} words "
                 "from the difficulty median, in a difficulty with "
                 f"at least {lengths['min_outlier_group_size']} "
                 "questions. A flag means re-read the label, not "
                 "relabel it: a date range legitimately takes more "
                 "words than a plain count.\n")
        if lengths["total_questions"] == 0:
            L.append("No gold questions — there is no wording to "
                     "profile.")
        else:
            L.append("| Difficulty | n | Mean words | Median | Q1 | "
                     "Q3 | Min | Max | Outliers |")
            L.append("|---|---|---|---|---|---|---|---|---|")
            for diff, v in lengths["by_difficulty"].items():
                flag = " ⚠" if v["outlier_ids"] else ""
                L.append(f"| {diff} | {v['n']} | "
                         f"{v['mean_words']:.2f} | "
                         f"{v['median_words']:g} | {v['q1_words']:g} | "
                         f"{v['q3_words']:g} | {v['min_words']} | "
                         f"{v['max_words']} | "
                         f"{len(v['outlier_ids'])}{flag} |")
            L.append("")
            L.append("| Category | n | Mean words | Median | Min | "
                     "Max |")
            L.append("|---|---|---|---|---|---|")
            for cat, v in lengths["by_category"].items():
                L.append(f"| {cat} | {v['n']} | "
                         f"{v['mean_words']:.2f} | "
                         f"{v['median_words']:g} | {v['min_words']} | "
                         f"{v['max_words']} |")
            L.append("")
            overall = lengths["overall"]
            distribution = ", ".join(
                f"{words} words × {count}"
                for words, count in
                overall["word_count_counts"].items())
            L.append(f"Overall: mean {overall['mean_words']:.2f} "
                     f"words (median {overall['median_words']:g}, "
                     f"range {overall['min_words']}–"
                     f"{overall['max_words']}) over "
                     f"{lengths['total_questions']} questions; "
                     f"distribution: {distribution}.")
            increases = lengths["mean_length_increases_with_difficulty"]
            if increases is False:
                ladder = ", ".join(
                    f"{diff} "
                    f"{lengths['by_difficulty'][diff]['mean_words']:.2f}"
                    for diff in ("easy", "medium", "hard")
                    if diff in lengths["by_difficulty"])
                L.append(f"Mean length does not rise at every "
                         f"difficulty step ({ladder} words), so "
                         f"wording length alone does not track the "
                         f"declared difficulty in this gold set.")
            elif increases:
                L.append("Mean length rises at every difficulty "
                         "step, so longer wording broadly tracks "
                         "harder labels in this gold set.")
            if lengths["outliers"]:
                L.append("Outlier-length questions to re-check "
                         "against their difficulty labels: "
                         + ", ".join(
                             f"{o['id']} ({o['difficulty']}, "
                             f"{o['category']}, {o['word_count']} "
                             f"words vs difficulty median "
                             f"{o['difficulty_median_words']:g}, "
                             f"{'long' if o['kind'] == 'long_for_difficulty' else 'short'}"
                             f" for its difficulty)"
                             for o in lengths["outliers"]) + ".")
            else:
                L.append("No outlier-length questions — every "
                         "question's wording sits within its "
                         "difficulty's fences.")
            verdict = (
                f"{lengths['outlier_count']} outlier-length "
                f"question(s) ({lengths['long_outlier_count']} long, "
                f"{lengths['short_outlier_count']} short for their "
                f"difficulty) — re-read those labels before trusting "
                f"the per-difficulty split at face value"
                if lengths["outliers"] else
                "no outlier-length questions, so no difficulty "
                "label is contradicted by its wording length alone")
            L.append(f"Verdict: **{verdict}**.")
        L.append("")
    dups = res.get("gold_duplicates")
    if dups:
        L.append("## Gold-set near-duplicates\n")
        if dups["total_groups"] == 0:
            L.append("No two gold questions share a normalised question, "
                     "the same gold SQL, or the same canonical-form gold "
                     "SQL — every question measures something "
                     "distinct, at least by this check.")
        else:
            L.append(f"{dups['total_groups']} group(s) of gold questions "
                     f"measure the same thing twice: they share a "
                     f"normalised question (same wording, different case / "
                     f"punctuation), the same gold SQL under different "
                     f"wording, or the same gold SQL once table aliases "
                     f"and identifier quoting are stripped (canonical "
                     f"form). A shared gold SQL is a paraphrase — it "
                     f"tests robustness to phrasing, but it also "
                     f"double-counts one query in the headline accuracy. "
                     f"A canonical-form match is the same query written "
                     f"with different aliases or quoting. "
                     f"A shared question is a plain repeat.\n")
            L.append("| Kind | IDs | Shared text / SQL |")
            L.append("|---|---|---|")
            for g in dups["groups"]:
                shared = g["shared"].replace("|", "\\|")
                L.append(f"| {g['kind']} | {', '.join(g['ids'])} | `{shared}` |")
        L.append("")
    split = res.get("split_half")
    if split:
        h1, h2 = split["halves"]["half_1"], split["halves"]["half_2"]
        g = split["gap"]
        L.append("## Split-half reliability\n")
        L.append("The gold set is split into two interleaved halves "
                 "(even- vs odd-positioned questions, so both halves "
                 "span every category). If a headline accuracy is real, "
                 "both halves should tell roughly the same story; if it "
                 "is driven by one half of the questions, the halves "
                 "diverge — and so does the B − A improvement.\n")
        L.append("| Half | n | system_a | system_b | B − A |")
        L.append("|---|---|---|---|---|")
        for label, h in (("Half 1", h1), ("Half 2", h2)):
            L.append(f"| {label} | {h['n']} | "
                     f"{h['system_a_accuracy']:.1%} "
                     f"({h['system_a_correct']}/{h['n']}) | "
                     f"{h['system_b_accuracy']:.1%} "
                     f"({h['system_b_correct']}/{h['n']}) | "
                     f"{h['accuracy_difference_b_minus_a']:+.1%} |")
        L.append("")
        L.append(f"Half-to-half gap: system_a {g['system_a']:.1%}, "
                 f"system_b {g['system_b']:.1%}, "
                 f"B − A difference "
                 f"{g['accuracy_difference_b_minus_a']:.1%}.")
        verdict = ("balanced — every gap is within "
                   f"{split['balance_threshold']:.0%}, so the headline "
                   f"numbers are not carried by one half of the gold set"
                   if split["balanced"] else
                   "unbalanced — at least one gap exceeds "
                   f"{split['balance_threshold']:.0%}, so a headline "
                   f"number that large could be an artefact of which "
                   f"half of the questions happened to be asked")
        L.append(f"Verdict: the split-half reliability is **{verdict}**.")
        L.append("")
    loo = res.get("leave_one_out")
    if loo:
        L.append("## Leave-one-out sensitivity\n")
        if loo["n"] < 2:
            L.append("Fewer than two questions — there is nothing to "
                     "leave out.")
        else:
            L.append("One bad gold row should not move the headline. Each "
                     "question is dropped in turn and the headline numbers "
                     "recomputed: the largest move is the headline's "
                     "sensitivity to a single question. With "
                     f"{loo['n']} questions, one question can move an "
                     "accuracy by at most "
                     f"{1 / loo['n']:.1%} — a headline that moves more "
                     "than that on one question is a headline carried by "
                     "that question, and the most influential question is "
                     "the gold row to re-check first.\n")
            L.append("| Number | Overall | Without most influential question | Max single-question influence | Most influential question |")
            L.append("|---|---|---|---|---|")

            def _loo_row(label, series, signed):
                fmt = "{:+.1%}" if signed else "{:.1%}"
                ids = series["most_influential_ids"]
                first = ids[0] if ids else "—"
                tie = (f" ({len(ids)} tie)"
                       if len(ids) > 1 else "")
                without = (fmt.format(series["value_without"])
                           if series["value_without"] is not None else "—")
                L.append(f"| {label} | {fmt.format(series['overall'])} | "
                         f"{without} | "
                         f"{series['max_influence']:.1%} | "
                         f"{first}{tie} |")

            _loo_row("system_a accuracy", loo["system_a"], signed=False)
            _loo_row("system_b accuracy", loo["system_b"], signed=False)
            _loo_row("B − A difference", loo["difference_b_minus_a"],
                     signed=True)
            L.append("")
            worst = max(s["max_influence"]
                        for s in (loo["system_a"], loo["system_b"],
                                  loo["difference_b_minus_a"]))
            L.append(f"The most sensitive headline number moves by at most "
                     f"{worst:.1%} when one question is dropped. For scale, "
                     f"one question is {1 / loo['n']:.1%} of the "
                     f"{loo['n']}-question set: a headline that moved by "
                     f"several times that on one question would be a "
                     f"headline carried by that question.")
        L.append("")
    L.append("## Error analysis — system_a\n")
    if res["system_a_errors"]:
        counts = Counter(r["error"] for r in res["system_a_errors"])
        L.append(f"system_a failed {len(res['system_a_errors'])} of {a['n']} questions. "
                 f"Error categories: {dict(counts)}.\n")
        L.append("| ID | Category | Error | Candidate SQL |")
        L.append("|---|---|---|---|")
        for r in res["system_a_errors"]:
            L.append(f"| {r['id']} | {r['category']} | {r['error']} | `{r['candidate_sql']}` |")
        L.append("")
        L.append("Reading: system_a's failures are not random. They cluster exactly on "
                 "questions with a side, status, country, or date-range filter, and on "
                 "average-price questions — the documented weaknesses in `systems.py`. That clustering, "
                 "not the headline number, is what tells engineering what to fix, and "
                 "system_b is precisely that fix.")
    else:
        L.append("No errors.")
    cross = res.get("error_cross_tab")
    if cross:
        L.append("")
        L.append("## Error-type × category cross-tab\n")
        L.append("Which error types cluster in which categories: one row per "
                 "category, one column per error type, a cell counts that "
                 "system's failures of that type in that category. The bold "
                 "count in a row is that category's dominant error — the "
                 "failure mode to fix first for that kind of question. A "
                 "column that is all zeros is itself a finding: that error "
                 "never happens anywhere.\n")
        for name in ("system_a", "system_b"):
            tab = cross["systems"][name]
            if tab["total_errors"] == 0:
                L.append(f"- {name}: **0 failures** — nothing to cross-tabulate.")
                continue
            L.append(f"### {name} ({tab['total_errors']} failures)\n")
            L.append("| Category | " + " | ".join(cross["error_types"])
                     + " | Total |")
            L.append("|---|" + "---|" * (len(cross["error_types"]) + 1))
            for cat in cross["categories"]:
                cells = []
                for err in cross["error_types"]:
                    n = tab["cells"][cat][err]
                    cell = (f"**{n}**"
                            if n and tab["dominant_error"][cat] == err
                            else str(n))
                    cells.append(cell)
                L.append(f"| {cat} | " + " | ".join(cells)
                         + f" | {tab['category_totals'][cat]} |")
            L.append("")
            dom = defaultdict(list)
            for cat in cross["categories"]:
                if tab["dominant_error"][cat]:
                    dom[tab["dominant_error"][cat]].append(cat)
            parts = []
            for err in cross["error_types"]:
                if err in dom:
                    cats = dom[err]
                    parts.append(f"{err} dominates {len(cats)} "
                                 f"{'category' if len(cats) == 1 else 'categories'} "
                                 f"({', '.join(cats)})")
            L.append("Dominant error per category: " + "; ".join(parts) + ".")
            L.append("")
    cross_diff = res.get("error_cross_tab_by_difficulty")
    if cross_diff:
        L.append("")
        L.append("## Error-type × difficulty cross-tab\n")
        L.append("Which error types cluster at which difficulty: one row per "
                 "difficulty, one column per error type, a cell counts that "
                 "system's failures of that type at that difficulty. The bold "
                 "count in a row is that difficulty's dominant error. A "
                 "failure mode that dominates easy questions too is a basic "
                 "capability gap, not a hard-question problem.\n")
        for name in ("system_a", "system_b"):
            tab = cross_diff["systems"][name]
            if tab["total_errors"] == 0:
                L.append(f"- {name}: **0 failures** — nothing to cross-tabulate.")
                continue
            L.append(f"### {name} ({tab['total_errors']} failures)\n")
            L.append("| Difficulty | " + " | ".join(cross_diff["error_types"])
                     + " | Total |")
            L.append("|---|" + "---|" * (len(cross_diff["error_types"]) + 1))
            for diff in cross_diff["difficulties"]:
                cells = []
                for err in cross_diff["error_types"]:
                    n = tab["cells"][diff][err]
                    cell = (f"**{n}**"
                            if n and tab["dominant_error"][diff] == err
                            else str(n))
                    cells.append(cell)
                L.append(f"| {diff} | " + " | ".join(cells)
                         + f" | {tab['difficulty_totals'][diff]} |")
            L.append("")
            dom = defaultdict(list)
            for diff in cross_diff["difficulties"]:
                if tab["dominant_error"][diff]:
                    dom[tab["dominant_error"][diff]].append(diff)
            parts = []
            for err in cross_diff["error_types"]:
                if err in dom:
                    diffs = dom[err]
                    parts.append(f"{err} dominates {len(diffs)} "
                                 f"{'difficulty' if len(diffs) == 1 else 'difficulties'} "
                                 f"({', '.join(diffs)})")
            L.append("Dominant error per difficulty: " + "; ".join(parts) + ".")
            if (len(dom) == 1
                    and all(tab["dominant_error"][d]
                            for d in cross_diff["difficulties"])):
                err = next(iter(dom))
                L.append(f"{err} dominates every difficulty — the failure "
                         f"mode is not a hard-question problem; it spans "
                         f"the whole ladder, easy questions included.")
            L.append("")
    near_misses = res.get("numeric_near_misses")
    if near_misses:
        L.append("")
        L.append("## Numeric near-miss profile\n")
        L.append("Execution accuracy treats an answer 1% off and an answer "
                 "ten times too large as the same failure. This profile "
                 "looks only at wrong answers where both the gold and "
                 "candidate results are a single finite number, and "
                 "buckets their relative error. Candidate execution "
                 "errors and non-scalar or non-numeric results are "
                 "excluded and counted, not silently dropped. Buckets "
                 "are mutually exclusive: sign flips and zero-gold "
                 "answers are separated before the relative-error bands, "
                 "and the median relative error excludes zero-gold "
                 "answers because that ratio is undefined.\n")
        L.append("| System | Wrong | Scalar numeric wrong | Excluded | "
                 "≤1% | >1–5% | >5–25% | >25% | Sign flip | Zero gold | "
                 "Median relative error |")
        L.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
        for name in ("system_a", "system_b"):
            profile = near_misses["systems"][name]
            counts = profile["bucket_counts"]

            def bucket_cell(bucket, profile=profile, counts=counts):
                if not profile["eligible_wrong"]:
                    return "0"
                return (f"{counts[bucket]} "
                        f"({profile['bucket_shares'][bucket]:.0%})")

            median = profile["median_relative_error"]
            median_text = f"{median:.1%}" if median is not None else "—"
            L.append(
                f"| {name} | {profile['total_wrong']} | "
                f"{profile['eligible_wrong']} | "
                f"{profile['excluded_wrong']} | "
                f"{bucket_cell('within_1pct')} | "
                f"{bucket_cell('within_5pct')} | "
                f"{bucket_cell('within_25pct')} | "
                f"{bucket_cell('over_25pct')} | "
                f"{bucket_cell('sign_flip')} | "
                f"{bucket_cell('zero_gold')} | {median_text} |")
        L.append("")
        for name in ("system_a", "system_b"):
            profile = near_misses["systems"][name]
            if not profile["eligible_wrong"]:
                if profile["total_wrong"]:
                    L.append(
                        f"- {name}: no wrong scalar numeric answers; "
                        f"all {profile['total_wrong']} failures were "
                        "excluded from this profile.")
                else:
                    L.append(f"- {name}: no failures to profile.")
                continue
            sentence = (
                f"- {name}: {profile['near_miss_count']} of "
                f"{profile['eligible_wrong']} scalar numeric failures "
                f"({profile['near_miss_share']:.0%}) are within 5% of "
                "the gold answer.")
            if profile["near_miss_ids"]:
                sentence += (" Closest: "
                             + ", ".join(profile["near_miss_ids"]) + ".")
            median = profile["median_relative_error"]
            if median is not None:
                sentence += f" Median relative error is {median:.1%}."
                if not profile["near_miss_count"] and median > 0.25:
                    sentence += (" These are structural misses, not "
                                 "rounding differences.")
            if profile["excluded_wrong"]:
                reasons = profile["excluded_reasons"]
                parts = []
                if reasons["candidate_execution_error"]:
                    parts.append(
                        f"{reasons['candidate_execution_error']} candidate "
                        "execution error(s)")
                if reasons["gold_not_scalar_numeric"]:
                    parts.append(
                        f"{reasons['gold_not_scalar_numeric']} gold "
                        "result(s) not scalar numeric")
                if reasons["candidate_not_scalar_numeric"]:
                    parts.append(
                        f"{reasons['candidate_not_scalar_numeric']} "
                        "candidate result(s) not scalar numeric")
                sentence += " Excluded: " + ", ".join(parts) + "."
            L.append(sentence)
        L.append("")
    if failures_csv:
        L.append("")
        L.append(f"Full failure list for manual error review: `{failures_csv}` "
                 f"(one row per failed question, both systems).")
    L.append("")
    if j:
        L.append("## Judge calibration (judge vs human labels)\n")
        ci = j.get("cohens_kappa_bootstrap_95ci")
        ci_text = (f" (95% bootstrap CI [{ci[0]:.3f}, {ci[1]:.3f}])"
                   if ci else "")
        L.append(f"On {j['n']} human-labelled answers, the heuristic judge agreed with "
                 f"humans {j['agreement']:.1%} of the time: **Cohen's kappa = "
                 f"{j['cohens_kappa']:.3f}**{ci_text} (moderate agreement), precision "
                 f"{j['precision_correct']:.3f}, recall {j['recall_correct']:.3f}, "
                 f"confusion {j['confusion']}.")
        L.append("")
        L.append(f"Conclusion: at kappa ≈ {j['cohens_kappa']:.2f} this judge is useful as a cheap first pass "
                 "but **must not gate a release alone** — it is fooled by the right number "
                 "attached to the wrong symbol/side/metric, and it rejects correct answers "
                 "written in words or sensibly rounded. Execution accuracy against ground "
                 "truth remains the headline metric; the judge is a supplement with known, "
                 "measured limits.")
        patterns = j.get("disagreement_patterns")
        if patterns and patterns["total"]:
            counts = patterns["counts"]
            L.append("")
            L.append("### Disagreement patterns\n")
            L.append(f"The judge disagreed with humans on {patterns['total']} "
                     f"labelled answers. Classified by pattern — the false "
                     f"positives are the judge matching the right number to "
                     f"the wrong thing, the false negatives are right "
                     f"answers its verbatim number matching cannot see:\n")
            L.append("| Pattern | Shape | Count |")
            L.append("|---|---|---|")
            for pat, n in sorted(counts.items(),
                                 key=lambda kv: (-kv[1], kv[0])):
                L.append(f"| {pat} | {DISAGREEMENT_PATTERNS[pat]} | {n} |")
            L.append("")
            L.append("Per disagreement: " + ", ".join(
                f"{d['id']} ({d['pattern']})"
                for d in j["disagreements"]) + ".")
            L.append("")
            L.append("Reading: the pattern counts say where the judge's "
                     "matching is blind. Wrong-symbol / wrong-side / "
                     "wrong-metric false positives all come from matching "
                     "a bare number with no check on what the number "
                     "refers to — fixing the judge means checking the "
                     "referent, not the number. Wording and rounding "
                     "false negatives are the same lesson from the other "
                     "side: a correct answer need not repeat the gold "
                     "digits verbatim.")
        by_type = j.get("by_answer_type")
        if by_type:
            L.append("")
            L.append("### Calibration by answer type\n")
            L.append("Split by whether the gold answer states its headline "
                     "as digits (numeric) or as a name, symbol, status or "
                     "country with no digits at all (text):\n")
            L.append("| Answer type | n | Agreement | Cohen's kappa | "
                     "Precision | Recall |")
            L.append("|---|---|---|---|---|---|")
            for t in ("numeric", "text"):
                s = by_type[t]
                L.append(f"| {t} | {s['n']} | {s['agreement']:.1%} | "
                         f"{s['cohens_kappa']:.3f} | "
                         f"{s['precision_correct']:.3f} | "
                         f"{s['recall_correct']:.3f} |")
            L.append("")
            L.append("Reading: the judge matches digits only, so a text "
                     "gold answer can never earn a 'correct' verdict — "
                     "every correct text answer is a false negative by "
                     "construction, whatever the threshold. Text answers "
                     "need a different judge (a lookup, or a judge that "
                     "reads words), not a tuned number matcher. The text "
                     "split is small, so its kappa is a diagnostic of "
                     "that blind spot, not a precise estimate — more "
                     "text labels would sharpen it.")
        by_diff = j.get("by_difficulty")
        if by_diff:
            L.append("")
            L.append("### Calibration by question difficulty\n")
            L.append("Split by the difficulty of the gold question each "
                     "labelled answer mirrors (easy / medium / hard, as "
                     "in gold.jsonl):\n")
            L.append("| Difficulty | n | Agreement | Cohen's kappa | "
                     "Precision | Recall |")
            L.append("|---|---|---|---|---|---|")
            for d in ("easy", "medium", "hard"):
                s = by_diff[d]
                L.append(f"| {d} | {s['n']} | {s['agreement']:.1%} | "
                         f"{s['cohens_kappa']:.3f} | "
                         f"{s['precision_correct']:.3f} | "
                         f"{s['recall_correct']:.3f} |")
            L.append("")
            L.append("Reading: the split does not show the judge degrading "
                     "on hard questions — hard agreement (76.9%) is on par "
                     "with easy (74.3%), and hard kappa (0.530) is even a "
                     "touch above easy (0.486). The hard tier is where the "
                     "text blind spot lives: 2 of its 7 human-correct "
                     "answers are text answers the digit-matching judge "
                     "can never mark correct, which is what holds hard "
                     "recall at 0.667. The medium row is empty — no label "
                     "mirrors a medium (date-range) question yet — so it "
                     "says nothing about the judge and everything about "
                     "label coverage; adding medium labels is the way to "
                     "fill it. Like the answer-type split, the per-"
                     "difficulty kappas are diagnostics, not precise "
                     "estimates — no bootstrap CI is reported per tier.")
        by_cat = j.get("by_category")
        if by_cat:
            min_labels = j.get("by_category_min_labels", 5)
            L.append("")
            L.append("### Calibration by category\n")
            L.append("Split by the category of the gold question each "
                     "labelled answer mirrors. A category with fewer "
                     f"than {min_labels} labels is flagged ⚠ too few "
                     "labels: its agreement and kappa are shown for "
                     "audit, but one label can flip them, so they are "
                     "not interpretable as evidence about the judge in "
                     "that category. Categories with no labels do not "
                     "appear here — the label-coverage table below "
                     "lists those.\n")
            L.append("| Category | n | Agreement | Cohen's kappa | "
                     "Precision | Recall | Status |")
            L.append("|---|---|---|---|---|---|---|")
            for cat, s in by_cat.items():
                status = (f"⚠ too few labels (< {min_labels})"
                          if s.get("too_few_labels") else "✓")
                L.append(f"| {cat} | {s['n']} | {s['agreement']:.1%} | "
                         f"{s['cohens_kappa']:.3f} | "
                         f"{s['precision_correct']:.3f} | "
                         f"{s['recall_correct']:.3f} | {status} |")
            flagged = [cat for cat, s in by_cat.items()
                       if s.get("too_few_labels")]
            readable = [cat for cat in by_cat if cat not in flagged]
            L.append("")
            L.append(f"Reading: {len(flagged)} of {len(by_cat)} "
                     "categories with labels are flagged too few to "
                     "interpret — a kappa of 1.000 or 0.000 on fewer "
                     f"than {min_labels} labels is a small-sample "
                     "artefact, not a verdict on the judge there. "
                     + (f"Only {', '.join(readable)} reach"
                        f"{'es' if len(readable) == 1 else ''} the "
                        f"{min_labels}-label floor, and even those rows "
                        "are diagnostics, not precise estimates — no "
                        "bootstrap CI is reported per category. "
                        if readable else
                        f"No category reaches the {min_labels}-label "
                        "floor, so no per-category kappa here is "
                        "interpretable yet. ")
                     + "Growing the label set in the flagged "
                     "categories is what turns this table from an "
                     "audit trail into a measurement.")
    coverage = res.get("label_coverage")
    if coverage:
        L.append("## Human-label coverage by category\n")
        L.append("The judge is calibrated on the human labels, so a "
                 "category with no labels is a category the calibration "
                 "says nothing about: the kappa above is unmeasured "
                 "there, not good. Each label carries the category of "
                 "the gold question its gold answer mirrors, so this "
                 "table counts, per category, how many labels mirror "
                 "its questions. \"Labels per gold question\" is labels "
                 "divided by gold questions — a mirrored gold answer "
                 "usually carries two labels (one correct, one "
                 "incorrect candidate), so a fully labelled category "
                 "scores around 2.00 and a share above 1 is normal, "
                 "not an error. A category with no labels, or fewer "
                 "than " + str(coverage["thin_threshold"]) + ", is where "
                 "growing the label set should start.\n")
        L.append("| Category | Gold questions | Human labels | Labels per gold question | Status |")
        L.append("|---|---|---|---|---|")
        status_text = {"none": "⚠ no labels",
                       "thin": ("⚠ thin (< "
                                + str(coverage["thin_threshold"]) + ")"),
                       "covered": "✓"}
        for cat, v in coverage["categories"].items():
            L.append(f"| {cat} | {v['gold_questions']} | {v['label_count']} | "
                     f"{v['share']:.2f} | {status_text[v['status']]} |")
        L.append("")
        n_none = len(coverage["no_label_categories"])
        n_thin = len(coverage["thin_categories"])
        n_cats = len(coverage["categories"])
        L.append(f"Coverage: {n_cats - n_none - n_thin} of {n_cats} "
                 f"categories have at least {coverage['thin_threshold']} "
                 f"labels, {n_thin} thin, {n_none} with no labels — "
                 f"{coverage['total_labels']} labels for "
                 f"{coverage['total_gold_questions']} gold questions "
                 f"({coverage['overall_share']:.2f} per question).")
        if coverage["no_label_categories"]:
            parts = []
            for cat in coverage["no_label_categories"]:
                n = coverage["categories"][cat]["gold_questions"]
                parts.append(f"{cat} ({n} gold "
                             f"{'question' if n == 1 else 'questions'})")
            L.append("No labels at all: " + ", ".join(parts) + ".")
        if coverage["thin_categories"]:
            L.append("Thin: " + ", ".join(
                f"{c['category']} ({c['label_count']})"
                for c in coverage["thin_categories"]) + ".")
        L.append("")
    L.append("")
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--seed", type=int, default=None,
                    help="evaluate under a single DB seed (overrides the default two-seed run)")
    ap.add_argument("--seeds", type=int, nargs="+", default=None,
                    help="evaluate under each DB seed and report headline-metric stability "
                         "(default: 42 1234)")
    ap.add_argument("--category", nargs="+", default=None, metavar="CATEGORY",
                    help="run the eval on a subset of gold categories only, "
                         "for targeted iteration (e.g. --category "
                         "count_by_date_range avg_price_by_symbol); "
                         "unknown categories fail with the available list")
    ap.add_argument("--out-dir", default=os.path.join(ROOT, "results"))
    ap.add_argument("--failures-csv", default=None,
                    help="where to write the failures CSV (default: "
                         "<out-dir>/failures.csv)")
    ap.add_argument("--compare", nargs=2, metavar=("OLD", "NEW"),
                    help="diff two results.json files instead of running the eval")
    ap.add_argument("--compare-out", default=None,
                    help="also write the comparison report to this file")
    args = ap.parse_args()

    if args.compare:
        with open(args.compare[0]) as f:
            old = json.load(f)
        with open(args.compare[1]) as f:
            new = json.load(f)
        report = render_compare(compare_results(old, new))
        print(report, end="")
        if args.compare_out:
            with open(args.compare_out, "w") as f:
                f.write(report)
            print(f"wrote {args.compare_out}")
        return

    if args.seeds:
        seeds = args.seeds
    elif args.seed is not None:
        seeds = [args.seed]
    else:
        seeds = list(DEFAULT_SEEDS)
    res = run(runs=args.runs, seeds=seeds, categories=args.category)
    os.makedirs(args.out_dir, exist_ok=True)
    failures_path = args.failures_csv or os.path.join(args.out_dir, "failures.csv")
    failures_rel = os.path.relpath(failures_path, ROOT)
    with open(os.path.join(args.out_dir, "results.json"), "w") as f:
        json.dump(res, f, indent=2)
    with open(os.path.join(args.out_dir, "report.md"), "w") as f:
        f.write(render_report(res, failures_csv=failures_rel))
    gold = load_jsonl(os.path.join(ROOT, "data", "gold.jsonl"))
    n_failures = write_failures_csv(res, failures_path, gold=gold)
    print(f"wrote {failures_rel} ({n_failures} failures)")
    for name in ("system_a", "system_b"):
        s = res["systems"][name]
        lat = s["latency"]
        ci = lat["mean_bootstrap_95ci"]
        print(f"{name}: execution accuracy {s['execution_accuracy']:.1%} "
              f"({s['correct']}/{s['n']}), exact match {s['exact_match_rate']:.1%}, "
              f"pass-consistency {s['pass_consistency_mean']:.3f}, "
              f"latency mean {lat['mean_ms']:.2f} ms "
              f"(95% CI [{ci[0]:.2f}, {ci[1]:.2f}] ms) / "
              f"p95 {lat['p95_ms']:.2f} ms / p99 {lat['p99_ms']:.2f} ms / "
              f"max {lat['max_ms']:.2f} ms")
        outcome = lat.get("by_outcome")
        if outcome:
            correct, incorrect = outcome["correct"], outcome["incorrect"]
            print(f"{name} latency by outcome: correct "
                  f"n={correct['n']} mean {_ms_cell(correct['mean_ms'])} / "
                  f"median {_ms_cell(correct['median_ms'])}, incorrect "
                  f"n={incorrect['n']} mean {_ms_cell(incorrect['mean_ms'])} / "
                  f"median {_ms_cell(incorrect['median_ms'])} "
                  f"(mean diff incorrect-correct "
                  f"{_signed_ms_cell(outcome['incorrect_minus_correct_mean_ms'])})")
    mc = res["comparison"]["mcnemar"]
    print(f"McNemar: b={mc['b']} c={mc['c']} p={mc['p_value']:.4g}")
    pcm = res.get("per_category_mcnemar")
    if pcm:
        print(f"per-category McNemar (Holm-Bonferroni over "
              f"{pcm['category_count']} categories, "
              f"alpha={pcm['alpha']:g}): "
              f"{pcm['raw_significant_count']} significant raw, "
              f"{pcm['holm_significant_count']} after correction"
              + (f" ({', '.join(pcm['significant_holm_categories'])})"
                 if pcm["significant_holm_categories"] else ""))
    es = res["comparison"].get("effect_size")
    if es:
        odds = es["discordant_odds_ratio"]
        odds_text = (f"{odds:.2f}" if odds is not None else
                     "inf (c=0)" if es["b_only"] else "undefined")
        h_ci = es.get("cohens_h_bootstrap_95ci")
        h_ci_text = (f", paired bootstrap 95% CI "
                     f"[{h_ci[0]:+.3f}, {h_ci[1]:+.3f}]" if h_ci else "")
        print(f"Effect size: Cohen's h={es['cohens_h']:+.3f} "
              f"({es['cohens_h_magnitude']}{h_ci_text}), "
              f"discordant-pair odds ratio={odds_text}")
    sa = res["comparison"].get("system_agreement")
    if sa:
        kappa_text = (f"{sa['cohens_kappa']:.3f}"
                      if sa["cohens_kappa"] is not None else "undefined")
        constant_text = (
            f" (constant marginal: {', '.join(sa['constant_systems'])}"
            f" — kappa collapsed, read the both-wrong count)"
            if sa["constant_marginal"] else "")
        print(f"system agreement: raw {sa['agreement']:.1%} "
              f"({sa['both_correct']} both correct, "
              f"{sa['both_wrong']} both wrong), "
              f"Cohen's kappa={kappa_text}{constant_text}")
    strat = res.get("stratified_accuracy")
    if strat:
        print(f"stratified accuracy (equal-weight by difficulty): "
              f"system_a {strat['system_a_stratified_accuracy']:.1%}, "
              f"system_b {strat['system_b_stratified_accuracy']:.1%} "
              f"(B-A {strat['stratified_difference_b_minus_a']:+.1%})")
    cat_strat = res.get("category_stratified_accuracy")
    if cat_strat and cat_strat["category_count"]:
        ci = cat_strat["stratified_difference_bootstrap_95ci"]
        print(f"category-stratified accuracy (equal-weight over "
              f"{cat_strat['category_count']} categories): "
              f"system_a "
              f"{cat_strat['system_a']['category_stratified_accuracy']:.1%}, "
              f"system_b "
              f"{cat_strat['system_b']['category_stratified_accuracy']:.1%} "
              f"(B-A {cat_strat['stratified_difference_b_minus_a']:+.1%}, "
              f"paired bootstrap 95% CI [{ci[0]:+.3f}, {ci[1]:+.3f}])")
    worst = res.get("worst_group_accuracy")
    if worst:
        parts = []
        for name in ("system_a", "system_b"):
            s = worst["systems"][name]
            group = s["worst_group"]
            if group:
                parts.append(
                    f"{name} {group['kind']} {group['group']} "
                    f"{group['accuracy']:.1%} "
                    f"({group['correct']}/{group['n']}, "
                    f"{group['gap_below_headline']:.1%} below headline"
                    + (f", tied across {group['tie_count']} groups"
                       if group["tie_count"] > 1 else "")
                    + ")")
        if parts:
            print("worst-group accuracy: " + "; ".join(parts))
    sens = res.get("seed_sensitivity")
    if sens:
        for seed in sens["seeds"]:
            s = sens["per_seed"][str(seed)]
            print(f"seed {seed}: system_a {s['system_a_accuracy']:.1%} "
                  f"system_b {s['system_b_accuracy']:.1%} "
                  f"(B-A {s['accuracy_difference_b_minus_a']:+.1%})")
        sp = sens["spread"]
        print(f"seed sensitivity: max swing system_a {sp['system_a_accuracy']:.1%}, "
              f"system_b {sp['system_b_accuracy']:.1%}, "
              f"B-A {sp['accuracy_difference_b_minus_a']:.1%} — "
              f"{'stable' if sens['stable'] else 'SEED-SENSITIVE'}")
    stab = res.get("seed_failure_stability")
    if stab:
        for name in ("system_a", "system_b"):
            s = stab["systems"][name]
            print(f"seed failure stability {name}: "
                  f"{s['stable_failure_count']} stable, "
                  f"{s['seed_dependent_failure_count']} seed-dependent "
                  f"failures")
    shape = res.get("gold_answer_shape")
    if shape and shape["total_questions"]:
        print(f"gold answer shape: {shape['scalar_count']} of "
              f"{shape['total_questions']} gold answers are scalar "
              f"({shape['scalar_share']:.1%})"
              + (" — SCALAR-DOMINATED" if shape["scalar_dominated"]
                 else ""))
    by_shape = res.get("accuracy_by_gold_answer_shape")
    if by_shape and by_shape["total_questions"]:
        scalar = by_shape["shapes"]["scalar"]
        non_scalar = by_shape["non_scalar"]
        scalar_text = (
            f"scalar system_a {scalar['system_a_accuracy']:.1%} "
            f"({scalar['system_a_correct']}/{scalar['n']}), "
            f"system_b {scalar['system_b_accuracy']:.1%} "
            f"({scalar['system_b_correct']}/{scalar['n']})"
            if scalar["n"] else "no scalar gold answers")
        non_scalar_text = (
            f"non-scalar system_a "
            f"{non_scalar['system_a_accuracy']:.1%} "
            f"({non_scalar['system_a_correct']}/{non_scalar['n']}), "
            f"system_b {non_scalar['system_b_accuracy']:.1%} "
            f"({non_scalar['system_b_correct']}/{non_scalar['n']})"
            if non_scalar["n"] else
            "non-scalar unmeasured (0 non-scalar gold answers)")
        print(f"accuracy by gold answer shape: {scalar_text}; "
              f"{non_scalar_text}")
    per_construct = res.get("per_construct_accuracy")
    if per_construct and per_construct["total_questions"]:
        covered = [v for v in per_construct["constructs"].values()
                   if v["status"] == "covered"]
        weakest = (min(covered, key=lambda v: v["system_a_accuracy"])
                   if covered else None)
        print(f"per-construct accuracy: "
              f"{len(per_construct['absent_constructs'])} absent, "
              f"{len(per_construct['thin_constructs'])} thin"
              + (f"; weakest covered construct for system_a is "
                 f"{weakest['label']} at "
                 f"{weakest['system_a_accuracy']:.1%} "
                 f"({weakest['system_a_correct']}/{weakest['n']})"
                 if weakest else ""))
    schema_cov = res.get("gold_schema_coverage")
    if schema_cov and schema_cov["total_questions"]:
        print(f"gold schema coverage: "
              f"{schema_cov['covered_table_count']}/"
              f"{schema_cov['table_count']} tables and "
              f"{schema_cov['covered_column_count']}/"
              f"{schema_cov['column_count']} columns covered"
              + (f"; absent tables: "
                 f"{', '.join(schema_cov['absent_tables'])}"
                 if schema_cov["absent_tables"] else "")
              + f"; {len(schema_cov['absent_columns'])} absent "
              f"column(s)")
    cand_delta = res.get("candidate_complexity_delta")
    if cand_delta and cand_delta["total_questions"]:
        parts = []
        for name in ("system_a", "system_b"):
            block = cand_delta["systems"][name]
            parts.append(
                f"{name} mean Δ total "
                f"{_delta_cell(block['overall']['mean_delta_total'])} "
                f"(correct "
                f"{_delta_cell(block['correct']['mean_delta_total'])}, "
                f"incorrect "
                f"{_delta_cell(block['incorrect']['mean_delta_total'])}; "
                f"{block['overall']['over_built_count']} over-built, "
                f"{block['overall']['under_built_count']} under-built)")
        print("candidate-vs-gold complexity delta: " + "; ".join(parts))
    lengths = res.get("question_length_profile")
    if lengths and lengths["total_questions"]:
        overall = lengths["overall"]
        print(f"question length: mean {overall['mean_words']:.2f} "
              f"words (median {overall['median_words']:g}, range "
              f"{overall['min_words']}-{overall['max_words']}), "
              f"{lengths['outlier_count']} outlier-length "
              f"question(s) for their difficulty")
    degeneracy = res.get("gold_degeneracy_audit")
    if degeneracy:
        print(f"gold degeneracy audit: "
              f"{degeneracy['total_questions_with_any_degeneracy']} "
              f"question(s) degenerate under at least one seed "
              f"({degeneracy['always_degenerate_count']} under every "
              f"seed, {degeneracy['sometimes_degenerate_count']} under "
              f"some seeds only)")
    print(f"wrote {args.out_dir}/results.json, report.md and failures.csv")


if __name__ == "__main__":
    main()
