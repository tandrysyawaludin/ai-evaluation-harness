"""Error-type x difficulty cross-tab: which error types cluster where."""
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
from evalharness.run_eval import (ERROR_TYPES,
                                  build_error_cross_tab_by_difficulty,
                                  render_report, run)


def _rec(qid, difficulty, error):
    return {"id": qid, "category": "cat_a", "difficulty": difficulty,
            "execution_correct": error is None, "error": error}


def _pair(records):
    """Same records for both systems, so the cross-tab is per-system."""
    return build_error_cross_tab_by_difficulty(records, list(records))


class TestBuildErrorCrossTabByDifficulty(unittest.TestCase):
    def test_counts_and_totals(self):
        records = [
            _rec("q1", "easy", "wrong_filter"),
            _rec("q2", "easy", "wrong_filter"),
            _rec("q3", "easy", "wrong_join"),
            _rec("q4", "hard", "wrong_filter"),
            _rec("q5", "hard", None),  # correct: no cell, no total
        ]
        ct = _pair(records)
        # Difficulties order easy -> medium -> hard, not alphabetically.
        self.assertEqual(ct["difficulties"], ["easy", "hard"])
        self.assertEqual(ct["error_types"], list(ERROR_TYPES))
        tab = ct["systems"]["system_a"]
        self.assertEqual(tab["cells"]["easy"]["wrong_filter"], 2)
        self.assertEqual(tab["cells"]["easy"]["wrong_join"], 1)
        self.assertEqual(tab["cells"]["hard"]["wrong_filter"], 1)
        self.assertEqual(tab["cells"]["hard"]["wrong_join"], 0)
        self.assertEqual(tab["difficulty_totals"], {"easy": 3, "hard": 1})
        self.assertEqual(tab["error_totals"]["wrong_filter"], 3)
        self.assertEqual(tab["error_totals"]["wrong_join"], 1)
        self.assertEqual(tab["total_errors"], 4)
        # Cells sum to the difficulty totals and to the error totals.
        for diff in ct["difficulties"]:
            self.assertEqual(sum(tab["cells"][diff].values()),
                             tab["difficulty_totals"][diff])
        for err in ERROR_TYPES:
            self.assertEqual(
                sum(tab["cells"][diff][err] for diff in ct["difficulties"]),
                tab["error_totals"][err])

    def test_difficulties_order_easy_medium_hard(self):
        records = [_rec("q1", "hard", "wrong_filter"),
                   _rec("q2", "medium", "wrong_filter"),
                   _rec("q3", "easy", "wrong_filter")]
        self.assertEqual(_pair(records)["difficulties"],
                         ["easy", "medium", "hard"])

    def test_every_error_type_is_a_column_even_when_zero(self):
        records = [_rec("q1", "easy", "wrong_filter")]
        tab = _pair(records)["systems"]["system_a"]
        for err in ERROR_TYPES:
            self.assertIn(err, tab["cells"]["easy"])
            self.assertIn(err, tab["error_totals"])
        self.assertEqual(tab["error_totals"]["no_sql_generated"], 0)
        self.assertEqual(tab["error_totals"]["wrong_result"], 0)

    def test_dominant_error_and_clean_difficulty(self):
        records = [
            _rec("q1", "easy", "wrong_filter"),
            _rec("q2", "easy", "wrong_aggregation"),
            _rec("q3", "easy", "wrong_aggregation"),
            _rec("q4", "hard", None),  # clean difficulty: no dominant error
        ]
        tab = _pair(records)["systems"]["system_a"]
        self.assertEqual(tab["dominant_error"]["easy"], "wrong_aggregation")
        self.assertIsNone(tab["dominant_error"]["hard"])

    def test_dominant_error_tie_breaks_in_error_type_order(self):
        # wrong_join and wrong_filter tie at 1 each; wrong_join comes
        # first in ERROR_TYPES, so it wins deterministically.
        records = [_rec("q1", "easy", "wrong_join"),
                   _rec("q2", "easy", "wrong_filter")]
        tab = _pair(records)["systems"]["system_a"]
        self.assertEqual(tab["dominant_error"]["easy"], "wrong_join")

    def test_systems_are_independent(self):
        a = [_rec("q1", "easy", "wrong_filter")]
        b = [_rec("q1", "easy", None)]
        ct = build_error_cross_tab_by_difficulty(a, b)
        self.assertEqual(ct["systems"]["system_a"]["total_errors"], 1)
        self.assertEqual(ct["systems"]["system_b"]["total_errors"], 0)
        self.assertIsNone(
            ct["systems"]["system_b"]["dominant_error"]["easy"])

    def test_no_failures_at_all(self):
        records = [_rec("q1", "easy", None)]
        tab = _pair(records)["systems"]["system_a"]
        self.assertEqual(tab["total_errors"], 0)
        self.assertEqual(tab["error_totals"],
                         {err: 0 for err in ERROR_TYPES})
        self.assertIsNone(tab["dominant_error"]["easy"])

    def test_count_mismatch_raises(self):
        a = [_rec("q1", "easy", None)]
        b = [_rec("q1", "easy", None), _rec("q2", "easy", None)]
        with self.assertRaises(ValueError):
            build_error_cross_tab_by_difficulty(a, b)

    def test_id_misalignment_raises(self):
        a = [_rec("q1", "easy", None), _rec("qX", "easy", None)]
        b = [_rec("q1", "easy", None), _rec("q2", "easy", None)]
        with self.assertRaises(ValueError):
            build_error_cross_tab_by_difficulty(a, b)


class TestRunErrorCrossTabByDifficulty(unittest.TestCase):
    def test_run_carries_cross_tab_matching_error_counts(self):
        res = run(runs=1, seed=42)
        ct = res["error_cross_tab_by_difficulty"]
        self.assertEqual(ct["difficulties"], ["easy", "medium", "hard"])
        for name in ("system_a", "system_b"):
            tab = ct["systems"][name]
            expected = res["systems"][name]["error_counts"]
            self.assertEqual(tab["total_errors"],
                             sum(expected.values()))
            for err, n in expected.items():
                self.assertEqual(tab["error_totals"][err], n)
            for err in ERROR_TYPES:
                self.assertEqual(tab["error_totals"][err],
                                 expected.get(err, 0))

    def test_real_gold_set_clustering(self):
        # system_a's known failure modes, verified against the real run:
        # filters fail at every difficulty, joins only at hard, and the
        # aggregation failures sit at easy.
        res = run(runs=1, seed=42)
        tab = res["error_cross_tab_by_difficulty"]["systems"]["system_a"]
        self.assertEqual(tab["total_errors"], 36)
        self.assertEqual(tab["difficulty_totals"],
                         {"easy": 15, "medium": 4, "hard": 17})
        self.assertEqual(tab["cells"]["easy"]["wrong_filter"], 10)
        self.assertEqual(tab["cells"]["easy"]["wrong_aggregation"], 5)
        self.assertEqual(tab["cells"]["medium"]["wrong_filter"], 4)
        self.assertEqual(tab["cells"]["hard"]["wrong_filter"], 11)
        self.assertEqual(tab["cells"]["hard"]["wrong_join"], 6)
        self.assertEqual(tab["cells"]["easy"]["wrong_join"], 0)
        self.assertEqual(tab["cells"]["medium"]["wrong_join"], 0)
        # wrong_filter dominates every difficulty: the filter weakness
        # is a basic capability gap, not a hard-question problem.
        for diff in ("easy", "medium", "hard"):
            self.assertEqual(tab["dominant_error"][diff], "wrong_filter")
        # system_b is error-free, so its cross-tab is all zeros.
        self.assertEqual(
            res["error_cross_tab_by_difficulty"]["systems"]["system_b"]
            ["total_errors"], 0)

    def test_report_renders_cross_tab_section(self):
        res = run(runs=1, seed=42)
        report = render_report(res)
        self.assertIn("## Error-type × difficulty cross-tab", report)
        ct = res["error_cross_tab_by_difficulty"]
        tab = ct["systems"]["system_a"]
        # Header lists every error type; the hard row shows the
        # dominant wrong_filter count bolded and the row total.
        self.assertIn("| Difficulty | " + " | ".join(ct["error_types"])
                      + " | Total |", report)
        row = tab["cells"]["hard"]
        cells = [f"**{row[e]}**" if e == "wrong_filter" else str(row[e])
                 for e in ct["error_types"]]
        self.assertIn("| hard | " + " | ".join(cells) + " | 17 |", report)
        self.assertIn("wrong_filter dominates 3 difficulties "
                      "(easy, medium, hard)", report)
        self.assertIn("wrong_filter dominates every difficulty", report)
        # system_b has no failures, so it gets the no-failures line,
        # not an empty table.
        self.assertIn("- system_b: **0 failures**", report)

    def test_report_without_cross_tab_data_omits_section(self):
        # Results files written before this feature have no key.
        res = run(runs=1, seed=42)
        del res["error_cross_tab_by_difficulty"]
        self.assertNotIn("## Error-type × difficulty cross-tab",
                         render_report(res))

    def test_cli_writes_cross_tab_to_results_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            argv = ["run_eval", "--runs", "1", "--seed", "42",
                    "--out-dir", tmp]
            with mock.patch.object(sys, "argv", argv):
                with redirect_stdout(io.StringIO()):
                    run_eval.main()
            with open(os.path.join(tmp, "results.json")) as f:
                res = json.load(f)
            self.assertEqual(
                res["error_cross_tab_by_difficulty"]["systems"]["system_a"]
                ["total_errors"], 36)
            with open(os.path.join(tmp, "report.md")) as f:
                self.assertIn("## Error-type × difficulty cross-tab",
                              f.read())


if __name__ == "__main__":
    unittest.main()
