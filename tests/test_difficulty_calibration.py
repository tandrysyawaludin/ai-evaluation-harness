"""Judge calibration split by question difficulty.

Every human label carries the difficulty of the gold question its gold
answer mirrors (easy / medium / hard, as in gold.jsonl), so the split
asks whether the judge grades hard questions' answers as reliably as
easy ones'. The current set is 35 easy / 0 medium / 13 hard — no label
mirrors a date-range question yet, so the medium row is honestly empty.
"""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from evalharness.judge import build_human_labels, calibrate
from evalharness.run_eval import render_report, run

ROOT = os.path.join(os.path.dirname(__file__), "..")


class TestCalibrationByDifficulty(unittest.TestCase):
    def test_splits_cover_the_label_set(self):
        result = calibrate(build_human_labels())
        by_diff = result["by_difficulty"]
        self.assertEqual(set(by_diff), {"easy", "medium", "hard"})
        self.assertEqual(by_diff["easy"]["n"], 35)
        self.assertEqual(by_diff["medium"]["n"], 0)
        self.assertEqual(by_diff["hard"]["n"], 13)
        self.assertEqual(by_diff["easy"]["n"] + by_diff["medium"]["n"]
                         + by_diff["hard"]["n"], result["n"])
        for d in ("easy", "medium", "hard"):
            conf = by_diff[d]["confusion"]
            self.assertEqual(conf["tp"] + conf["fp"] + conf["fn"] + conf["tn"],
                             by_diff[d]["n"])
        # Per-difficulty confusion adds up to the overall confusion, so
        # the split cannot silently drop or double-count a label.
        for key in ("tp", "fp", "fn", "tn"):
            self.assertEqual(
                sum(by_diff[d]["confusion"][key]
                    for d in ("easy", "medium", "hard")),
                result["confusion"][key])

    def test_easy_split_keeps_the_known_straightforward_cases(self):
        # Easy holds the 26 straightforward agreements plus all 9
        # designed easy disagreements (4 false positives, 5 false
        # negatives): agreement 26/35, kappa 0.486.
        result = calibrate(build_human_labels())
        easy = result["by_difficulty"]["easy"]
        self.assertAlmostEqual(easy["agreement"], 26 / 35)
        self.assertAlmostEqual(easy["cohens_kappa"], 0.4861337683523656)
        self.assertEqual(easy["confusion"],
                         {"tp": 13, "fp": 4, "fn": 5, "tn": 13})

    def test_hard_split_holds_the_text_blind_spot(self):
        # Hard holds the 8 straightforward agreements, the one
        # wrong-country false positive, and all four text answers:
        # the two correct text answers are false negatives, the two
        # incorrect ones true negatives. Agreement 10/13 — on par
        # with easy — but recall 0.667 is where the blind spot shows.
        result = calibrate(build_human_labels())
        hard = result["by_difficulty"]["hard"]
        self.assertAlmostEqual(hard["agreement"], 10 / 13)
        self.assertAlmostEqual(hard["cohens_kappa"], 0.5301204819277109)
        self.assertEqual(hard["confusion"],
                         {"tp": 4, "fp": 1, "fn": 2, "tn": 6})
        self.assertAlmostEqual(hard["recall_correct"], 2 / 3)

    def test_medium_split_is_empty_but_present(self):
        # No label mirrors a medium (date-range) question yet. The
        # split must still report the tier, zeroed, rather than
        # dropping it — an absent row would hide the coverage gap.
        result = calibrate(build_human_labels())
        medium = result["by_difficulty"]["medium"]
        self.assertEqual(medium["n"], 0)
        self.assertEqual(medium["agreement"], 0.0)
        self.assertEqual(medium["cohens_kappa"], 0.0)
        self.assertEqual(medium["confusion"],
                         {"tp": 0, "fp": 0, "fn": 0, "tn": 0})

    def test_empty_labels_give_zeroed_splits(self):
        result = calibrate([])
        for d in ("easy", "medium", "hard"):
            self.assertEqual(result["by_difficulty"][d]["n"], 0)
            self.assertEqual(result["by_difficulty"][d]["cohens_kappa"], 0.0)

    def test_checked_in_labels_match_generator(self):
        with open(os.path.join(ROOT, "data", "human_labels.jsonl")) as f:
            checked = [json.loads(line) for line in f]
        self.assertEqual(len(checked), len(build_human_labels()))
        self.assertEqual(checked[-1]["gold_answer"],
                         build_human_labels()[-1]["gold_answer"])
        self.assertEqual(checked[-1]["difficulty"],
                         build_human_labels()[-1]["difficulty"])
        for item in checked:
            self.assertIn(item["difficulty"], ("easy", "medium", "hard"))


class TestDifficultySplitInReport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.res = run(runs=1)

    def test_results_carry_by_difficulty(self):
        by_diff = self.res["judge_calibration"]["by_difficulty"]
        self.assertEqual(by_diff["easy"]["n"], 35)
        self.assertEqual(by_diff["medium"]["n"], 0)
        self.assertEqual(by_diff["hard"]["n"], 13)
        self.assertAlmostEqual(by_diff["easy"]["cohens_kappa"], 0.486, places=3)
        self.assertAlmostEqual(by_diff["hard"]["cohens_kappa"], 0.530, places=3)

    def test_report_contains_difficulty_table(self):
        report = render_report(self.res)
        self.assertIn("### Calibration by question difficulty", report)
        self.assertIn("| easy | 35 | 74.3% | 0.486 | 0.765 | 0.722 |",
                      report)
        self.assertIn("| medium | 0 | 0.0% | 0.000 | 0.000 | 0.000 |",
                      report)
        self.assertIn("| hard | 13 | 76.9% | 0.530 | 0.800 | 0.667 |",
                      report)
        self.assertIn("The medium row is empty", report)
        self.assertIn("text blind spot lives", report)


if __name__ == "__main__":
    unittest.main()
