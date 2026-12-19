"""Worst-group accuracy: lowest category/difficulty next to headline."""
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
from evalharness.run_eval import (build_worst_group_accuracy,
                                  render_report, run)
from evalharness.stats import wilson_interval


def _entry(n, a_correct, b_correct):
    return {"n": n,
            "system_a_correct": a_correct,
            "system_b_correct": b_correct,
            "system_a_accuracy": a_correct / n,
            "system_b_accuracy": b_correct / n,
            "system_a_wilson_95ci": wilson_interval(a_correct, n),
            "system_b_wilson_95ci": wilson_interval(b_correct, n)}


class TestBuildWorstGroupAccuracy(unittest.TestCase):
    def setUp(self):
        # 16 questions. A: 9/16 headline, broken on gamma (0/2) and
        # weak on hard (3/6). B: 14/16, weakest also on gamma (1/2).
        self.per_category = {
            "alpha": _entry(10, 8, 10),
            "beta": _entry(4, 1, 3),
            "gamma": _entry(2, 0, 1),
        }
        self.per_difficulty = {
            "easy": _entry(10, 6, 9),
            "hard": _entry(6, 3, 5),
        }
        self.out = build_worst_group_accuracy(
            self.per_category, self.per_difficulty)

    def test_worst_groups_next_to_headline(self):
        a = self.out["systems"]["system_a"]
        self.assertEqual((a["headline_correct"], a["headline_n"]), (9, 16))
        self.assertAlmostEqual(a["headline_accuracy"], 9 / 16)
        cat = a["worst_category"]
        self.assertEqual(cat["group"], "gamma")
        self.assertEqual((cat["correct"], cat["n"]), (0, 2))
        self.assertAlmostEqual(cat["accuracy"], 0.0)
        self.assertAlmostEqual(cat["gap_below_headline"], 9 / 16)
        self.assertEqual(cat["wilson_95ci"], list(wilson_interval(0, 2)))
        diff = a["worst_difficulty"]
        self.assertEqual(diff["group"], "hard")
        self.assertAlmostEqual(diff["accuracy"], 0.5)
        self.assertAlmostEqual(diff["gap_below_headline"], 9 / 16 - 0.5)
        # The single worst group is the broken category.
        self.assertEqual(a["worst_group"]["kind"], "category")
        self.assertEqual(a["worst_group"]["group"], "gamma")

        b = self.out["systems"]["system_b"]
        self.assertAlmostEqual(b["headline_accuracy"], 14 / 16)
        self.assertEqual(b["worst_category"]["group"], "gamma")
        self.assertAlmostEqual(b["worst_category"]["accuracy"], 0.5)
        self.assertEqual(b["worst_difficulty"]["group"], "hard")
        self.assertEqual(self.out["category_count"], 3)
        self.assertEqual(self.out["difficulty_count"], 2)

    def test_thin_flag_and_threshold(self):
        a = self.out["systems"]["system_a"]
        # gamma n=2 is thin at the default threshold of 3; hard n=6
        # is not.
        self.assertTrue(a["worst_category"]["thin"])
        self.assertFalse(a["worst_difficulty"]["thin"])
        out = build_worst_group_accuracy(
            self.per_category, self.per_difficulty, thin_threshold=2)
        self.assertFalse(
            out["systems"]["system_a"]["worst_category"]["thin"])

    def test_ties_pick_largest_group_and_list_all_tied(self):
        # beta and gamma both 0% for A; gamma is larger, so it is
        # the worst group shown, but both are listed as tied.
        per_category = {
            "alpha": _entry(6, 6, 6),
            "beta": _entry(2, 0, 2),
            "gamma": _entry(4, 0, 4),
        }
        per_difficulty = {
            "easy": _entry(12, 6, 12),
        }
        out = build_worst_group_accuracy(per_category, per_difficulty)
        cat = out["systems"]["system_a"]["worst_category"]
        self.assertEqual(cat["group"], "gamma")
        self.assertEqual(cat["tied_groups"], ["beta", "gamma"])
        self.assertEqual(cat["tie_count"], 2)
        # B is perfect everywhere: every category ties at 100% and
        # the largest (alpha) is shown, not a misleading lone worst.
        b_cat = out["systems"]["system_b"]["worst_category"]
        self.assertEqual(b_cat["group"], "alpha")
        self.assertEqual(b_cat["tie_count"], 3)
        self.assertAlmostEqual(b_cat["gap_below_headline"], 0.0)

    def test_empty_breakdowns_have_no_headline(self):
        out = build_worst_group_accuracy({}, {})
        for s in out["systems"].values():
            self.assertIsNone(s["headline_accuracy"])
            self.assertIsNone(s["worst_category"])
            self.assertIsNone(s["worst_difficulty"])
            self.assertIsNone(s["worst_group"])
        # Strict JSON: None, never NaN.
        json.dumps(out, allow_nan=False)

    def test_mismatched_breakdowns_raise(self):
        with self.assertRaises(ValueError):
            build_worst_group_accuracy(
                self.per_category, {"easy": _entry(10, 6, 9)})


class TestRunWorstGroupAccuracy(unittest.TestCase):
    def test_run_matches_headline_and_tables(self):
        res = run(runs=1, seed=42)
        out = res["worst_group_accuracy"]
        a = out["systems"]["system_a"]
        self.assertEqual((a["headline_correct"], a["headline_n"]), (29, 65))
        # Nine categories sit at 0% for A; the largest is
        # count_by_date_range (0/10), so that is the worst shown.
        cat = a["worst_category"]
        self.assertEqual(cat["group"], "count_by_date_range")
        self.assertEqual((cat["correct"], cat["n"]), (0, 10))
        self.assertEqual(cat["tie_count"], 9)
        self.assertIn("avg_price_by_symbol", cat["tied_groups"])
        self.assertFalse(cat["thin"])
        diff = a["worst_difficulty"]
        self.assertEqual(diff["group"], "medium")
        self.assertEqual((diff["correct"], diff["n"]), (0, 4))
        self.assertEqual(a["worst_group"]["group"], "count_by_date_range")
        # B is perfect: worst group is still 100%, gap zero, and the
        # tie lists say so instead of naming one broken group.
        b = out["systems"]["system_b"]
        self.assertAlmostEqual(b["worst_category"]["accuracy"], 1.0)
        self.assertEqual(b["worst_category"]["tie_count"],
                         len(res["per_category"]))
        self.assertEqual(b["worst_difficulty"]["tie_count"], 3)
        self.assertAlmostEqual(b["worst_group"]["gap_below_headline"], 0.0)

    def test_report_renders_after_stratified(self):
        report = render_report(run(runs=1, seed=42))
        self.assertIn("## Worst-group accuracy", report)
        self.assertIn("count_by_date_range — 0.0% (0/10)", report)
        self.assertIn("tied across 9 categories", report)
        self.assertLess(report.index("## Stratified headline accuracy"),
                        report.index("## Worst-group accuracy"))
        self.assertLess(report.index("## Worst-group accuracy"),
                        report.index("## Is the improvement real?"))

    def test_report_without_worst_group_omits_section(self):
        # Results files written before this feature have no block.
        res = run(runs=1, seed=42)
        del res["worst_group_accuracy"]
        report = render_report(res)
        self.assertNotIn("## Worst-group accuracy", report)
        self.assertIn("## Stratified headline accuracy", report)

    def test_cli_writes_worst_group_to_results_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            argv = ["run_eval", "--runs", "1", "--seed", "42",
                    "--out-dir", tmp]
            with mock.patch.object(sys, "argv", argv):
                stdout = io.StringIO()
                with redirect_stdout(stdout):
                    run_eval.main()
            with open(os.path.join(tmp, "results.json")) as f:
                res = json.load(f)
            out = res["worst_group_accuracy"]
            self.assertEqual(
                out["systems"]["system_a"]["worst_category"]["group"],
                "count_by_date_range")
            with open(os.path.join(tmp, "report.md")) as f:
                self.assertIn("## Worst-group accuracy", f.read())
            self.assertIn("worst-group accuracy:", stdout.getvalue())


if __name__ == "__main__":
    unittest.main()
