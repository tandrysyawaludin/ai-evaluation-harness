"""Latency by outcome: mean / median latency for correct vs incorrect."""
import io
import json
import os
import statistics
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from evalharness import run_eval
from evalharness.metrics import latency_by_outcome
from evalharness.run_eval import _signed_ms_cell, render_report, run


def _record(latency_ms, correct):
    return {"latency_ms": latency_ms, "execution_correct": correct}


class TestLatencyByOutcome(unittest.TestCase):
    def test_mean_median_and_differences_on_known_values(self):
        records = ([_record(v, True) for v in (1.0, 2.0, 3.0, 4.0)]
                   + [_record(v, False) for v in (10.0, 20.0)])
        outcome = latency_by_outcome(records)
        self.assertEqual(outcome["correct"],
                         {"n": 4, "mean_ms": 2.5, "median_ms": 2.5})
        self.assertEqual(outcome["incorrect"],
                         {"n": 2, "mean_ms": 15.0, "median_ms": 15.0})
        self.assertEqual(outcome["incorrect_minus_correct_mean_ms"], 12.5)
        self.assertEqual(outcome["incorrect_minus_correct_median_ms"], 12.5)

    def test_fast_wrong_answers_give_negative_difference(self):
        records = [_record(8.0, True), _record(10.0, True),
                   _record(1.0, False), _record(2.0, False)]
        outcome = latency_by_outcome(records)
        self.assertEqual(outcome["incorrect_minus_correct_mean_ms"], -7.5)
        self.assertEqual(outcome["incorrect_minus_correct_median_ms"], -7.5)

    def test_median_resists_a_single_slow_failure(self):
        # One very slow failure moves the incorrect mean but not its
        # median: the mean/median pair is what separates "typical
        # failure is slow" from "one failure was very slow".
        records = ([_record(1.0, True)] * 3
                   + [_record(v, False) for v in (1.0, 1.0, 100.0)])
        outcome = latency_by_outcome(records)
        self.assertEqual(outcome["incorrect"]["median_ms"], 1.0)
        self.assertAlmostEqual(outcome["incorrect"]["mean_ms"], 34.0)
        self.assertEqual(outcome["incorrect_minus_correct_median_ms"], 0.0)
        self.assertAlmostEqual(
            outcome["incorrect_minus_correct_mean_ms"], 33.0)

    def test_all_correct_has_no_incorrect_latency(self):
        outcome = latency_by_outcome([_record(1.0, True),
                                      _record(3.0, True)])
        self.assertEqual(outcome["correct"]["n"], 2)
        self.assertEqual(outcome["incorrect"],
                         {"n": 0, "mean_ms": None, "median_ms": None})
        self.assertIsNone(outcome["incorrect_minus_correct_mean_ms"])
        self.assertIsNone(outcome["incorrect_minus_correct_median_ms"])

    def test_all_incorrect_has_no_correct_latency(self):
        outcome = latency_by_outcome([_record(2.0, False)])
        self.assertEqual(outcome["correct"],
                         {"n": 0, "mean_ms": None, "median_ms": None})
        self.assertEqual(outcome["incorrect"]["mean_ms"], 2.0)
        self.assertIsNone(outcome["incorrect_minus_correct_mean_ms"])

    def test_signed_cell_never_renders_negative_zero(self):
        self.assertEqual(_signed_ms_cell(-0.001), "+0.00 ms")
        self.assertEqual(_signed_ms_cell(-1.5), "-1.50 ms")
        self.assertEqual(_signed_ms_cell(None), "—")

    def test_empty_records(self):
        outcome = latency_by_outcome([])
        self.assertEqual(outcome["correct"]["n"], 0)
        self.assertEqual(outcome["incorrect"]["n"], 0)
        self.assertIsNone(outcome["incorrect_minus_correct_median_ms"])


class TestRunLatencyByOutcome(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.res = run(runs=1, seed=42)

    def test_run_carries_outcome_split_matching_records(self):
        for name in ("system_a", "system_b"):
            system = self.res["systems"][name]
            outcome = system["latency"]["by_outcome"]
            records = system["records"]
            for key, flag in (("correct", True), ("incorrect", False)):
                latencies = [r["latency_ms"] for r in records
                             if r["execution_correct"] is flag]
                self.assertEqual(outcome[key]["n"], len(latencies))
                if latencies:
                    self.assertAlmostEqual(outcome[key]["mean_ms"],
                                           statistics.fmean(latencies))
                    self.assertAlmostEqual(outcome[key]["median_ms"],
                                           statistics.median(latencies))
                else:
                    self.assertIsNone(outcome[key]["mean_ms"])
                    self.assertIsNone(outcome[key]["median_ms"])
            self.assertEqual(
                outcome["correct"]["n"] + outcome["incorrect"]["n"],
                system["n"])
            self.assertEqual(outcome["correct"]["n"], system["correct"])
            if outcome["incorrect"]["n"] and outcome["correct"]["n"]:
                self.assertAlmostEqual(
                    outcome["incorrect_minus_correct_mean_ms"],
                    outcome["incorrect"]["mean_ms"]
                    - outcome["correct"]["mean_ms"])
            else:
                self.assertIsNone(
                    outcome["incorrect_minus_correct_mean_ms"])

    def test_report_renders_outcome_table(self):
        report = render_report(self.res)
        self.assertIn("Latency by outcome", report)
        self.assertIn(
            "| System | Correct n | Correct mean | Correct median | "
            "Incorrect n | Incorrect mean | Incorrect median | "
            "Mean diff (incorrect − correct) | "
            "Median diff (incorrect − correct) |", report)
        self.assertIn("slow failures and fast wrong answers", report)
        for name in ("system_a", "system_b"):
            outcome = self.res["systems"][name]["latency"]["by_outcome"]
            self.assertIn(f"| {name} | {outcome['correct']['n']} | ",
                          report)
            if outcome["incorrect"]["n"] == 0:
                # No failures: dashes, never a 0.00 ms incorrect latency.
                self.assertIn(
                    f"| {name} | {outcome['correct']['n']} | ", report)
                row = next(line for line in report.splitlines()
                           if line.startswith(f"| {name} | "
                                              f"{outcome['correct']['n']} |")
                           and "Correct" not in line
                           and line.count("|") == 10)
                self.assertIn("| 0 | — | — | — | — |", row)

    def test_report_without_outcome_split_still_renders(self):
        # Results files written before this feature have no by_outcome.
        res = json.loads(json.dumps(self.res))
        for name in ("system_a", "system_b"):
            res["systems"][name]["latency"].pop("by_outcome")
        report = render_report(res)
        self.assertIn("## Latency", report)
        self.assertNotIn("Latency by outcome", report)

    def test_cli_writes_outcome_split_to_results_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            argv = ["run_eval", "--runs", "1", "--seed", "42",
                    "--out-dir", tmp]
            with mock.patch.object(sys, "argv", argv):
                out = io.StringIO()
                with redirect_stdout(out):
                    run_eval.main()
            with open(os.path.join(tmp, "results.json")) as f:
                res = json.load(f)
            for name in ("system_a", "system_b"):
                outcome = res["systems"][name]["latency"]["by_outcome"]
                self.assertEqual(
                    outcome["correct"]["n"] + outcome["incorrect"]["n"],
                    res["systems"][name]["n"])
            with open(os.path.join(tmp, "report.md")) as f:
                self.assertIn("Latency by outcome", f.read())
            self.assertIn("latency by outcome", out.getvalue())


if __name__ == "__main__":
    unittest.main()
