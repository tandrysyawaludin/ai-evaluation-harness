"""Gold answer-shape profile: scalar vs single-row vs multi-row."""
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
from evalharness.run_eval import (build_gold_answer_shape,
                                  classify_gold_answer_shape,
                                  render_report, run)


def _conn():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE t (a INTEGER, b TEXT)")
    conn.executemany("INSERT INTO t VALUES (?, ?)",
                     [(1, "x"), (2, "y"), (3, "z")])
    return conn


def _gold(*sql_and_category):
    return [{"id": f"q{i}", "category": cat, "difficulty": "easy",
             "gold_sql": sql}
            for i, (sql, cat) in enumerate(sql_and_category, 1)]


class TestClassifyGoldAnswerShape(unittest.TestCase):
    def test_shapes_are_mutually_exclusive(self):
        self.assertEqual(classify_gold_answer_shape(0, 2), "empty")
        self.assertEqual(classify_gold_answer_shape(1, 1), "scalar")
        # A scalar is not also single-row; one wide row is.
        self.assertEqual(classify_gold_answer_shape(1, 3), "single_row")
        self.assertEqual(classify_gold_answer_shape(5, 1), "multi_row")
        self.assertEqual(classify_gold_answer_shape(5, 3), "multi_row")


class TestBuildGoldAnswerShape(unittest.TestCase):
    def test_counts_shares_and_categories(self):
        gold = _gold(
            ("SELECT COUNT(*) FROM t", "counts"),
            ("SELECT SUM(a) FROM t", "counts"),
            ("SELECT a, b FROM t WHERE a = 1", "rows"),
            ("SELECT a, b FROM t", "rows"),
            ("SELECT a, b FROM t WHERE a > 99", "rows"),
        )
        p = build_gold_answer_shape(_conn(), gold, seed=42)
        self.assertEqual(p["db_seed"], 42)
        self.assertEqual(p["total_questions"], 5)
        self.assertEqual(p["shape_counts"],
                         {"empty": 1, "scalar": 2,
                          "single_row": 1, "multi_row": 1})
        self.assertEqual(sum(p["shape_counts"].values()), 5)
        self.assertAlmostEqual(p["shape_shares"]["scalar"], 0.4)
        self.assertEqual(p["scalar_count"], 2)
        self.assertEqual(p["non_scalar_count"], 3)
        self.assertFalse(p["scalar_dominated"])
        # Column counts: two 1-column, three 2-column answers. The
        # empty answer keeps its true width from the cursor.
        self.assertEqual(p["column_counts"], {"1": 2, "2": 3})
        self.assertEqual(p["max_columns"], 2)
        self.assertEqual(p["max_rows"], 3)
        self.assertAlmostEqual(p["mean_rows"], (1 + 1 + 1 + 3 + 0) / 5)
        self.assertEqual(p["median_rows"], 1)
        empty = p["questions"][4]
        self.assertEqual(empty["shape"], "empty")
        self.assertEqual(empty["row_count"], 0)
        self.assertEqual(empty["column_count"], 2)
        counts = p["categories"]["counts"]
        self.assertTrue(counts["all_scalar"])
        self.assertEqual(counts["scalar_share"], 1.0)
        self.assertEqual(counts["column_counts"], {"1": 2})
        rows = p["categories"]["rows"]
        self.assertFalse(rows["all_scalar"])
        self.assertEqual(rows["shape_counts"]["multi_row"], 1)
        self.assertEqual(p["all_scalar_categories"], ["counts"])
        self.assertEqual(p["categories_without_multi_row"], ["counts"])

    def test_scalar_dominance_threshold_is_inclusive(self):
        gold = _gold(*[("SELECT COUNT(*) FROM t", "a")] * 4
                     + [("SELECT a FROM t", "a")])
        p = build_gold_answer_shape(_conn(), gold)
        self.assertEqual(p["scalar_share"], 0.8)
        self.assertTrue(p["scalar_dominated"])
        p2 = build_gold_answer_shape(
            _conn(), gold, scalar_dominance_threshold=0.81)
        self.assertFalse(p2["scalar_dominated"])

    def test_invalid_threshold_and_bad_sql_raise(self):
        with self.assertRaises(ValueError):
            build_gold_answer_shape(_conn(), [],
                                    scalar_dominance_threshold=0)
        with self.assertRaises(ValueError):
            build_gold_answer_shape(_conn(), [],
                                    scalar_dominance_threshold=1.5)
        with self.assertRaises(ValueError):
            build_gold_answer_shape(
                _conn(), _gold(("SELECT nope FROM t", "a")))
        with self.assertRaises(ValueError):
            build_gold_answer_shape(
                _conn(), [{"id": "q1", "category": "a",
                           "difficulty": "easy", "gold_sql": ""}])

    def test_empty_input(self):
        p = build_gold_answer_shape(_conn(), [])
        self.assertEqual(p["total_questions"], 0)
        self.assertEqual(p["scalar_share"], 0.0)
        self.assertFalse(p["scalar_dominated"])
        self.assertEqual(p["column_counts"], {})
        self.assertEqual(p["categories"], {})
        self.assertEqual(p["questions"], [])
        self.assertTrue(all(v == 0 for v in p["shape_counts"].values()))


class TestRunGoldAnswerShape(unittest.TestCase):
    def test_run_carries_profile(self):
        res = run(runs=1, seed=42)
        p = res["gold_answer_shape"]
        self.assertEqual(p["db_seed"], 42)
        self.assertEqual(p["total_questions"], res["gold_size"])
        self.assertEqual(len(p["questions"]), res["gold_size"])
        self.assertEqual(sum(p["shape_counts"].values()),
                         res["gold_size"])
        self.assertEqual(
            sum(v["n"] for v in p["categories"].values()),
            res["gold_size"])

    def test_real_gold_set_is_all_scalar(self):
        # Every gold answer on the primary seed is a single value:
        # the headline measures aggregation to one number, never
        # returning a table.
        p = run(runs=1, seed=42)["gold_answer_shape"]
        self.assertEqual(p["scalar_count"], p["total_questions"])
        self.assertEqual(p["scalar_share"], 1.0)
        self.assertTrue(p["scalar_dominated"])
        self.assertEqual(p["shape_counts"]["multi_row"], 0)
        self.assertEqual(p["shape_counts"]["single_row"], 0)
        self.assertEqual(p["column_counts"],
                         {"1": p["total_questions"]})
        self.assertEqual(p["max_rows"], 1)
        self.assertEqual(p["max_columns"], 1)
        self.assertEqual(len(p["all_scalar_categories"]),
                         len(p["categories"]))

    def test_report_renders_section(self):
        res = run(runs=1, seed=42)
        report = render_report(res)
        self.assertIn("## Gold answer-shape profile", report)
        self.assertIn("scalar-dominated", report)
        self.assertIn("All-scalar categories:", report)
        self.assertIn("count_by_date_range", report)

    def test_report_without_profile_omits_section(self):
        # Results files written before this feature have no key.
        res = run(runs=1, seed=42)
        del res["gold_answer_shape"]
        self.assertNotIn("## Gold answer-shape profile",
                         render_report(res))

    def test_cli_writes_profile_to_results_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            argv = ["run_eval", "--runs", "1", "--seed", "42",
                    "--out-dir", tmp]
            with mock.patch.object(sys, "argv", argv):
                with redirect_stdout(io.StringIO()) as out:
                    run_eval.main()
            with open(os.path.join(tmp, "results.json")) as f:
                p = json.load(f)["gold_answer_shape"]
            self.assertTrue(p["scalar_dominated"])
            with open(os.path.join(tmp, "report.md")) as f:
                self.assertIn("## Gold answer-shape profile", f.read())
            self.assertIn("SCALAR-DOMINATED", out.getvalue())


if __name__ == "__main__":
    unittest.main()
