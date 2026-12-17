"""Paired effect size: Cohen's h and the discordant-pair odds ratio."""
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

from evalharness import run_eval, stats
from evalharness.run_eval import render_report, run


def _nested(n, a_correct, b_correct):
    """Paired flags where the first k questions are correct per system,
    so the accuracies are exact and the discordant counts are known."""
    a = [1] * a_correct + [0] * (n - a_correct)
    b = [1] * b_correct + [0] * (n - b_correct)
    return a, b


class TestPairedEffectSize(unittest.TestCase):
    def test_clean_sweep_matches_headline_numbers(self):
        # The current gold set's shape: A 29/65, B 65/65, so b = 36,
        # c = 0 and the raw odds ratio divides by zero.
        a, b = _nested(65, 29, 65)
        es = stats.paired_effect_size(a, b)
        self.assertEqual(es["n"], 65)
        self.assertAlmostEqual(es["accuracy_a"], 29 / 65)
        self.assertAlmostEqual(es["accuracy_b"], 1.0)
        self.assertAlmostEqual(es["cohens_h"], 1.6786978910799566)
        self.assertEqual(es["cohens_h_magnitude"], "large")
        self.assertEqual((es["b_only"], es["a_only"]), (36, 0))
        self.assertIsNone(es["discordant_odds_ratio"])
        # Haldane-Anscombe: (36 + 0.5) / (0 + 0.5).
        self.assertAlmostEqual(es["discordant_odds_ratio_corrected"], 73.0)
        # No infinities: the dict must survive strict JSON.
        json.dumps(es, allow_nan=False)

    def test_no_discordance_odds_ratio_undefined(self):
        es = stats.paired_effect_size([1, 1, 0], [1, 1, 0])
        self.assertAlmostEqual(es["cohens_h"], 0.0)
        self.assertEqual(es["cohens_h_magnitude"], "negligible")
        self.assertIsNone(es["discordant_odds_ratio"])
        self.assertIsNone(es["discordant_odds_ratio_corrected"])

    def test_equal_discordance_odds_ratio_one(self):
        # One B-only win, one A-only win, equal accuracies.
        es = stats.paired_effect_size([1, 0, 1, 0], [0, 1, 1, 0])
        self.assertAlmostEqual(es["cohens_h"], 0.0)
        self.assertAlmostEqual(es["discordant_odds_ratio"], 1.0)
        self.assertAlmostEqual(es["discordant_odds_ratio_corrected"], 1.0)

    def test_b_worse_is_negative_and_odds_below_one(self):
        # b_only = 1, a_only = 4.
        a = [1, 1, 1, 1, 0, 1, 0, 0]
        b = [0, 0, 0, 0, 1, 1, 0, 0]
        es = stats.paired_effect_size(a, b)
        self.assertLess(es["cohens_h"], 0.0)
        self.assertEqual((es["b_only"], es["a_only"]), (1, 4))
        self.assertAlmostEqual(es["discordant_odds_ratio"], 0.25)

    def test_magnitude_bands_follow_cohen_conventions(self):
        # From a 50% baseline: 55% is negligible, 75% medium, 90% large.
        for b_correct, magnitude in ((55, "negligible"), (75, "medium"),
                                     (90, "large")):
            a, b = _nested(100, 50, b_correct)
            es = stats.paired_effect_size(a, b)
            self.assertEqual(es["cohens_h_magnitude"], magnitude)
            expected = (2 * math.asin(math.sqrt(b_correct / 100))
                        - 2 * math.asin(math.sqrt(0.5)))
            self.assertAlmostEqual(es["cohens_h"], expected)
        # 50% -> 65% lands in the small band (h ~ 0.31).
        a, b = _nested(100, 50, 65)
        self.assertEqual(stats.paired_effect_size(a, b)
                         ["cohens_h_magnitude"], "small")

    def test_empty_and_mismatched_inputs(self):
        es = stats.paired_effect_size([], [])
        self.assertEqual(es["n"], 0)
        self.assertAlmostEqual(es["cohens_h"], 0.0)
        self.assertIsNone(es["discordant_odds_ratio"])
        with self.assertRaises(ValueError):
            stats.paired_effect_size([1, 0], [1])


class TestRunEffectSize(unittest.TestCase):
    def test_run_carries_effect_size_matching_mcnemar(self):
        res = run(runs=1, seed=42)
        es = res["comparison"]["effect_size"]
        mc = res["comparison"]["mcnemar"]
        self.assertEqual(es["n"], res["gold_size"])
        self.assertEqual((es["b_only"], es["a_only"]), (mc["b"], mc["c"]))
        self.assertAlmostEqual(
            es["accuracy_a"],
            res["systems"]["system_a"]["execution_accuracy"])
        self.assertAlmostEqual(
            es["accuracy_b"],
            res["systems"]["system_b"]["execution_accuracy"])
        # Known headline numbers: A 29/65, B 65/65 — a large effect
        # with a clean discordant sweep.
        self.assertEqual(es["cohens_h_magnitude"], "large")
        self.assertIsNone(es["discordant_odds_ratio"])
        self.assertAlmostEqual(es["discordant_odds_ratio_corrected"], 73.0)

    def test_report_renders_effect_size_next_to_mcnemar(self):
        report = render_report(run(runs=1, seed=42))
        self.assertIn("Cohen's h = **+1.679** (large", report)
        self.assertIn("Discordant-pair odds ratio (b/c): **∞**", report)
        self.assertIn("corrected estimate (b + 0.5)/(c + 0.5) is 73.0",
                      report)
        # It sits inside the paired-comparison section, before the
        # win/loss table.
        self.assertLess(report.index("Cohen's h"),
                        report.index("## Per-question win/loss"))

    def test_report_without_effect_size_omits_lines(self):
        # Results files written before this feature have no effect_size.
        res = run(runs=1, seed=42)
        del res["comparison"]["effect_size"]
        report = render_report(res)
        self.assertNotIn("Cohen's h", report)
        self.assertIn("McNemar's test", report)

    def test_cli_writes_effect_size_to_results_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            argv = ["run_eval", "--runs", "1", "--seed", "42",
                    "--out-dir", tmp]
            with mock.patch.object(sys, "argv", argv):
                with redirect_stdout(io.StringIO()):
                    run_eval.main()
            with open(os.path.join(tmp, "results.json")) as f:
                res = json.load(f)
            es = res["comparison"]["effect_size"]
            self.assertEqual(es["n"], 65)
            self.assertIsNone(es["discordant_odds_ratio"])
            with open(os.path.join(tmp, "report.md")) as f:
                self.assertIn("Cohen's h", f.read())


if __name__ == "__main__":
    unittest.main()
