"""Category-stratified headline accuracy (equal weight per category)."""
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
from evalharness.run_eval import (build_category_stratified_accuracy,
                                  render_report, run)
from evalharness.stats import bootstrap_group_stratified_diff_ci


def _gold_records(spec):
    """spec: list of (category, a_correct, b_correct) per question."""
    gold = [{"id": f"q{i}", "category": cat}
            for i, (cat, _, _) in enumerate(spec)]
    ra = [{"id": f"q{i}", "execution_correct": a}
          for i, (_, a, _) in enumerate(spec)]
    rb = [{"id": f"q{i}", "execution_correct": b}
          for i, (_, _, b) in enumerate(spec)]
    return gold, ra, rb


class TestBootstrapGroupStratifiedDiffCi(unittest.TestCase):
    def test_single_group_matches_paired_difference_scale(self):
        # One group: the stratified difference is just that group's
        # B - A difference (here +0.5), and the interval brackets it.
        groups = [([1, 1, 0, 0], [1, 1, 1, 1])]
        lo, hi = bootstrap_group_stratified_diff_ci(groups)
        self.assertLessEqual(lo, 0.5)
        self.assertLessEqual(0.5, hi)
        self.assertGreaterEqual(lo, 0.0)
        self.assertLessEqual(hi, 1.0)

    def test_deterministic_and_group_sizes_held_fixed(self):
        # A large group where B sweeps and a one-question group where
        # A wins: equal weighting puts the point estimate at
        # (1 + -1) / 2 = 0, and because the small group is resampled
        # at its fixed size of one, every replicate is exactly 0 —
        # pooled resampling would let the big group swamp it.
        groups = [([0] * 20, [1] * 20), ([1], [0])]
        self.assertEqual(bootstrap_group_stratified_diff_ci(groups),
                         (0.0, 0.0))
        # Same seed, same interval.
        varied = [([1, 0, 1, 0], [1, 1, 0, 1]), ([0, 0], [1, 0])]
        self.assertEqual(bootstrap_group_stratified_diff_ci(varied),
                         bootstrap_group_stratified_diff_ci(varied))

    def test_empty_and_invalid_groups(self):
        self.assertEqual(bootstrap_group_stratified_diff_ci([]),
                         (0.0, 0.0))
        with self.assertRaises(ValueError):
            bootstrap_group_stratified_diff_ci([([1, 0], [1])])
        with self.assertRaises(ValueError):
            bootstrap_group_stratified_diff_ci([([], [])])


class TestBuildCategoryStratifiedAccuracy(unittest.TestCase):
    def test_equal_weight_per_category_not_per_question(self):
        # "big" (n=4): A perfect, B half. "small" (n=1): A wrong,
        # B right. Question-weighted A = 4/5 = 0.8, but equal
        # category weight gives (1.0 + 0.0) / 2 = 0.5 — the big
        # category cannot carry the headline by volume.
        spec = ([("big", True, True)] * 2
                + [("big", True, False)] * 2
                + [("small", False, True)])
        gold, ra, rb = _gold_records(spec)
        out = build_category_stratified_accuracy(gold, ra, rb)
        self.assertEqual(out["categories"], ["big", "small"])
        self.assertEqual(out["category_count"], 2)
        self.assertEqual(out["total_questions"], 5)
        a, b = out["system_a"], out["system_b"]
        self.assertEqual(a["overall_accuracy"], 0.8)
        self.assertEqual(a["category_stratified_accuracy"], 0.5)
        self.assertAlmostEqual(
            a["inflation_overall_minus_stratified"], 0.3)
        self.assertEqual(b["overall_accuracy"], 0.6)
        self.assertEqual(b["category_stratified_accuracy"], 0.75)
        self.assertAlmostEqual(
            b["inflation_overall_minus_stratified"], -0.15)
        self.assertAlmostEqual(out["overall_difference_b_minus_a"],
                               -0.2)
        self.assertAlmostEqual(out["stratified_difference_b_minus_a"],
                               0.25)
        lo, hi = out["stratified_difference_bootstrap_95ci"]
        self.assertLessEqual(lo, 0.25)
        self.assertLessEqual(0.25, hi)
        # "small" has a constant difference (+1); "big" does not.
        self.assertEqual(out["categories_with_constant_difference"], 1)

    def test_smallest_and_largest_category_weights(self):
        spec = ([("big", True, True)] * 4
                + [("mid", True, True)] * 2
                + [("tiny", True, True)])
        gold, ra, rb = _gold_records(spec)
        out = build_category_stratified_accuracy(gold, ra, rb)
        largest, smallest = out["largest_category"], out["smallest_category"]
        self.assertEqual((largest["category"], largest["n"]),
                         ("big", 4))
        self.assertAlmostEqual(largest["headline_weight"], 4 / 7)
        self.assertAlmostEqual(largest["equal_weight"], 1 / 3)
        self.assertAlmostEqual(
            largest["headline_to_equal_weight_ratio"], 12 / 7)
        self.assertEqual((smallest["category"], smallest["n"]),
                         ("tiny", 1))
        self.assertAlmostEqual(
            smallest["headline_to_equal_weight_ratio"], 3 / 7)

    def test_empty_gold_set(self):
        out = build_category_stratified_accuracy([], [], [])
        self.assertEqual(out["category_count"], 0)
        self.assertEqual(out["system_a"]["overall_accuracy"], 0.0)
        self.assertEqual(
            out["system_a"]["category_stratified_accuracy"], 0.0)
        self.assertEqual(out["stratified_difference_b_minus_a"], 0.0)
        self.assertEqual(out["stratified_difference_bootstrap_95ci"],
                         (0.0, 0.0))
        self.assertIsNone(out["smallest_category"])
        self.assertIsNone(out["largest_category"])

    def test_misaligned_or_mismatched_records_raise(self):
        gold, ra, rb = _gold_records([("a", True, True)] * 2)
        with self.assertRaises(ValueError):
            build_category_stratified_accuracy(gold, ra[:1], rb)
        bad = [dict(ra[0]), {"id": "nope", "execution_correct": True}]
        with self.assertRaises(ValueError):
            build_category_stratified_accuracy(gold, bad, rb)


class TestRunCategoryStratifiedAccuracy(unittest.TestCase):
    def test_run_carries_category_stratified_accuracy(self):
        res = run(runs=1, seed=42)
        cs = res["category_stratified_accuracy"]
        self.assertEqual(cs["category_count"], 20)
        self.assertEqual(cs["total_questions"], 65)
        # system_a is unanimous inside every category — perfect in
        # 11, zero in 9 — so its stratified accuracy is 11/20 while
        # the question-weighted headline is 29/65: the big
        # categories (count_by_date_range alone is 10 of 65, all
        # wrong for A) drag the headline below the stratified
        # number, a negative inflation.
        a, b = cs["system_a"], cs["system_b"]
        self.assertAlmostEqual(a["overall_accuracy"], 29 / 65)
        self.assertEqual(a["category_stratified_accuracy"], 0.55)
        self.assertLess(a["inflation_overall_minus_stratified"], 0)
        self.assertEqual(b["category_stratified_accuracy"], 1.0)
        self.assertEqual(b["inflation_overall_minus_stratified"], 0.0)
        self.assertAlmostEqual(cs["overall_difference_b_minus_a"],
                               36 / 65)
        self.assertAlmostEqual(cs["stratified_difference_b_minus_a"],
                               0.45)
        # The stratified mean is the plain mean of the per-category
        # table's accuracies — the two can never disagree.
        per_cat = res["per_category"]
        self.assertAlmostEqual(
            a["category_stratified_accuracy"],
            sum(v["system_a_accuracy"] for v in per_cat.values()) / 20)
        # Every category's difference is constant, so the
        # within-category bootstrap CI collapses to the point.
        self.assertEqual(cs["categories_with_constant_difference"], 20)
        self.assertEqual(cs["stratified_difference_bootstrap_95ci"],
                         (0.45, 0.45))
        largest = cs["largest_category"]
        self.assertEqual((largest["category"], largest["n"]),
                         ("count_by_date_range", 10))
        self.assertAlmostEqual(
            largest["headline_to_equal_weight_ratio"], 200 / 65)

    def test_report_renders_category_stratified_section(self):
        report = render_report(run(runs=1, seed=42))
        self.assertIn("## Category-stratified headline accuracy",
                      report)
        self.assertIn("count_by_date_range (n=10), carries 15.4% of "
                      "the headline against an equal weight of 5.0% "
                      "(3.1×)", report)
        self.assertIn("| system_a | 44.6% (29/65) | 55.0% | -10.4% |",
                      report)
        self.assertIn("| system_b | 100.0% (65/65) | 100.0% | "
                      "+0.0% |", report)
        self.assertIn("The category-stratified B − A difference is "
                      "+45.0% (paired bootstrap 95% CI "
                      "[+0.450, +0.450]", report)
        self.assertIn("against +55.4% overall", report)
        self.assertIn("The interval has zero width because every "
                      "category's per-question B − A difference is "
                      "constant", report)

    def test_report_without_category_stratified_still_renders(self):
        # Results files written before this feature have no
        # category_stratified_accuracy key; the section is skipped,
        # the rest of the report is untouched.
        res = run(runs=1, seed=42)
        res.pop("category_stratified_accuracy")
        report = render_report(res)
        self.assertNotIn("Category-stratified headline accuracy",
                         report)
        self.assertIn("## Stratified headline accuracy", report)
        self.assertIn("## Worst-group accuracy", report)

    def test_cli_writes_category_stratified_to_results_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            argv = ["run_eval", "--runs", "1", "--seed", "42",
                    "--out-dir", tmp]
            with mock.patch.object(sys, "argv", argv):
                out = io.StringIO()
                with redirect_stdout(out):
                    run_eval.main()
            self.assertIn("category-stratified accuracy "
                          "(equal-weight over 20 categories): "
                          "system_a 55.0%, system_b 100.0% "
                          "(B-A +45.0%, paired bootstrap 95% CI "
                          "[+0.450, +0.450])", out.getvalue())
            with open(os.path.join(tmp, "results.json")) as f:
                res = json.load(f)
            cs = res["category_stratified_accuracy"]
            self.assertEqual(
                cs["system_a"]["category_stratified_accuracy"], 0.55)
            self.assertAlmostEqual(
                cs["stratified_difference_b_minus_a"], 0.45)
            with open(os.path.join(tmp, "report.md")) as f:
                report = f.read()
            self.assertIn("## Category-stratified headline accuracy",
                          report)


if __name__ == "__main__":
    unittest.main()
