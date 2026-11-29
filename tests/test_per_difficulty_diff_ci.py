"""Per-difficulty paired bootstrap CI for the B - A accuracy difference."""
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
from evalharness.run_eval import build_per_difficulty, render_report, run
from evalharness.stats import bootstrap_diff_ci


def _item(i, difficulty):
    return {"id": f"q{i}", "difficulty": difficulty}


def _rec(i, correct):
    return {"id": f"q{i}", "execution_correct": correct}


class TestBuildPerDifficultyDiffCI(unittest.TestCase):
    def test_difference_and_ci_match_bootstrap(self):
        # Difficulties order easy -> medium -> hard, so "easy" gets
        # seed 123 and "hard" seed 124; the CI must be exactly
        # stats.bootstrap_diff_ci on the same paired flags, so the
        # table and the paired difference can never disagree.
        gold = [_item(i, "easy" if i < 4 else "hard") for i in range(6)]
        ra = [_rec(0, True), _rec(1, False), _rec(2, True), _rec(3, False),
              _rec(4, True), _rec(5, True)]
        rb = [_rec(0, True), _rec(1, True), _rec(2, False), _rec(3, False),
              _rec(4, False), _rec(5, True)]
        diffs = build_per_difficulty(gold, ra, rb)
        self.assertEqual(diffs["easy"]["difference_b_minus_a"], 0.0)
        self.assertEqual(diffs["easy"]["difference_bootstrap_95ci"],
                         bootstrap_diff_ci([1, 0, 1, 0], [1, 1, 0, 0],
                                           seed=123))
        self.assertAlmostEqual(diffs["hard"]["difference_b_minus_a"], -0.5)
        self.assertEqual(diffs["hard"]["difference_bootstrap_95ci"],
                         bootstrap_diff_ci([1, 1], [0, 1], seed=124))
        self.assertEqual(list(diffs), ["easy", "hard"])

    def test_ci_contains_difference(self):
        gold = [_item(i, "easy" if i < 5 else "hard") for i in range(8)]
        ra = [_rec(i, i % 2 == 0) for i in range(8)]
        rb = [_rec(i, i % 3 == 0) for i in range(8)]
        for diff, v in build_per_difficulty(gold, ra, rb).items():
            lo, hi = v["difference_bootstrap_95ci"]
            self.assertLessEqual(lo, v["difference_b_minus_a"])
            self.assertGreaterEqual(hi, v["difference_b_minus_a"])
            self.assertLessEqual(lo, 1.0)
            self.assertGreaterEqual(hi, -1.0)

    def test_unanimous_difficulty_has_degenerate_ci(self):
        # B wins every question: the difference is +1 on every
        # resample, so the interval collapses to [1, 1]. The mirror
        # case — both systems agree everywhere — collapses to [0, 0].
        gold = [_item(i, "easy") for i in range(4)] + \
               [_item(i + 4, "hard") for i in range(4)]
        ra = [_rec(i, False) for i in range(4)] + \
             [_rec(i + 4, True) for i in range(4)]
        rb = [_rec(i, True) for i in range(8)]
        diffs = build_per_difficulty(gold, ra, rb)
        self.assertEqual(diffs["easy"]["difference_b_minus_a"], 1.0)
        self.assertEqual(diffs["easy"]["difference_bootstrap_95ci"],
                         (1.0, 1.0))
        self.assertEqual(diffs["hard"]["difference_b_minus_a"], 0.0)
        self.assertEqual(diffs["hard"]["difference_bootstrap_95ci"],
                         (0.0, 0.0))

    def test_paired_ci_narrower_than_wilson_gap_suggests(self):
        # Both systems right on 9 of 10 questions, B alone right on
        # the tenth: the paired difference is +0.1 and the paired CI
        # stays tight, while the two Wilson intervals (each roughly
        # [0.60, 1.00] at 9/10 vs [0.72, 1.00] at 10/10) overlap
        # almost completely and would say nothing. That is the whole
        # point of pairing: the shared questions cancel out.
        gold = [_item(i, "hard") for i in range(10)]
        ra = [_rec(i, i < 9) for i in range(10)]
        rb = [_rec(i, True) for i in range(10)]
        v = build_per_difficulty(gold, ra, rb)["hard"]
        self.assertEqual(v["difference_b_minus_a"], 0.1)
        lo, hi = v["difference_bootstrap_95ci"]
        self.assertLess(hi - lo, 0.5)
        a_lo, a_hi = v["system_a_wilson_95ci"]
        self.assertGreater(a_hi - a_lo, hi - lo)

    def test_deterministic_across_calls(self):
        gold = [_item(i, "easy" if i < 4 else "hard") for i in range(6)]
        ra = [_rec(i, i % 2 == 0) for i in range(6)]
        rb = [_rec(i, i % 3 == 0) for i in range(6)]
        first = build_per_difficulty(gold, ra, rb)
        second = build_per_difficulty(gold, ra, rb)
        self.assertEqual(first, second)


class TestRunPerDifficultyDiffCI(unittest.TestCase):
    def test_run_carries_per_difficulty_diff_cis(self):
        res = run(runs=1, seed=42)
        diffs = res["per_difficulty"]
        # easy: system_a 21/36, system_b 36/36; medium: 0/4 and 4/4;
        # hard: 8/25 and 25/25.
        self.assertEqual(diffs["easy"]["difference_b_minus_a"], 15 / 36)
        self.assertEqual([round(x, 3) for x in
                          diffs["easy"]["difference_bootstrap_95ci"]],
                         [0.250, 0.583])
        self.assertEqual(diffs["medium"]["difference_b_minus_a"], 1.0)
        self.assertEqual([round(x, 3) for x in
                          diffs["medium"]["difference_bootstrap_95ci"]],
                         [1.0, 1.0])
        self.assertEqual(diffs["hard"]["difference_b_minus_a"], 17 / 25)
        self.assertEqual([round(x, 3) for x in
                          diffs["hard"]["difference_bootstrap_95ci"]],
                         [0.480, 0.840])
        # Every difficulty carries the difference and its CI, and each
        # CI contains its difference.
        for diff, v in diffs.items():
            lo, hi = v["difference_bootstrap_95ci"]
            self.assertLessEqual(lo, v["difference_b_minus_a"])
            self.assertGreaterEqual(hi, v["difference_b_minus_a"])

    def test_report_renders_diff_columns(self):
        res = run(runs=1, seed=42)
        report = render_report(res)
        self.assertIn("## Per-difficulty accuracy", report)
        self.assertIn("| Difficulty | n | system_a | system_a 95% Wilson CI "
                      "| system_b | system_b 95% Wilson CI | B − A | "
                      "B − A 95% bootstrap CI |", report)
        self.assertIn("| easy | 36 | 58% | [0.422, 0.729] "
                      "| 100% | [0.904, 1.000] | +42% | [0.250, 0.583] |",
                      report)
        self.assertIn("| medium | 4 | 0% | [0.000, 0.490] "
                      "| 100% | [0.510, 1.000] | +100% | [1.000, 1.000] |",
                      report)
        self.assertIn("| hard | 25 | 32% | [0.172, 0.516] "
                      "| 100% | [0.867, 1.000] | +68% | [0.480, 0.840] |",
                      report)

    def test_report_without_diff_data_renders_dash(self):
        # Results files written before this feature have no diff keys.
        res = run(runs=1, seed=42)
        for v in res["per_difficulty"].values():
            v.pop("difference_b_minus_a", None)
            v.pop("difference_bootstrap_95ci", None)
        report = render_report(res)
        self.assertIn("| easy | 36 | 58% | [0.422, 0.729] "
                      "| 100% | [0.904, 1.000] | — | — |", report)

    def test_cli_writes_diff_cis_to_results_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            argv = ["run_eval", "--runs", "1", "--seed", "42",
                    "--out-dir", tmp]
            with mock.patch.object(sys, "argv", argv):
                with redirect_stdout(io.StringIO()):
                    run_eval.main()
            with open(os.path.join(tmp, "results.json")) as f:
                res = json.load(f)
            easy = res["per_difficulty"]["easy"]
            self.assertEqual(easy["difference_b_minus_a"], 15 / 36)
            # Tuples serialise as JSON lists; the values survive.
            self.assertEqual([round(x, 3) for x in
                              easy["difference_bootstrap_95ci"]],
                             [0.250, 0.583])
            with open(os.path.join(tmp, "report.md")) as f:
                report = f.read()
            self.assertIn("B − A 95% bootstrap CI", report)
            self.assertIn("| hard | 25 | 32% | [0.172, 0.516] "
                          "| 100% | [0.867, 1.000] | +68% | [0.480, 0.840] |",
                          report)


if __name__ == "__main__":
    unittest.main()
