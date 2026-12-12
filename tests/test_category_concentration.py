"""Category concentration: largest share, entropy, effective categories."""
import io
import json
import math
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from evalharness import run_eval
from evalharness.run_eval import (build_category_concentration,
                                  render_report, run)


def _gold(*categories):
    return [{"id": f"q{i}", "category": cat}
            for i, cat in enumerate(categories, 1)]


class TestBuildCategoryConcentration(unittest.TestCase):
    def test_even_set_has_max_entropy(self):
        p = build_category_concentration(
            _gold("a", "a", "b", "b", "c", "c", "d", "d"))
        self.assertEqual(p["total_questions"], 8)
        self.assertEqual(p["category_count"], 4)
        self.assertEqual(p["largest_share"], 0.25)
        self.assertEqual(p["largest_categories"], ["a", "b", "c", "d"])
        self.assertAlmostEqual(p["shannon_entropy_bits"], 2.0)
        self.assertAlmostEqual(p["max_entropy_bits"], 2.0)
        self.assertAlmostEqual(p["normalised_entropy"], 1.0)
        self.assertAlmostEqual(p["effective_number_of_categories"], 4.0)
        # Exactly at the threshold is not dominated; exceeding it is.
        self.assertFalse(p["dominated"])

    def test_dominated_set_flagged(self):
        p = build_category_concentration(_gold("a", "a", "a", "b"))
        self.assertEqual(p["largest_category"], "a")
        self.assertEqual(p["largest_count"], 3)
        self.assertEqual(p["largest_share"], 0.75)
        self.assertTrue(p["dominated"])
        # Entropy of a 3/4 - 1/4 split, below the 1-bit maximum.
        self.assertAlmostEqual(
            p["shannon_entropy_bits"],
            -(0.75 * math.log2(0.75) + 0.25 * math.log2(0.25)))
        self.assertLess(p["effective_number_of_categories"], 2.0)
        self.assertGreater(p["effective_number_of_categories"], 1.0)

    def test_categories_sorted_by_count_then_name(self):
        p = build_category_concentration(
            _gold("b", "a", "c", "c", "b", "a", "a"))
        self.assertEqual(list(p["categories"]), ["a", "b", "c"])
        self.assertEqual(p["categories"]["a"], {"count": 3, "share": 3 / 7})
        self.assertEqual(p["categories"]["c"], {"count": 2, "share": 2 / 7})

    def test_single_category(self):
        p = build_category_concentration(_gold("only", "only"))
        self.assertEqual(p["largest_share"], 1.0)
        self.assertEqual(p["shannon_entropy_bits"], 0.0)
        self.assertEqual(p["max_entropy_bits"], 0.0)
        self.assertEqual(p["normalised_entropy"], 0.0)
        self.assertEqual(p["effective_number_of_categories"], 1.0)
        self.assertTrue(p["dominated"])

    def test_empty_input(self):
        p = build_category_concentration([])
        self.assertEqual(p["total_questions"], 0)
        self.assertEqual(p["category_count"], 0)
        self.assertEqual(p["categories"], {})
        self.assertIsNone(p["largest_category"])
        self.assertEqual(p["largest_categories"], [])
        self.assertEqual(p["largest_share"], 0.0)
        self.assertEqual(p["shannon_entropy_bits"], 0.0)
        self.assertEqual(p["effective_number_of_categories"], 0.0)
        self.assertFalse(p["dominated"])

    def test_custom_dominance_threshold(self):
        gold = _gold("a", "a", "b", "b", "c", "c", "d", "d")
        self.assertFalse(build_category_concentration(gold)["dominated"])
        self.assertTrue(build_category_concentration(
            gold, dominance_threshold=0.20)["dominated"])


class TestRunCategoryConcentration(unittest.TestCase):
    def test_run_carries_profile(self):
        res = run(runs=1, seed=42)
        p = res["category_concentration"]
        self.assertEqual(p["total_questions"], res["gold_size"])
        self.assertEqual(sum(v["count"] for v in p["categories"].values()),
                         res["gold_size"])
        self.assertAlmostEqual(
            sum(v["share"] for v in p["categories"].values()), 1.0)
        self.assertEqual(p["category_count"], len(p["categories"]))
        # Effective categories never exceed the actual count, and the
        # largest share is the first (largest) category's share.
        self.assertLessEqual(p["effective_number_of_categories"],
                             p["category_count"])
        self.assertEqual(p["largest_share"],
                         next(iter(p["categories"].values()))["share"])
        self.assertEqual(p["dominated"],
                         p["largest_share"] > p["dominance_threshold"])

    def test_real_gold_set_not_dominated(self):
        # count_by_date_range is the largest real category (10 of 65),
        # well under the 25% dominance threshold.
        p = run(runs=1, seed=42)["category_concentration"]
        self.assertEqual(p["largest_category"], "count_by_date_range")
        self.assertEqual(p["largest_count"], 10)
        self.assertFalse(p["dominated"])
        self.assertGreater(p["effective_number_of_categories"], 1.0)

    def test_report_renders_section(self):
        res = run(runs=1, seed=42)
        report = render_report(res)
        self.assertIn("## Category concentration profile", report)
        p = res["category_concentration"]
        self.assertIn(
            f"Largest category: count_by_date_range with 10 of "
            f"{p['total_questions']} questions "
            f"({p['largest_share']:.1%}).", report)
        self.assertIn(
            f"effective number of categories "
            f"{p['effective_number_of_categories']:.1f}.", report)
        self.assertIn("Verdict: the gold set is **not dominated", report)

    def test_report_without_profile_omits_section(self):
        # Results files written before this feature have no key.
        res = run(runs=1, seed=42)
        del res["category_concentration"]
        self.assertNotIn("## Category concentration profile",
                         render_report(res))

    def test_cli_writes_profile_to_results_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            argv = ["run_eval", "--runs", "1", "--seed", "42",
                    "--out-dir", tmp]
            with mock.patch.object(sys, "argv", argv):
                with redirect_stdout(io.StringIO()):
                    run_eval.main()
            with open(os.path.join(tmp, "results.json")) as f:
                p = json.load(f)["category_concentration"]
            self.assertEqual(p["largest_category"], "count_by_date_range")
            with open(os.path.join(tmp, "report.md")) as f:
                self.assertIn("## Category concentration profile", f.read())


if __name__ == "__main__":
    unittest.main()
