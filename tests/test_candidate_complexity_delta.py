"""Candidate-vs-gold SQL complexity delta, split by outcome."""
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from evalharness import run_eval
from evalharness.run_eval import (build_candidate_complexity_delta,
                                  render_report, run)


def _gold(qid, sql, category="count_total", difficulty="easy"):
    return {"id": qid, "question": f"Q {qid}", "gold_sql": sql,
            "category": category, "difficulty": difficulty}


def _record(qid, sql, correct):
    return {"id": qid, "candidate_sql": sql,
            "execution_correct": correct}


# Gold profiles: q1 (0 joins, 1 filter, 1 agg), q2 (1, 1, 1),
# q3 (0, 0, 1), q4 (1, 2, 1).
GOLD = [
    _gold("q1", "SELECT COUNT(*) FROM orders WHERE side = 'BUY'",
          category="count_by_side"),
    _gold("q2", "SELECT COUNT(*) FROM orders o JOIN accounts a "
                "ON o.account_id = a.account_id "
                "WHERE a.account_type = 'MARGIN'",
          category="count_by_account", difficulty="hard"),
    _gold("q3", "SELECT COUNT(*) FROM orders"),
    _gold("q4", "SELECT SUM(quantity) FROM orders o JOIN accounts a "
                "ON o.account_id = a.account_id "
                "WHERE side = 'BUY' AND symbol = 'AAPL'",
          category="sum_by_side", difficulty="medium"),
]

# system_a: exact on q1 (correct), over-built on q2 (+1 join,
# +1 filter, incorrect) and q3 (+1 filter, +1 aggregate, correct
# anyway), matched total but swapped profile on q4 (-1 join,
# +1 filter, incorrect).
RECORDS_A = [
    _record("q1", GOLD[0]["gold_sql"], True),
    _record("q2", "SELECT COUNT(*) FROM orders o JOIN accounts a "
                  "ON o.account_id = a.account_id "
                  "JOIN clients cl ON a.client_id = cl.client_id "
                  "WHERE a.account_type = 'MARGIN' "
                  "AND cl.country = 'Japan'", False),
    _record("q3", "SELECT COUNT(*), SUM(quantity) FROM orders "
                  "WHERE side = 'BUY'", True),
    _record("q4", "SELECT SUM(quantity) FROM orders "
                  "WHERE side = 'BUY' AND symbol = 'AAPL' "
                  "AND status = 'FILLED'", False),
]

# system_b: under-built on q1 (-1 filter, incorrect), exact on q2
# and q4 (correct), no SQL at all on q3 (incorrect).
RECORDS_B = [
    _record("q1", "SELECT COUNT(*) FROM orders", False),
    _record("q2", GOLD[1]["gold_sql"], True),
    _record("q3", "", False),
    _record("q4", GOLD[3]["gold_sql"], True),
]


class TestBuildCandidateComplexityDelta(unittest.TestCase):
    def setUp(self):
        self.delta = build_candidate_complexity_delta(
            GOLD, RECORDS_A, RECORDS_B)

    def test_per_question_rows(self):
        a = self.delta["systems"]["system_a"]["questions"]
        self.assertEqual([q["classification"] for q in a],
                         ["matched_total", "over_built", "over_built",
                          "matched_total"])
        self.assertEqual([q["profile_match"] for q in a],
                         [True, False, False, False])
        self.assertEqual(a[1]["delta"], {"joins": 1, "filters": 1,
                                         "aggregates": 0, "total": 2})
        # q4 nets to zero by swapping a join for a filter: matched
        # total, but not an exact profile match.
        self.assertEqual(a[3]["delta"], {"joins": -1, "filters": 1,
                                         "aggregates": 0, "total": 0})
        b = self.delta["systems"]["system_b"]["questions"]
        self.assertEqual(b[0]["delta"], {"joins": 0, "filters": -1,
                                         "aggregates": 0, "total": -1})
        self.assertEqual(b[2]["classification"], "no_sql")
        self.assertIsNone(b[2]["delta"])
        self.assertFalse(b[2]["has_sql"])

    def test_system_a_summaries_by_outcome(self):
        a = self.delta["systems"]["system_a"]
        overall = a["overall"]
        self.assertEqual((overall["n"], overall["n_with_sql"],
                          overall["n_no_sql"]), (4, 4, 0))
        self.assertAlmostEqual(overall["mean_delta_joins"], 0.0)
        self.assertAlmostEqual(overall["mean_delta_filters"], 0.75)
        self.assertAlmostEqual(overall["mean_delta_aggregates"], 0.25)
        self.assertAlmostEqual(overall["mean_delta_total"], 1.0)
        self.assertAlmostEqual(overall["mean_abs_delta_total"], 1.0)
        self.assertEqual((overall["over_built_count"],
                          overall["under_built_count"],
                          overall["matched_total_count"],
                          overall["profile_match_count"]), (2, 0, 2, 1))
        self.assertAlmostEqual(overall["over_built_share"], 0.5)
        # Correct answers are still over-built on average (q3);
        # incorrect ones less so, because q4 swaps parts.
        self.assertAlmostEqual(a["correct"]["mean_delta_total"], 1.0)
        self.assertAlmostEqual(a["incorrect"]["mean_delta_total"], 1.0)
        self.assertAlmostEqual(
            a["incorrect_minus_correct_mean_delta_total"], 0.0)
        self.assertAlmostEqual(
            a["incorrect_minus_correct_mean_abs_delta_total"], 0.0)

    def test_no_sql_excluded_from_means_but_counted(self):
        b = self.delta["systems"]["system_b"]
        overall = b["overall"]
        self.assertEqual((overall["n"], overall["n_with_sql"],
                          overall["n_no_sql"]), (4, 3, 1))
        # Only q1 (-1), q2 (0) and q4 (0) carry SQL.
        self.assertAlmostEqual(overall["mean_delta_total"], -1 / 3)
        self.assertAlmostEqual(overall["under_built_share"], 1 / 3)
        incorrect = b["incorrect"]
        self.assertEqual((incorrect["n"], incorrect["n_with_sql"],
                          incorrect["n_no_sql"]), (2, 1, 1))
        self.assertAlmostEqual(incorrect["mean_delta_total"], -1.0)
        self.assertAlmostEqual(b["correct"]["mean_delta_total"], 0.0)
        self.assertAlmostEqual(
            b["incorrect_minus_correct_mean_delta_total"], -1.0)
        self.assertAlmostEqual(
            b["incorrect_minus_correct_mean_abs_delta_total"], 1.0)

    def test_most_over_and_under_built(self):
        a = self.delta["systems"]["system_a"]
        # Both over-built rows tie at +2; ties break by id.
        self.assertEqual([q["id"] for q in a["most_over_built"]],
                         ["q2", "q3"])
        self.assertEqual(a["most_under_built"], [])
        b = self.delta["systems"]["system_b"]
        self.assertEqual([q["id"] for q in b["most_under_built"]],
                         ["q1"])
        self.assertEqual(b["most_over_built"], [])

    def test_outcome_with_no_sql_reports_none_not_zero(self):
        records = [_record(g["id"], "", False) for g in GOLD]
        delta = build_candidate_complexity_delta(GOLD, records, records)
        a = delta["systems"]["system_a"]
        self.assertIsNone(a["overall"]["mean_delta_total"])
        self.assertIsNone(a["overall"]["over_built_share"])
        self.assertIsNone(
            a["incorrect_minus_correct_mean_delta_total"])
        self.assertEqual(a["overall"]["n_no_sql"], 4)

    def test_empty_input(self):
        delta = build_candidate_complexity_delta([], [], [])
        self.assertEqual(delta["total_questions"], 0)
        for block in delta["systems"].values():
            self.assertEqual(block["overall"]["n"], 0)
            self.assertIsNone(block["overall"]["mean_delta_total"])
            self.assertEqual(block["questions"], [])

    def test_misaligned_records_raise(self):
        bad = [dict(r) for r in RECORDS_A]
        bad[0]["id"] = "q999"
        with self.assertRaises(ValueError):
            build_candidate_complexity_delta(GOLD, bad, RECORDS_B)
        with self.assertRaises(ValueError):
            build_candidate_complexity_delta(GOLD, RECORDS_A[:3],
                                             RECORDS_B)


class TestRunCandidateComplexityDelta(unittest.TestCase):
    def test_real_run_values(self):
        # system_a's failures are under-built (dropped joins and
        # filters); its correct answers match the gold profile
        # exactly. system_b matches gold on every question, so it
        # has no incorrect outcome to compare.
        res = run(runs=1, seed=42)
        delta = res["candidate_complexity_delta"]
        self.assertEqual(delta["total_questions"], res["gold_size"])
        a = delta["systems"]["system_a"]
        self.assertEqual(len(a["questions"]), res["gold_size"])
        self.assertEqual(a["overall"]["under_built_count"], 31)
        self.assertEqual(a["overall"]["over_built_count"], 0)
        self.assertAlmostEqual(a["correct"]["mean_delta_total"], 0.0)
        self.assertAlmostEqual(a["incorrect"]["mean_delta_total"],
                               -43 / 36)
        self.assertAlmostEqual(
            a["incorrect_minus_correct_mean_delta_total"], -43 / 36)
        self.assertEqual([q["id"] for q in a["most_under_built"]],
                         ["q010", "q011", "q012", "q013", "q051"])
        self.assertTrue(all(q["delta"]["total"] == -3
                            for q in a["most_under_built"]))
        b = delta["systems"]["system_b"]
        self.assertAlmostEqual(b["overall"]["mean_delta_total"], 0.0)
        self.assertEqual(b["overall"]["profile_match_count"],
                         res["gold_size"])
        self.assertEqual(b["incorrect"]["n"], 0)
        self.assertIsNone(b["incorrect"]["mean_delta_total"])
        self.assertIsNone(
            b["incorrect_minus_correct_mean_delta_total"])

    def test_report_renders_delta_section(self):
        res = run(runs=1, seed=42)
        report = render_report(res)
        self.assertIn("## Candidate-vs-gold SQL complexity delta",
                      report)
        self.assertIn("| system_a | incorrect | 36 | 36 | -0.33 | "
                      "-0.86 | +0.00 | -1.19 | 1.19 | 0 | 31 | 5 | 5 |",
                      report)
        self.assertIn("| system_b | incorrect | 0 | 0 | — | — | — | "
                      "— | — | 0 | 0 | 0 | 0 |", report)
        self.assertIn("failures are under-built relative to correct "
                      "answers", report)
        self.assertIn("system_a most under-built: q010 "
                      "(count_by_country, Δ total -3, incorrect)",
                      report)
        self.assertIn("system_b: no correct-vs-incorrect delta "
                      "comparison", report)

    def test_report_without_delta_data_omits_section(self):
        res = run(runs=1, seed=42)
        del res["candidate_complexity_delta"]
        self.assertNotIn("## Candidate-vs-gold SQL complexity delta",
                         render_report(res))

    def test_cli_writes_delta_to_results_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            argv = ["run_eval", "--runs", "1", "--seed", "42",
                    "--out-dir", tmp]
            with mock.patch.object(sys, "argv", argv):
                out = io.StringIO()
                with redirect_stdout(out):
                    run_eval.main()
            self.assertIn("candidate-vs-gold complexity delta: "
                          "system_a mean Δ total -0.66",
                          out.getvalue())
            with open(os.path.join(tmp, "results.json")) as f:
                res = json.load(f)
            delta = res["candidate_complexity_delta"]
            self.assertEqual(delta["total_questions"], 65)
            self.assertEqual(
                delta["systems"]["system_a"]["overall"]
                ["under_built_count"], 31)
            with open(os.path.join(tmp, "report.md")) as f:
                self.assertIn(
                    "## Candidate-vs-gold SQL complexity delta",
                    f.read())


if __name__ == "__main__":
    unittest.main()
