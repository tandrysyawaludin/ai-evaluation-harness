"""Judge calibration split by category.

Every human label carries the category of the gold question its gold
answer mirrors, so the split asks whether the judge is reliable in
each category, not just overall. Most categories have only 1-4 labels,
where a kappa of 1.000 or 0.000 is a small-sample artefact: rows with
fewer than CATEGORY_CALIBRATION_MIN_LABELS (5) labels are flagged
too_few_labels instead of being read as a verdict. Only count_total
(7) and count_by_status (5) clear the floor in the current set.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from evalharness.judge import (CATEGORY_CALIBRATION_MIN_LABELS,
                               build_human_labels, calibrate)
from evalharness.run_eval import render_report, run


def _label(category, human="correct"):
    return {"gold_answer": "There were 10 orders.",
            "candidate_answer": "10 orders in total.",
            "human_label": human, "difficulty": "easy",
            "category": category}


class TestCalibrationByCategory(unittest.TestCase):
    def test_splits_cover_the_label_set(self):
        result = calibrate(build_human_labels())
        by_cat = result["by_category"]
        self.assertEqual(len(by_cat), 16)
        self.assertEqual(sum(s["n"] for s in by_cat.values()), result["n"])
        # Per-category confusion adds up to the overall confusion, so
        # the split cannot silently drop or double-count a label.
        for key in ("tp", "fp", "fn", "tn"):
            self.assertEqual(
                sum(s["confusion"][key] for s in by_cat.values()),
                result["confusion"][key])
        self.assertEqual(result["by_category_min_labels"],
                         CATEGORY_CALIBRATION_MIN_LABELS)

    def test_categories_clearing_the_floor(self):
        by_cat = calibrate(build_human_labels())["by_category"]
        total = by_cat["count_total"]
        self.assertEqual(total["n"], 7)
        self.assertAlmostEqual(total["agreement"], 6 / 7)
        self.assertAlmostEqual(total["cohens_kappa"], 0.72)
        self.assertFalse(total["too_few_labels"])
        # count_by_status sits exactly on the 5-label floor: the flag
        # is "fewer than", so the boundary row is interpretable.
        status = by_cat["count_by_status"]
        self.assertEqual(status["n"], CATEGORY_CALIBRATION_MIN_LABELS)
        self.assertAlmostEqual(status["agreement"], 1.0)
        self.assertAlmostEqual(status["cohens_kappa"], 1.0)
        self.assertFalse(status["too_few_labels"])
        readable = {cat for cat, s in by_cat.items()
                    if not s["too_few_labels"]}
        self.assertEqual(readable, {"count_total", "count_by_status"})

    def test_small_categories_are_flagged_not_hidden(self):
        by_cat = calibrate(build_human_labels())["by_category"]
        # A perfect kappa on 2 labels and a zero kappa on 1 label are
        # both artefacts; the numbers stay visible, flagged.
        distinct = by_cat["distinct_count"]
        self.assertEqual(distinct["n"], 2)
        self.assertAlmostEqual(distinct["cohens_kappa"], 1.0)
        self.assertTrue(distinct["too_few_labels"])
        top = by_cat["top_symbol_by_value"]
        self.assertEqual(top["n"], 1)
        self.assertAlmostEqual(top["agreement"], 0.0)
        self.assertTrue(top["too_few_labels"])
        # 4 labels is "covered" for label coverage (>= 3) but still
        # too few to interpret a kappa — the two thresholds differ
        # on purpose.
        account = by_cat["count_by_account"]
        self.assertEqual(account["n"], 4)
        self.assertAlmostEqual(account["agreement"], 0.5)
        self.assertAlmostEqual(account["cohens_kappa"], 0.0)
        self.assertTrue(account["too_few_labels"])

    def test_flag_boundary_is_fewer_than_the_floor(self):
        labels = ([_label("at_floor")] * CATEGORY_CALIBRATION_MIN_LABELS
                  + [_label("below_floor")]
                  * (CATEGORY_CALIBRATION_MIN_LABELS - 1))
        by_cat = calibrate(labels)["by_category"]
        self.assertFalse(by_cat["at_floor"]["too_few_labels"])
        self.assertTrue(by_cat["below_floor"]["too_few_labels"])

    def test_empty_labels_give_empty_split(self):
        result = calibrate([])
        self.assertEqual(result["by_category"], {})
        self.assertEqual(result["by_category_min_labels"],
                         CATEGORY_CALIBRATION_MIN_LABELS)


class TestCategorySplitInReport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.res = run(runs=1)

    def test_results_carry_by_category(self):
        judge = self.res["judge_calibration"]
        by_cat = judge["by_category"]
        self.assertEqual(by_cat["count_total"]["n"], 7)
        self.assertAlmostEqual(by_cat["count_total"]["cohens_kappa"],
                               0.720, places=3)
        self.assertFalse(by_cat["count_total"]["too_few_labels"])
        self.assertTrue(by_cat["top_symbol_by_value"]["too_few_labels"])
        self.assertEqual(judge["by_category_min_labels"], 5)

    def test_report_contains_category_table(self):
        report = render_report(self.res)
        self.assertIn("### Calibration by category", report)
        self.assertIn("| count_total | 7 | 85.7% | 0.720 | 1.000 | "
                      "0.750 | ✓ |", report)
        self.assertIn("| count_by_status | 5 | 100.0% | 1.000 | "
                      "1.000 | 1.000 | ✓ |", report)
        self.assertIn("| distinct_count | 2 | 100.0% | 1.000 | "
                      "1.000 | 1.000 | ⚠ too few labels (< 5) |",
                      report)
        self.assertIn("| top_symbol_by_value | 1 | 0.0% | 0.000 | "
                      "0.000 | 0.000 | ⚠ too few labels (< 5) |",
                      report)
        self.assertIn("14 of 16 categories with labels are flagged",
                      report)
        self.assertIn("Only count_by_status, count_total reach the "
                      "5-label floor", report)


if __name__ == "__main__":
    unittest.main()
