"""Observed difficulty index: labels vs what the systems actually do."""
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
from evalharness.run_eval import build_observed_difficulty, render_report, run


def _gold(qid, category="count_total", difficulty="easy"):
    return {"id": qid, "category": category, "difficulty": difficulty}


class TestBuildObservedDifficulty(unittest.TestCase):
    def test_extremes_flagged_and_middles_not(self):
        gold = [_gold("q1", difficulty="easy"),
                _gold("q2", difficulty="easy"),
                _gold("q3", difficulty="medium"),
                _gold("q4", difficulty="medium"),
                _gold("q5", difficulty="hard"),
                _gold("q6", difficulty="hard"),
                _gold("q7", difficulty="hard")]
        # q1: neither system ever passes it (easy, observed 0.0).
        # q2: both always pass it (easy, observed 1.0) — not flagged:
        # an easy question being easy is the label working.
        # q3: medium, never passed — harder than labelled.
        # q4: medium, always passed — easier than labelled.
        # q5: hard, always passed — easier than labelled.
        # q6: hard, never passed — not flagged: a hard question being
        # hard is the label working.
        # q7: hard, passed 2/3 by A and 3/3 by B (observed 5/6) — not
        # flagged; only the extremes disagree with the label.
        obs = build_observed_difficulty(
            gold, [0, 3, 0, 3, 3, 0, 2], [0, 3, 0, 3, 3, 0, 3], runs=3)
        self.assertEqual(obs["runs"], 3)
        self.assertEqual([q["id"] for q in obs["harder_than_labelled"]],
                         ["q1", "q3"])
        self.assertEqual([q["id"] for q in obs["easier_than_labelled"]],
                         ["q4", "q5"])
        self.assertEqual(obs["flagged_count"], 4)
        by_id = {q["id"]: q for q in obs["questions"]}
        self.assertAlmostEqual(by_id["q1"]["observed_pass_rate"], 0.0)
        self.assertAlmostEqual(by_id["q2"]["observed_pass_rate"], 1.0)
        self.assertAlmostEqual(by_id["q7"]["observed_pass_rate"], 5 / 6)
        self.assertAlmostEqual(by_id["q7"]["system_a_fraction_correct"],
                               2 / 3)
        self.assertAlmostEqual(by_id["q7"]["system_b_fraction_correct"],
                               1.0)
        self.assertEqual(by_id["q7"]["category"], "count_total")
        self.assertEqual(by_id["q7"]["difficulty"], "hard")

    def test_per_difficulty_mean_pass_rates(self):
        gold = [_gold("q1", difficulty="easy"),
                _gold("q2", difficulty="easy"),
                _gold("q3", difficulty="hard")]
        obs = build_observed_difficulty(gold, [3, 0, 3], [3, 3, 0], runs=3)
        by_diff = obs["by_difficulty"]
        self.assertEqual(list(by_diff), ["easy", "hard"])
        self.assertEqual(by_diff["easy"]["n"], 2)
        # q1 observed 1.0, q2 observed 0.5.
        self.assertAlmostEqual(by_diff["easy"]["mean_observed_pass_rate"],
                               0.75)
        self.assertAlmostEqual(by_diff["hard"]["mean_observed_pass_rate"],
                               0.5)

    def test_mismatched_lengths_rejected(self):
        with self.assertRaises(ValueError):
            build_observed_difficulty([_gold("q1")], [1, 0], [1], runs=1)
        with self.assertRaises(ValueError):
            build_observed_difficulty([_gold("q1")], [1], [1, 0], runs=1)

    def test_zero_runs_rejected(self):
        with self.assertRaises(ValueError):
            build_observed_difficulty([_gold("q1")], [0], [0], runs=0)

    def test_empty_input(self):
        obs = build_observed_difficulty([], [], [], runs=3)
        self.assertEqual(obs["flagged_count"], 0)
        self.assertEqual(obs["questions"], [])
        self.assertEqual(obs["by_difficulty"], {})


class TestRunObservedDifficulty(unittest.TestCase):
    def test_run_carries_observed_difficulty(self):
        # The rule-based systems are deterministic: system_b passes
        # everything, system_a passes 21/36 easy, 0/4 medium, 8/25
        # hard. So no question is ever failed by both systems (nothing
        # harder than labelled), and the 8 hard questions system_a
        # passes are easier than labelled. The observed ladder is
        # easy 0.79 > hard 0.66 > medium 0.50 — medium, the date-range
        # category system_a never gets, is observed harder than hard.
        res = run(runs=3, seed=42)
        obs = res["observed_difficulty"]
        self.assertEqual(obs["runs"], 3)
        self.assertEqual(len(obs["questions"]), 65)
        self.assertEqual(obs["harder_than_labelled"], [])
        self.assertEqual(
            [q["id"] for q in obs["easier_than_labelled"]],
            ["q019", "q020", "q021", "q022", "q023",
             "q035", "q036", "q037"])
        self.assertEqual(obs["flagged_count"], 8)
        by_diff = obs["by_difficulty"]
        self.assertAlmostEqual(
            by_diff["easy"]["mean_observed_pass_rate"], 28.5 / 36)
        self.assertAlmostEqual(
            by_diff["medium"]["mean_observed_pass_rate"], 0.5)
        self.assertAlmostEqual(
            by_diff["hard"]["mean_observed_pass_rate"], 16.5 / 25)

    def test_report_renders_observed_difficulty_section(self):
        res = run(runs=3, seed=42)
        report = render_report(res)
        self.assertIn("## Observed difficulty index", report)
        self.assertIn("| easy | 36 | 0.79 |", report)
        self.assertIn("| medium | 4 | 0.50 |", report)
        self.assertIn("| hard | 25 | 0.66 |", report)
        self.assertIn("**8 easier than labelled**", report)
        self.assertIn("| q019 | sum_value_by_symbol | hard |", report)

    def test_report_renders_no_flags_when_nothing_flagged(self):
        res = run(runs=1, seed=42)
        res["observed_difficulty"] = {
            "runs": 3, "questions": [],
            "by_difficulty": {"easy": {"n": 1,
                                       "mean_observed_pass_rate": 1.0}},
            "harder_than_labelled": [], "easier_than_labelled": [],
            "flagged_count": 0}
        report = render_report(res)
        section = report.split("## Observed difficulty index")[1]
        section = section.split("\n## ", 1)[0]
        self.assertIn("No question is flagged", section)

    def test_report_without_observed_difficulty_omits_section(self):
        # Results files written before this feature have no key.
        res = run(runs=1, seed=42)
        del res["observed_difficulty"]
        self.assertNotIn("## Observed difficulty index",
                         render_report(res))

    def test_cli_writes_observed_difficulty_to_results_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            argv = ["run_eval", "--runs", "3", "--seed", "42",
                    "--out-dir", tmp]
            with mock.patch.object(sys, "argv", argv):
                with redirect_stdout(io.StringIO()):
                    run_eval.main()
            with open(os.path.join(tmp, "results.json")) as f:
                res = json.load(f)
            self.assertEqual(res["observed_difficulty"]["runs"], 3)
            self.assertEqual(res["observed_difficulty"]["flagged_count"], 8)
            with open(os.path.join(tmp, "report.md")) as f:
                self.assertIn("## Observed difficulty index", f.read())


if __name__ == "__main__":
    unittest.main()
