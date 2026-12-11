"""Latency tail profile: p99, maximum and slowest questions per system."""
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
from evalharness.metrics import slowest_questions
from evalharness.run_eval import render_report, run
from evalharness.stats import latency_summary, percentile


def _record(qid, latency_ms, category="count_total", difficulty="easy"):
    return {"id": qid, "category": category, "difficulty": difficulty,
            "latency_ms": latency_ms}


class TestLatencyTailSummary(unittest.TestCase):
    def test_p99_and_max_on_a_known_distribution(self):
        values = [float(i) for i in range(1, 101)]
        summary = latency_summary(values)
        self.assertEqual(summary["p95_ms"], 95.0)
        self.assertEqual(summary["p99_ms"], 99.0)
        self.assertEqual(summary["max_ms"], 100.0)
        self.assertAlmostEqual(summary["mean_ms"], 50.5)

    def test_tail_matches_percentile_helper(self):
        values = [0.5, 0.6, 0.4, 1.2, 0.9, 0.7, 0.8, 0.55, 0.65, 0.75]
        summary = latency_summary(values)
        self.assertEqual(summary["p99_ms"], percentile(values, 99))
        self.assertEqual(summary["max_ms"], max(values))

    def test_tail_is_ordered_p95_p99_max(self):
        summary = latency_summary([0.1] * 90 + [1.0] * 9 + [10.0])
        self.assertLessEqual(summary["p95_ms"], summary["p99_ms"])
        self.assertLessEqual(summary["p99_ms"], summary["max_ms"])
        self.assertEqual(summary["max_ms"], 10.0)

    def test_empty_latencies_have_zero_tail(self):
        summary = latency_summary([])
        self.assertEqual(summary["p99_ms"], 0.0)
        self.assertEqual(summary["max_ms"], 0.0)

    def test_single_latency_is_its_own_tail(self):
        summary = latency_summary([2.5])
        self.assertEqual(summary["p95_ms"], 2.5)
        self.assertEqual(summary["p99_ms"], 2.5)
        self.assertEqual(summary["max_ms"], 2.5)


class TestSlowestQuestions(unittest.TestCase):
    def test_slowest_first_with_limit(self):
        records = [_record(f"q{i:03d}", float(i)) for i in range(1, 11)]
        slowest = slowest_questions(records)
        self.assertEqual([q["id"] for q in slowest],
                         ["q010", "q009", "q008", "q007", "q006"])
        self.assertEqual(slowest[0]["latency_ms"], 10.0)
        self.assertEqual(slowest[0]["category"], "count_total")
        self.assertEqual(slowest[0]["difficulty"], "easy")

    def test_ties_break_on_question_id(self):
        records = [_record("q002", 1.0), _record("q001", 1.0),
                   _record("q003", 0.5)]
        self.assertEqual([q["id"] for q in slowest_questions(records)],
                         ["q001", "q002", "q003"])

    def test_fewer_records_than_limit_and_empty(self):
        self.assertEqual(len(slowest_questions([_record("q001", 1.0)])), 1)
        self.assertEqual(slowest_questions([]), [])


class TestRunLatencyTail(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.res = run(runs=1, seed=42)

    def test_run_carries_tail_profile(self):
        for name in ("system_a", "system_b"):
            lat = self.res["systems"][name]["latency"]
            records = self.res["systems"][name]["records"]
            latencies = sorted(r["latency_ms"] for r in records)
            p99_index = math.ceil(0.99 * len(latencies)) - 1
            self.assertEqual(lat["p99_ms"], latencies[p99_index])
            self.assertEqual(lat["max_ms"], latencies[-1])
            self.assertLessEqual(lat["p95_ms"], lat["p99_ms"])
            self.assertLessEqual(lat["p99_ms"], lat["max_ms"])
            slowest = lat["slowest_questions"]
            self.assertEqual(len(slowest), 5)
            self.assertEqual(slowest[0]["latency_ms"], lat["max_ms"])
            self.assertEqual(
                [q["latency_ms"] for q in slowest],
                sorted((q["latency_ms"] for q in slowest), reverse=True))
            by_id = {r["id"]: r for r in records}
            for q in slowest:
                self.assertEqual(q["latency_ms"],
                                 by_id[q["id"]]["latency_ms"])
                self.assertEqual(q["category"], by_id[q["id"]]["category"])
                self.assertEqual(q["difficulty"],
                                 by_id[q["id"]]["difficulty"])

    def test_report_renders_tail_columns_and_slowest(self):
        report = render_report(self.res)
        self.assertIn("| System | Mean | Mean 95% bootstrap CI | p95 | "
                      "p99 | Max |", report)
        self.assertIn("a good mean cannot hide a bad tail", report)
        for name in ("system_a", "system_b"):
            lat = self.res["systems"][name]["latency"]
            self.assertIn(f"{lat['p99_ms']:.2f} ms | "
                          f"{lat['max_ms']:.2f} ms |", report)
            slowest = lat["slowest_questions"][0]
            self.assertIn(f"- {name} slowest: {slowest['id']} "
                          f"({slowest['category']}, "
                          f"{slowest['difficulty']}, "
                          f"{slowest['latency_ms']:.2f} ms)", report)

    def test_report_without_tail_profile_renders_dashes(self):
        # Results files written before this feature have no tail keys.
        res = json.loads(json.dumps(self.res))
        for name in ("system_a", "system_b"):
            lat = res["systems"][name]["latency"]
            lat.pop("p99_ms")
            lat.pop("max_ms")
            lat.pop("slowest_questions")
        report = render_report(res)
        self.assertIn("| system_a | ", report)
        self.assertIn("| — | — |", report)
        self.assertNotIn("slowest:", report)

    def test_cli_writes_tail_profile_to_results_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            argv = ["run_eval", "--runs", "1", "--seed", "42",
                    "--out-dir", tmp]
            with mock.patch.object(sys, "argv", argv):
                with redirect_stdout(io.StringIO()):
                    run_eval.main()
            with open(os.path.join(tmp, "results.json")) as f:
                res = json.load(f)
            for name in ("system_a", "system_b"):
                lat = res["systems"][name]["latency"]
                self.assertLessEqual(lat["p95_ms"], lat["p99_ms"])
                self.assertLessEqual(lat["p99_ms"], lat["max_ms"])
                self.assertEqual(len(lat["slowest_questions"]), 5)
                self.assertEqual(lat["slowest_questions"][0]["latency_ms"],
                                 lat["max_ms"])
            with open(os.path.join(tmp, "report.md")) as f:
                report = f.read()
            self.assertIn("p99 | Max", report)
            self.assertIn("slowest:", report)


if __name__ == "__main__":
    unittest.main()
