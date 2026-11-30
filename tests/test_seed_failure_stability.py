"""Stable vs seed-dependent failures across DB seeds."""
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
from evalharness.run_eval import (build_seed_failure_stability,
                                  render_report, run)


def _gold(ids):
    return [{"id": qid, "category": "count", "difficulty": "easy"}
            for qid in ids]


def _fake_seed_result(records_a, records_b):
    """One seed's result from explicit (id, execution_correct) pairs
    per system, so misaligned ids can be built too."""
    def records(spec):
        return [{"id": qid, "category": "count", "difficulty": "easy",
                 "execution_correct": ok} for qid, ok in spec]
    return {"systems": {
        "system_a": {"records": records(records_a)},
        "system_b": {"records": records(records_b)},
    }}


class TestBuildSeedFailureStability(unittest.TestCase):
    def test_stable_vs_seed_dependent_classification(self):
        ids = ["q1", "q2", "q3", "q4"]
        gold = _gold(ids)
        per_seed = {
            # q1 fails under both seeds for A (stable); q2 under one
            # only (seed-dependent); q3 passes everywhere for A.
            # For B: q2 fails under both (stable), q4 under one only.
            42: _fake_seed_result(
                [("q1", False), ("q2", False), ("q3", True), ("q4", True)],
                [("q1", True), ("q2", False), ("q3", True), ("q4", False)]),
            1234: _fake_seed_result(
                [("q1", False), ("q2", True), ("q3", True), ("q4", True)],
                [("q1", True), ("q2", False), ("q3", True), ("q4", True)]),
        }
        stab = build_seed_failure_stability(per_seed, gold)
        self.assertEqual(stab["seeds"], [42, 1234])
        a = stab["systems"]["system_a"]
        self.assertEqual(a["stable_failure_count"], 1)
        self.assertEqual(a["stable_failure_ids"], ["q1"])
        self.assertEqual(a["seed_dependent_failure_count"], 1)
        self.assertEqual(a["seed_dependent_failure_ids"], ["q2"])
        b = stab["systems"]["system_b"]
        self.assertEqual(b["stable_failure_ids"], ["q2"])
        self.assertEqual(b["seed_dependent_failure_ids"], ["q4"])
        # q3 passes everywhere for both systems: omitted entirely.
        self.assertEqual(stab["total_questions_with_any_failure"], 3)
        self.assertEqual([q["id"] for q in stab["questions"]],
                         ["q1", "q2", "q4"])
        # Questions carrying a stable failure lead, in id order.
        by_id = {q["id"]: q for q in stab["questions"]}
        self.assertEqual(by_id["q1"]["system_a"]["status"],
                         "stable_failure")
        self.assertEqual(by_id["q1"]["system_a"]["failing_seeds"],
                         [42, 1234])
        self.assertEqual(by_id["q1"]["system_b"]["status"], "passing")
        self.assertEqual(by_id["q1"]["system_b"]["failing_seeds"], [])
        self.assertEqual(by_id["q2"]["system_a"]["status"],
                         "seed_dependent_failure")
        self.assertEqual(by_id["q2"]["system_a"]["failing_seeds"], [42])
        self.assertEqual(by_id["q2"]["system_b"]["status"],
                         "stable_failure")
        self.assertEqual(by_id["q4"]["system_b"]["failing_seeds"], [42])
        self.assertEqual(by_id["q4"]["system_a"]["status"], "passing")

    def test_three_seeds_partial_failure_is_seed_dependent(self):
        ids = ["q1", "q2"]
        gold = _gold(ids)
        per_seed = {
            1: _fake_seed_result([("q1", False), ("q2", False)],
                                 [("q1", True), ("q2", True)]),
            2: _fake_seed_result([("q1", False), ("q2", True)],
                                 [("q1", True), ("q2", True)]),
            3: _fake_seed_result([("q1", False), ("q2", True)],
                                 [("q1", True), ("q2", True)]),
        }
        stab = build_seed_failure_stability(per_seed, gold)
        # q1 fails under all three seeds: stable. q2 under one of
        # three: seed-dependent, not stable.
        self.assertEqual(
            stab["systems"]["system_a"]["stable_failure_ids"], ["q1"])
        self.assertEqual(
            stab["systems"]["system_a"]["seed_dependent_failure_ids"],
            ["q2"])

    def test_no_failures_is_empty(self):
        ids = ["q1", "q2"]
        gold = _gold(ids)
        per_seed = {
            42: _fake_seed_result([("q1", True), ("q2", True)],
                                  [("q1", True), ("q2", True)]),
            1234: _fake_seed_result([("q1", True), ("q2", True)],
                                    [("q1", True), ("q2", True)]),
        }
        stab = build_seed_failure_stability(per_seed, gold)
        self.assertEqual(stab["questions"], [])
        self.assertEqual(stab["total_questions_with_any_failure"], 0)
        for name in ("system_a", "system_b"):
            self.assertEqual(stab["systems"][name]["stable_failure_count"],
                             0)
            self.assertEqual(
                stab["systems"][name]["seed_dependent_failure_count"], 0)

    def test_misaligned_records_rejected(self):
        ids = ["q1", "q2"]
        gold = _gold(ids)
        per_seed = {
            42: _fake_seed_result([("q1", True), ("q2", True)],
                                  [("q1", True), ("q2", True)]),
            1234: _fake_seed_result([("q1", True), ("qX", True)],
                                    [("q1", True), ("q2", True)]),
        }
        with self.assertRaises(ValueError):
            build_seed_failure_stability(per_seed, gold)

    def test_count_mismatch_rejected(self):
        ids = ["q1", "q2"]
        gold = _gold(ids)
        per_seed = {
            42: _fake_seed_result([("q1", True), ("q2", True)],
                                  [("q1", True), ("q2", True)]),
            1234: _fake_seed_result([("q1", True)],
                                    [("q1", True), ("q2", True)]),
        }
        with self.assertRaises(ValueError):
            build_seed_failure_stability(per_seed, gold)

    def test_empty_seeds_rejected(self):
        with self.assertRaises(ValueError):
            build_seed_failure_stability({}, _gold(["q1"]))


class TestRunWithFailureStability(unittest.TestCase):
    def test_two_seed_run_reports_failure_stability(self):
        res = run(runs=1, seeds=(42, 1234))
        stab = res["seed_failure_stability"]
        self.assertIsNotNone(stab)
        self.assertEqual(stab["seeds"], [42, 1234])
        # system_b is 100% on both seeds: no failures of either kind.
        b = stab["systems"]["system_b"]
        self.assertEqual(b["stable_failure_count"], 0)
        self.assertEqual(b["seed_dependent_failure_count"], 0)
        # system_a's stable + seed-dependent failures are exactly the
        # questions failing under at least one seed; check against the
        # primary seed's own records for the stable part.
        a = stab["systems"]["system_a"]
        primary_failures = {
            r["id"] for r in res["systems"]["system_a"]["records"]
            if not r["execution_correct"]}
        self.assertTrue(set(a["stable_failure_ids"]) <= primary_failures)
        self.assertEqual(
            a["stable_failure_count"]
            + a["seed_dependent_failure_count"],
            stab["total_questions_with_any_failure"])
        for q in stab["questions"]:
            self.assertEqual(q["system_b"]["status"], "passing")
            self.assertIn(q["system_a"]["status"],
                          ("stable_failure", "seed_dependent_failure"))

    def test_single_seed_run_has_no_failure_stability(self):
        res = run(runs=1, seed=42)
        self.assertIsNone(res["seed_failure_stability"])


class TestReportAndCli(unittest.TestCase):
    def test_report_renders_failure_stability_section(self):
        res = run(runs=1, seeds=(42, 1234))
        report = render_report(res)
        self.assertIn("## Stable vs seed-dependent failures", report)
        stab = res["seed_failure_stability"]
        self.assertIn("stable failure", report)
        if stab["questions"]:
            self.assertIn(stab["questions"][0]["id"], report)

    def test_report_without_failure_stability_omits_section(self):
        res = run(runs=1, seed=42)
        self.assertNotIn("## Stable vs seed-dependent failures",
                         render_report(res))

    def test_cli_seeds_flag_writes_failure_stability(self):
        with tempfile.TemporaryDirectory() as tmp:
            argv = ["run_eval", "--runs", "1", "--seeds", "42", "1234",
                    "--out-dir", tmp]
            with mock.patch.object(sys, "argv", argv):
                with redirect_stdout(io.StringIO()):
                    run_eval.main()
            with open(os.path.join(tmp, "results.json")) as f:
                res = json.load(f)
            self.assertIsNotNone(res["seed_failure_stability"])
            self.assertEqual(res["seed_failure_stability"]["seeds"],
                             [42, 1234])
            with open(os.path.join(tmp, "report.md")) as f:
                self.assertIn("## Stable vs seed-dependent failures",
                              f.read())


if __name__ == "__main__":
    unittest.main()
