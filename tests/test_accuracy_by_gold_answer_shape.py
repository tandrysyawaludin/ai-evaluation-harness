"""Accuracy by gold answer shape: scalar vs single-row vs multi-row."""
import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from evalharness import run_eval
from evalharness.run_eval import (GOLD_ANSWER_SHAPES,
                                  build_accuracy_by_gold_answer_shape,
                                  build_gold_answer_shape,
                                  render_report, run)
from evalharness.stats import wilson_interval


def _conn():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE t (a INTEGER, b TEXT)")
    conn.executemany("INSERT INTO t VALUES (?, ?)",
                     [(1, "x"), (2, "y"), (3, "z")])
    return conn


def _profile():
    # q1-q3 scalar, q4 single-row, q5-q6 multi-row, q7 empty.
    sqls = ["SELECT COUNT(*) FROM t",
            "SELECT SUM(a) FROM t",
            "SELECT MAX(a) FROM t",
            "SELECT a, b FROM t WHERE a = 1",
            "SELECT a, b FROM t",
            "SELECT a FROM t",
            "SELECT a, b FROM t WHERE a > 99"]
    gold = [{"id": f"q{i}", "category": "cat", "difficulty": "easy",
             "gold_sql": sql} for i, sql in enumerate(sqls, 1)]
    return build_gold_answer_shape(_conn(), gold, seed=42)


def _records(correct_ids, n=7):
    return [{"id": f"q{i}", "execution_correct": f"q{i}" in correct_ids}
            for i in range(1, n + 1)]


class TestBuildAccuracyByGoldAnswerShape(unittest.TestCase):
    def setUp(self):
        self.profile = _profile()
        # A: 2 of 3 scalars, misses the single-row, 1 of 2 multi-row,
        # gets the empty one. B: everything except one multi-row.
        self.records_a = _records({"q1", "q2", "q5", "q7"})
        self.records_b = _records({"q1", "q2", "q3", "q4", "q5", "q7"})
        self.out = build_accuracy_by_gold_answer_shape(
            self.profile, self.records_a, self.records_b)

    def test_accuracy_per_shape_partitions_gold_set(self):
        s = self.out["shapes"]
        self.assertEqual(list(s), list(GOLD_ANSWER_SHAPES))
        # Shapes partition: counts sum to the gold-set size, unlike
        # the overlapping per-construct rows.
        self.assertEqual(sum(v["n"] for v in s.values()), 7)
        self.assertEqual(self.out["total_questions"], 7)
        self.assertEqual(self.out["db_seed"], 42)
        scalar = s["scalar"]
        self.assertEqual((scalar["n"], scalar["system_a_correct"],
                          scalar["system_b_correct"]), (3, 2, 3))
        self.assertAlmostEqual(scalar["system_a_accuracy"], 2 / 3)
        self.assertAlmostEqual(scalar["difference_b_minus_a"], 1 / 3)
        self.assertAlmostEqual(scalar["share"], 3 / 7)
        # The gap lives in returning a wide row: A misses it, B not.
        single = s["single_row"]
        self.assertEqual((single["n"], single["system_a_correct"]), (1, 0))
        self.assertAlmostEqual(single["difference_b_minus_a"], 1.0)
        multi = s["multi_row"]
        self.assertEqual((multi["n"], multi["system_a_correct"],
                          multi["system_b_correct"]), (2, 1, 1))
        self.assertAlmostEqual(multi["difference_b_minus_a"], 0.0)
        self.assertAlmostEqual(s["empty"]["system_a_accuracy"], 1.0)
        self.assertFalse(self.out["only_scalar_measured"])

    def test_non_scalar_aggregate(self):
        ns = self.out["non_scalar"]
        self.assertEqual((ns["n"], ns["system_a_correct"],
                          ns["system_b_correct"]), (4, 2, 3))
        self.assertAlmostEqual(ns["system_a_accuracy"], 0.5)
        self.assertAlmostEqual(ns["difference_b_minus_a"], 0.25)
        self.assertEqual(ns["status"], "covered")

    def test_wilson_intervals_match_counts(self):
        scalar = self.out["shapes"]["scalar"]
        self.assertEqual(scalar["system_a_wilson_95ci"],
                         wilson_interval(2, 3))
        self.assertEqual(scalar["system_b_wilson_95ci"],
                         wilson_interval(3, 3))

    def test_thin_and_covered_statuses(self):
        s = self.out["shapes"]
        self.assertEqual(s["scalar"]["status"], "covered")
        self.assertEqual(s["single_row"]["status"], "thin")
        self.assertEqual(s["multi_row"]["status"], "thin")
        self.assertIn({"shape": "multi_row", "count": 2},
                      self.out["thin_shapes"])
        self.assertEqual(self.out["absent_shapes"], [])
        out = build_accuracy_by_gold_answer_shape(
            self.profile, self.records_a, self.records_b,
            thin_threshold=2)
        self.assertEqual(out["shapes"]["multi_row"]["status"], "covered")
        self.assertEqual(out["shapes"]["single_row"]["status"], "thin")

    def test_absent_shapes_have_no_accuracy(self):
        profile = build_gold_answer_shape(
            _conn(),
            [{"id": "q1", "category": "cat", "difficulty": "easy",
              "gold_sql": "SELECT COUNT(*) FROM t"}])
        out = build_accuracy_by_gold_answer_shape(
            profile, _records({"q1"}, n=1), _records(set(), n=1))
        multi = out["shapes"]["multi_row"]
        self.assertEqual(multi["n"], 0)
        self.assertEqual(multi["status"], "absent")
        self.assertIsNone(multi["system_a_accuracy"])
        self.assertIsNone(multi["system_b_wilson_95ci"])
        self.assertIsNone(multi["difference_b_minus_a"])
        self.assertEqual(out["absent_shapes"],
                         ["empty", "single_row", "multi_row"])
        self.assertEqual(out["non_scalar"]["n"], 0)
        self.assertIsNone(out["non_scalar"]["system_a_accuracy"])
        self.assertTrue(out["only_scalar_measured"])
        # Strict JSON: None, never NaN.
        json.dumps(out, allow_nan=False)

    def test_empty_input(self):
        profile = build_gold_answer_shape(_conn(), [])
        out = build_accuracy_by_gold_answer_shape(profile, [], [])
        self.assertEqual(out["total_questions"], 0)
        self.assertTrue(all(v["status"] == "absent"
                            for v in out["shapes"].values()))
        self.assertFalse(out["only_scalar_measured"])

    def test_misaligned_records_and_unknown_shape_raise(self):
        with self.assertRaises(ValueError):
            build_accuracy_by_gold_answer_shape(
                self.profile, self.records_a[:-1], self.records_b)
        swapped = [self.records_b[1], self.records_b[0]] \
            + self.records_b[2:]
        with self.assertRaises(ValueError):
            build_accuracy_by_gold_answer_shape(
                self.profile, self.records_a, swapped)
        bad = json.loads(json.dumps(self.profile))
        bad["questions"][0]["shape"] = "cube"
        with self.assertRaises(ValueError):
            build_accuracy_by_gold_answer_shape(
                bad, self.records_a, self.records_b)


class TestRunAccuracyByGoldAnswerShape(unittest.TestCase):
    def test_run_matches_shape_profile_and_headline(self):
        res = run(runs=1, seed=42)
        out = res["accuracy_by_gold_answer_shape"]
        profile = res["gold_answer_shape"]
        self.assertEqual(out["total_questions"], res["gold_size"])
        self.assertEqual(out["db_seed"], 42)
        for shape, v in out["shapes"].items():
            self.assertEqual(v["n"], profile["shape_counts"][shape],
                             shape)
        # The real gold set is all scalar, so the scalar row is the
        # headline itself (A 29/65, B 65/65) and every other shape
        # is unmeasured rather than 0%.
        scalar = out["shapes"]["scalar"]
        self.assertEqual((scalar["n"], scalar["system_a_correct"],
                          scalar["system_b_correct"]), (65, 29, 65))
        self.assertAlmostEqual(
            scalar["system_a_accuracy"],
            res["systems"]["system_a"]["execution_accuracy"])
        for shape in ("empty", "single_row", "multi_row"):
            self.assertIsNone(out["shapes"][shape]["system_a_accuracy"])
        self.assertEqual(out["absent_shapes"],
                         ["empty", "single_row", "multi_row"])
        self.assertTrue(out["only_scalar_measured"])
        self.assertEqual(out["non_scalar"]["n"], 0)

    def test_report_renders_section_after_shape_profile(self):
        report = render_report(run(runs=1, seed=42))
        self.assertIn("## Accuracy by gold answer shape", report)
        self.assertIn("| Scalar | 65 | 100.0% | 44.6% (29/65) |",
                      report)
        self.assertIn("| Multi-row | 0 | 0.0% | — | — | — | — | — "
                      "| absent ⚠ |", report)
        self.assertIn("only scalar accuracy is measured", report)
        self.assertIn("Absent — no accuracy exists to report: "
                      "Empty, Single-row, Multi-row.", report)
        self.assertLess(report.index("## Gold answer-shape profile"),
                        report.index("## Accuracy by gold answer shape"))
        self.assertLess(report.index("## Accuracy by gold answer shape"),
                        report.index("## Question-length profile"))

    def test_report_without_block_omits_section(self):
        # Results files written before this feature have no block.
        res = run(runs=1, seed=42)
        del res["accuracy_by_gold_answer_shape"]
        report = render_report(res)
        self.assertNotIn("## Accuracy by gold answer shape", report)
        self.assertIn("## Gold answer-shape profile", report)

    def test_cli_writes_block_to_results_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            argv = ["run_eval", "--runs", "1", "--seed", "42",
                    "--out-dir", tmp]
            with mock.patch.object(sys, "argv", argv):
                stdout = io.StringIO()
                with redirect_stdout(stdout):
                    run_eval.main()
            with open(os.path.join(tmp, "results.json")) as f:
                out = json.load(f)["accuracy_by_gold_answer_shape"]
            self.assertTrue(out["only_scalar_measured"])
            self.assertIsNone(
                out["shapes"]["multi_row"]["system_a_accuracy"])
            with open(os.path.join(tmp, "report.md")) as f:
                self.assertIn("## Accuracy by gold answer shape",
                              f.read())
            self.assertIn("accuracy by gold answer shape:",
                          stdout.getvalue())
            self.assertIn("non-scalar unmeasured", stdout.getvalue())


if __name__ == "__main__":
    unittest.main()
