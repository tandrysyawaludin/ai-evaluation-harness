"""Numeric near-miss profile for wrong scalar numeric answers.

Execution accuracy is binary; this profile says whether the wrong
numbers were close, far off, sign-flipped, or measured against a zero
gold answer — and counts the failures it cannot describe instead of
dropping them silently.
"""
import copy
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
from evalharness.run_eval import (build_numeric_near_misses, render_report,
                                  run)


def _rec(qid, gold_sql, candidate_sql, correct=False):
    return {
        "id": qid,
        "category": "counts",
        "difficulty": "easy",
        "gold_sql": gold_sql,
        "candidate_sql": candidate_sql,
        "execution_correct": correct,
        "error": None if correct else "wrong_result",
    }


class TestBuildNumericNearMisses(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")

    def tearDown(self):
        self.conn.close()

    def test_buckets_exclusions_and_median(self):
        records_a = [
            _rec("q001", "SELECT 100", "SELECT 101"),
            _rec("q002", "SELECT 100", "SELECT 105"),
            _rec("q003", "SELECT 100", "SELECT 125"),
            _rec("q004", "SELECT 100", "SELECT 200"),
            _rec("q005", "SELECT 100", "SELECT -90"),
            _rec("q006", "SELECT 0", "SELECT 3"),
            _rec("q007", "SELECT 100", "SELECT 100", correct=True),
            _rec("q008", "SELECT 100", "SELECT 'text'"),
            _rec("q009", "SELECT 100",
                 "SELECT 1 UNION ALL SELECT 2"),
            _rec("q010", "SELECT 100", "SELECT * FROM missing_table"),
            _rec("q011", "SELECT 'text'", "SELECT 1"),
        ]
        records_b = [
            _rec(r["id"], r["gold_sql"],
                 "SELECT 104" if r["id"] == "q001"
                 else r["candidate_sql"],
                 correct=r["id"] != "q001")
            for r in records_a
        ]

        profile = build_numeric_near_misses(
            self.conn, records_a, records_b)
        self.assertEqual(
            profile["buckets"],
            ["within_1pct", "within_5pct", "within_25pct", "over_25pct",
             "sign_flip", "zero_gold"])

        a = profile["systems"]["system_a"]
        self.assertEqual(a["total_wrong"], 10)
        self.assertEqual(a["eligible_wrong"], 6)
        self.assertEqual(a["excluded_wrong"], 4)
        self.assertEqual(a["excluded_reasons"], {
            "candidate_execution_error": 1,
            "gold_not_scalar_numeric": 1,
            "candidate_not_scalar_numeric": 2,
        })
        self.assertEqual(a["bucket_counts"], {
            "within_1pct": 1,
            "within_5pct": 1,
            "within_25pct": 1,
            "over_25pct": 1,
            "sign_flip": 1,
            "zero_gold": 1,
        })
        for share in a["bucket_shares"].values():
            self.assertAlmostEqual(share, 1 / 6)
        self.assertEqual(a["near_miss_count"], 2)
        self.assertAlmostEqual(a["near_miss_share"], 1 / 3)
        self.assertEqual(a["near_miss_ids"], ["q001", "q002"])
        # Relative errors are .01, .05, .25, 1.0 and 1.9; the zero-gold
        # row has no relative error and stays out of the median.
        self.assertAlmostEqual(a["median_relative_error"], 0.25)
        zero_row = next(r for r in a["rows"] if r["id"] == "q006")
        self.assertEqual(zero_row["bucket"], "zero_gold")
        self.assertIsNone(zero_row["relative_error"])

        b = profile["systems"]["system_b"]
        self.assertEqual(b["total_wrong"], 1)
        self.assertEqual(b["eligible_wrong"], 1)
        self.assertEqual(b["bucket_counts"]["within_5pct"], 1)
        self.assertAlmostEqual(b["median_relative_error"], 0.04)

    def test_thresholds_and_negative_gold_answers(self):
        records = [
            _rec("q001", "SELECT 100", "SELECT 101"),
            _rec("q002", "SELECT 100", "SELECT 106"),
            _rec("q003", "SELECT 100", "SELECT 126"),
            _rec("q004", "SELECT -100", "SELECT -101"),
            _rec("q005", "SELECT -100", "SELECT 1"),
            _rec("q006", "SELECT 0", "SELECT -1"),
        ]
        profile = build_numeric_near_misses(self.conn, records, records)
        rows = profile["systems"]["system_a"]["rows"]
        self.assertEqual(
            [r["bucket"] for r in rows],
            ["within_1pct", "within_25pct", "over_25pct", "within_1pct",
             "sign_flip", "zero_gold"])

    def test_misaligned_records_raise(self):
        with self.assertRaisesRegex(ValueError, "record ids misaligned"):
            build_numeric_near_misses(
                self.conn,
                [_rec("q001", "SELECT 1", "SELECT 2")],
                [_rec("q002", "SELECT 1", "SELECT 2")])

    def test_broken_gold_sql_raises(self):
        record = _rec("q001", "SELECT * FROM missing_table", "SELECT 1")
        with self.assertRaisesRegex(ValueError, "gold SQL failed for q001"):
            build_numeric_near_misses(self.conn, [record], [record])


class TestRunNumericNearMisses(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.res = run(runs=1, seed=42)
        cls.report = render_report(cls.res)

    def test_run_carries_profile(self):
        profile = self.res["numeric_near_misses"]
        a = profile["systems"]["system_a"]
        self.assertEqual(a["total_wrong"], 36)
        self.assertEqual(a["eligible_wrong"], 36)
        self.assertEqual(a["excluded_wrong"], 0)
        self.assertEqual(a["bucket_counts"], {
            "within_1pct": 0,
            "within_5pct": 0,
            "within_25pct": 2,
            "over_25pct": 33,
            "sign_flip": 0,
            "zero_gold": 1,
        })
        self.assertEqual(a["near_miss_count"], 0)
        self.assertAlmostEqual(a["median_relative_error"], 1.175304878)

        b = profile["systems"]["system_b"]
        self.assertEqual(b["total_wrong"], 0)
        self.assertEqual(b["eligible_wrong"], 0)
        self.assertIsNone(b["median_relative_error"])
        self.assertEqual(b["rows"], [])

    def test_report_renders_profile(self):
        self.assertIn("## Numeric near-miss profile", self.report)
        self.assertIn(
            "| system_a | 36 | 36 | 0 | 0 (0%) | 0 (0%) | 2 (6%) | "
            "33 (92%) | 0 (0%) | 1 (3%) | 117.5% |", self.report)
        self.assertIn(
            "| system_b | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | — |",
            self.report)
        self.assertIn(
            "- system_a: 0 of 36 scalar numeric failures (0%) are within "
            "5% of the gold answer. Median relative error is 117.5%. "
            "These are structural misses, not rounding differences.",
            self.report)
        self.assertIn("- system_b: no failures to profile.", self.report)

    def test_report_without_profile_still_renders(self):
        res = copy.deepcopy(self.res)
        del res["numeric_near_misses"]
        self.assertNotIn("## Numeric near-miss profile",
                         render_report(res))

    def test_cli_writes_profile_to_results_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            argv = ["run_eval", "--runs", "1", "--seed", "42",
                    "--out-dir", tmp]
            with mock.patch.object(sys, "argv", argv):
                with redirect_stdout(io.StringIO()):
                    run_eval.main()
            with open(os.path.join(tmp, "results.json")) as f:
                res = json.load(f)
            a = res["numeric_near_misses"]["systems"]["system_a"]
            self.assertEqual(a["eligible_wrong"], 36)
            self.assertEqual(a["bucket_counts"]["over_25pct"], 33)
            with open(os.path.join(tmp, "report.md")) as f:
                report = f.read()
            self.assertIn("## Numeric near-miss profile", report)


if __name__ == "__main__":
    unittest.main()
