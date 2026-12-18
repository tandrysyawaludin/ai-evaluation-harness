"""Per-construct accuracy: accuracy on questions using each construct."""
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
from evalharness.run_eval import (SQL_CONSTRUCTS,
                                  build_per_construct_accuracy,
                                  render_report, run)
from evalharness.stats import wilson_interval


def _gold(sql_by_id):
    return [{"id": qid, "category": "cat", "difficulty": "easy",
             "question": "q?", "gold_sql": sql}
            for qid, sql in sql_by_id]


def _records(ids, correct_ids):
    return [{"id": qid, "execution_correct": qid in correct_ids}
            for qid in ids]


class TestBuildPerConstructAccuracy(unittest.TestCase):
    def setUp(self):
        # q1: aggregate + WHERE; q2: aggregate + WHERE + JOIN;
        # q3: aggregate + JOIN + GROUP BY; q4: aggregate only.
        self.gold = _gold([
            ("q1", "SELECT COUNT(*) FROM orders WHERE side = 'BUY'"),
            ("q2", "SELECT SUM(o.qty) FROM orders o "
                   "JOIN accounts a ON a.id = o.account_id "
                   "WHERE a.country = 'JP'"),
            ("q3", "SELECT a.country, COUNT(*) FROM orders o "
                   "JOIN accounts a ON a.id = o.account_id "
                   "GROUP BY a.country"),
            ("q4", "SELECT AVG(price) FROM orders"),
        ])
        ids = [g["id"] for g in self.gold]
        self.records_a = _records(ids, {"q1", "q4"})
        self.records_b = _records(ids, {"q1", "q2", "q3", "q4"})
        self.out = build_per_construct_accuracy(
            self.gold, self.records_a, self.records_b)

    def test_accuracy_on_overlapping_subsets(self):
        c = self.out["constructs"]
        # Every question aggregates: the headline numbers themselves.
        agg = c["aggregate_function"]
        self.assertEqual((agg["n"], agg["system_a_correct"],
                          agg["system_b_correct"]), (4, 2, 4))
        self.assertAlmostEqual(agg["system_a_accuracy"], 0.5)
        self.assertAlmostEqual(agg["system_b_accuracy"], 1.0)
        self.assertAlmostEqual(agg["difference_b_minus_a"], 0.5)
        # JOIN questions are q2 + q3, both wrong for A: the gain
        # lives in joins.
        join = c["join"]
        self.assertEqual((join["n"], join["system_a_correct"]), (2, 0))
        self.assertAlmostEqual(join["system_a_accuracy"], 0.0)
        self.assertAlmostEqual(join["difference_b_minus_a"], 1.0)
        # WHERE questions are q1 + q2: A gets one of two.
        where = c["where_clause"]
        self.assertEqual((where["n"], where["system_a_correct"]), (2, 1))
        # Overlap: construct counts sum past the gold-set size.
        self.assertGreater(sum(v["n"] for v in c.values()), 4)
        self.assertEqual(self.out["total_questions"], 4)

    def test_wilson_intervals_match_counts(self):
        join = self.out["constructs"]["join"]
        self.assertEqual(join["system_a_wilson_95ci"],
                         wilson_interval(0, 2))
        self.assertEqual(join["system_b_wilson_95ci"],
                         wilson_interval(2, 2))

    def test_absent_constructs_have_no_accuracy(self):
        having = self.out["constructs"]["having"]
        self.assertEqual(having["n"], 0)
        self.assertEqual(having["status"], "absent")
        self.assertIsNone(having["system_a_accuracy"])
        self.assertIsNone(having["system_b_accuracy"])
        self.assertIsNone(having["system_a_wilson_95ci"])
        self.assertIsNone(having["difference_b_minus_a"])
        self.assertIn("having", self.out["absent_constructs"])
        # Strict JSON: None, never NaN.
        json.dumps(self.out, allow_nan=False)

    def test_thin_and_covered_statuses(self):
        c = self.out["constructs"]
        # n=2 and n=1 are thin at the default threshold of 3;
        # the aggregate row (n=4) is covered.
        self.assertEqual(c["join"]["status"], "thin")
        self.assertEqual(c["group_by"]["status"], "thin")
        self.assertEqual(c["aggregate_function"]["status"], "covered")
        self.assertIn({"construct": "join", "count": 2},
                      self.out["thin_constructs"])
        # A lower threshold reclassifies without touching counts.
        out = build_per_construct_accuracy(
            self.gold, self.records_a, self.records_b, thin_threshold=2)
        self.assertEqual(out["constructs"]["join"]["status"], "covered")
        self.assertEqual(out["constructs"]["group_by"]["status"], "thin")

    def test_defined_construct_order(self):
        self.assertEqual(list(self.out["constructs"]),
                         [key for key, _label, _p in SQL_CONSTRUCTS])
        self.assertEqual(self.out["construct_count"], len(SQL_CONSTRUCTS))

    def test_empty_gold_set(self):
        out = build_per_construct_accuracy([], [], [])
        self.assertEqual(out["total_questions"], 0)
        self.assertTrue(all(v["status"] == "absent"
                            for v in out["constructs"].values()))
        self.assertEqual(len(out["absent_constructs"]),
                         len(SQL_CONSTRUCTS))

    def test_misaligned_records_raise(self):
        with self.assertRaises(ValueError):
            build_per_construct_accuracy(
                self.gold, self.records_a[:-1], self.records_b)
        swapped = [self.records_b[1], self.records_b[0]] + self.records_b[2:]
        with self.assertRaises(ValueError):
            build_per_construct_accuracy(
                self.gold, self.records_a, swapped)


class TestRunPerConstructAccuracy(unittest.TestCase):
    def test_run_matches_coverage_counts_and_headline(self):
        res = run(runs=1, seed=42)
        out = res["per_construct_accuracy"]
        coverage = res["gold_construct_coverage"]["constructs"]
        self.assertEqual(out["total_questions"], res["gold_size"])
        for key, v in out["constructs"].items():
            self.assertEqual(v["n"], coverage[key]["count"], key)
            self.assertEqual(v["status"], coverage[key]["status"], key)
        # Every gold question aggregates, so that row is the headline:
        # A 29/65, B 65/65.
        agg = out["constructs"]["aggregate_function"]
        self.assertEqual((agg["n"], agg["system_a_correct"],
                          agg["system_b_correct"]), (65, 29, 65))
        # JOIN is carried by 6 questions; B is perfect overall, so
        # its per-construct accuracy is 100% wherever n > 0.
        self.assertEqual(out["constructs"]["join"]["n"], 6)
        for v in out["constructs"].values():
            if v["n"]:
                self.assertAlmostEqual(v["system_b_accuracy"], 1.0)
        # HAVING is absent from this gold set: unmeasured, not 0%.
        self.assertIsNone(
            out["constructs"]["having"]["system_a_accuracy"])
        self.assertIn("having", out["absent_constructs"])
        self.assertIn({"construct": "distinct", "count": 2},
                      out["thin_constructs"])

    def test_report_renders_table_after_coverage(self):
        report = render_report(run(runs=1, seed=42))
        self.assertIn("## Per-construct accuracy", report)
        self.assertIn("| JOIN | 6 |", report)
        self.assertIn("| HAVING | 0 | — | — | — | — | — | absent ⚠ |",
                      report)
        self.assertIn("Absent — no accuracy exists to report:", report)
        self.assertLess(report.index("## Gold SQL construct coverage"),
                        report.index("## Per-construct accuracy"))
        self.assertLess(report.index("## Per-construct accuracy"),
                        report.index("## Gold answer-shape profile"))

    def test_report_without_per_construct_omits_section(self):
        # Results files written before this feature have no block.
        res = run(runs=1, seed=42)
        del res["per_construct_accuracy"]
        report = render_report(res)
        self.assertNotIn("## Per-construct accuracy", report)
        self.assertIn("## Gold SQL construct coverage", report)

    def test_cli_writes_per_construct_to_results_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            argv = ["run_eval", "--runs", "1", "--seed", "42",
                    "--out-dir", tmp]
            with mock.patch.object(sys, "argv", argv):
                stdout = io.StringIO()
                with redirect_stdout(stdout):
                    run_eval.main()
            with open(os.path.join(tmp, "results.json")) as f:
                res = json.load(f)
            out = res["per_construct_accuracy"]
            self.assertEqual(out["constructs"]["join"]["n"], 6)
            self.assertIsNone(
                out["constructs"]["having"]["system_a_accuracy"])
            with open(os.path.join(tmp, "report.md")) as f:
                self.assertIn("## Per-construct accuracy", f.read())
            self.assertIn("per-construct accuracy:", stdout.getvalue())


if __name__ == "__main__":
    unittest.main()
