"""System-vs-system agreement: raw agreement and Cohen's kappa between
the two systems' correctness, with the constant-marginal collapse
flagged."""
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from evalharness import run_eval, stats
from evalharness.run_eval import render_report, run


class TestSystemAgreement(unittest.TestCase):
    def test_hand_computed_kappa(self):
        # Pairs: 3 both correct, 3 both wrong, 1 A only, 1 B only.
        # Agreement 6/8; both accuracies 4/8, so expected agreement
        # is 0.5 and kappa = (0.75 - 0.5) / 0.5 = 0.5.
        a = [1, 1, 1, 0, 0, 0, 1, 0]
        b = [1, 1, 0, 0, 0, 1, 1, 0]
        sa = stats.system_agreement(a, b)
        self.assertEqual(sa["n"], 8)
        self.assertEqual((sa["both_correct"], sa["both_wrong"],
                          sa["a_only"], sa["b_only"]), (3, 3, 1, 1))
        self.assertAlmostEqual(sa["agreement"], 0.75)
        self.assertAlmostEqual(sa["expected_agreement"], 0.5)
        self.assertAlmostEqual(sa["cohens_kappa"], 0.5)
        self.assertFalse(sa["constant_marginal"])
        self.assertEqual(sa["constant_systems"], [])
        json.dumps(sa, allow_nan=False)

    def test_perfect_system_collapses_kappa_to_zero(self):
        # The current gold set's shape: A 29/65, B 65/65. Agreement
        # equals expected agreement, so kappa is exactly 0 even
        # though B never fails where A fails — the flag, not the
        # kappa, is the readable signal, with both_wrong = 0.
        a = [1] * 29 + [0] * 36
        b = [1] * 65
        sa = stats.system_agreement(a, b)
        self.assertEqual((sa["both_correct"], sa["both_wrong"],
                          sa["a_only"], sa["b_only"]), (29, 0, 0, 36))
        self.assertAlmostEqual(sa["agreement"], 29 / 65)
        self.assertAlmostEqual(sa["expected_agreement"], 29 / 65)
        self.assertEqual(sa["cohens_kappa"], 0.0)
        self.assertTrue(sa["constant_marginal"])
        self.assertEqual(sa["constant_systems"], ["system_b"])

    def test_always_wrong_system_collapses_kappa_to_zero(self):
        # A never correct, B correct half the time: agreement is the
        # both-wrong half, expected agreement is the same half.
        sa = stats.system_agreement([0, 0, 0, 0], [1, 1, 0, 0])
        self.assertEqual(sa["both_wrong"], 2)
        self.assertAlmostEqual(sa["agreement"], 0.5)
        self.assertAlmostEqual(sa["expected_agreement"], 0.5)
        self.assertEqual(sa["cohens_kappa"], 0.0)
        self.assertTrue(sa["constant_marginal"])
        self.assertEqual(sa["constant_systems"], ["system_a"])

    def test_both_perfect_kappa_undefined(self):
        # Expected agreement 1: kappa is 0/0, reported as None —
        # not a conventional 1.0 claiming measured agreement.
        sa = stats.system_agreement([1, 1, 1], [1, 1, 1])
        self.assertAlmostEqual(sa["agreement"], 1.0)
        self.assertAlmostEqual(sa["expected_agreement"], 1.0)
        self.assertIsNone(sa["cohens_kappa"])
        self.assertTrue(sa["constant_marginal"])
        self.assertEqual(sa["constant_systems"],
                         ["system_a", "system_b"])
        self.assertEqual(sa["both_wrong"], 0)
        json.dumps(sa, allow_nan=False)

    def test_both_always_wrong_kappa_undefined(self):
        sa = stats.system_agreement([0, 0], [0, 0])
        self.assertAlmostEqual(sa["agreement"], 1.0)
        self.assertIsNone(sa["cohens_kappa"])
        self.assertEqual(sa["both_wrong"], 2)
        self.assertEqual(sa["constant_systems"],
                         ["system_a", "system_b"])

    def test_opposite_constants_kappa_defined_zero(self):
        # A always right, B always wrong: no agreement, none
        # expected, kappa a defined 0 — still constant marginals.
        sa = stats.system_agreement([1, 1, 1], [0, 0, 0])
        self.assertAlmostEqual(sa["agreement"], 0.0)
        self.assertAlmostEqual(sa["expected_agreement"], 0.0)
        self.assertEqual(sa["cohens_kappa"], 0.0)
        self.assertEqual(sa["constant_systems"],
                         ["system_a", "system_b"])

    def test_worse_than_chance_kappa_negative(self):
        # Mostly discordant with balanced marginals: agreement 2/8
        # against 0.5 expected gives kappa -0.5.
        a = [1, 1, 1, 0, 0, 0, 1, 0]
        b = [0, 0, 1, 1, 1, 0, 0, 1]
        sa = stats.system_agreement(a, b)
        self.assertAlmostEqual(sa["agreement"], 0.25)
        self.assertAlmostEqual(sa["cohens_kappa"], -0.5)
        self.assertFalse(sa["constant_marginal"])

    def test_empty_and_mismatched_inputs(self):
        sa = stats.system_agreement([], [])
        self.assertEqual(sa["n"], 0)
        self.assertIsNone(sa["cohens_kappa"])
        self.assertFalse(sa["constant_marginal"])
        json.dumps(sa, allow_nan=False)
        with self.assertRaises(ValueError):
            stats.system_agreement([1, 0], [1])


class TestRunSystemAgreement(unittest.TestCase):
    def test_run_carries_agreement_matching_win_loss(self):
        res = run(runs=1, seed=42)
        sa = res["comparison"]["system_agreement"]
        counts = res["comparison"]["win_loss"]["counts"]
        mc = res["comparison"]["mcnemar"]
        self.assertEqual(sa["n"], res["gold_size"])
        self.assertEqual(sa["both_correct"], counts["both_correct"])
        self.assertEqual(sa["both_wrong"], counts["both_wrong"])
        self.assertEqual((sa["b_only"], sa["a_only"]),
                         (mc["b"], mc["c"]))
        # Known headline numbers: A 29/65, B a perfect 65/65 — the
        # constant-marginal case, kappa collapsed to 0.
        self.assertEqual((sa["both_correct"], sa["both_wrong"]),
                         (29, 0))
        self.assertAlmostEqual(sa["agreement"], 29 / 65)
        self.assertEqual(sa["cohens_kappa"], 0.0)
        self.assertTrue(sa["constant_marginal"])
        self.assertEqual(sa["constant_systems"], ["system_b"])

    def test_report_flags_constant_marginal(self):
        report = render_report(run(runs=1, seed=42))
        self.assertIn("System-vs-system agreement: raw agreement "
                      "**44.6%** (29/65: 29 both correct, 0 both "
                      "wrong, 36 B only, 0 A only)", report)
        self.assertIn("Cohen's kappa = **0.000**", report)
        self.assertIn("⚠ Constant marginal: system_b is correct on "
                      "every question, so kappa collapses to 0", report)
        self.assertIn("both-wrong count (0)", report)
        # It sits inside the paired-comparison section, before the
        # win/loss table.
        self.assertLess(report.index("System-vs-system agreement"),
                        report.index("## Per-question win/loss"))

    def test_report_renders_undefined_and_plain_kappa(self):
        res = run(runs=1, seed=42)
        res["comparison"]["system_agreement"] = (
            stats.system_agreement([1, 1, 1], [1, 1, 1]))
        report = render_report(res)
        self.assertIn("Cohen's kappa is **undefined**", report)
        self.assertIn("system_a is correct on every question; "
                      "system_b is correct on every question", report)
        res["comparison"]["system_agreement"] = (
            stats.system_agreement([1, 1, 1, 0, 0, 0, 1, 0],
                                   [1, 1, 0, 0, 0, 1, 1, 0]))
        report = render_report(res)
        self.assertIn("Cohen's kappa = **0.500**", report)
        self.assertNotIn("Constant marginal", report)
        self.assertIn("The 3 both-wrong questions are shared "
                      "failures", report)

    def test_report_without_agreement_omits_lines(self):
        # Results files written before this feature have no
        # system_agreement.
        res = run(runs=1, seed=42)
        del res["comparison"]["system_agreement"]
        report = render_report(res)
        self.assertNotIn("System-vs-system agreement", report)
        self.assertIn("McNemar's test", report)

    def test_cli_writes_agreement_to_results_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            argv = ["run_eval", "--runs", "1", "--seed", "42",
                    "--out-dir", tmp]
            with mock.patch.object(sys, "argv", argv):
                out = io.StringIO()
                with redirect_stdout(out):
                    run_eval.main()
            with open(os.path.join(tmp, "results.json")) as f:
                res = json.load(f)
            sa = res["comparison"]["system_agreement"]
            self.assertEqual(sa["n"], 65)
            self.assertTrue(sa["constant_marginal"])
            self.assertEqual(sa["cohens_kappa"], 0.0)
            with open(os.path.join(tmp, "report.md")) as f:
                self.assertIn("System-vs-system agreement", f.read())
            self.assertIn("system agreement: raw 44.6%", out.getvalue())
            self.assertIn("constant marginal: system_b",
                          out.getvalue())


if __name__ == "__main__":
    unittest.main()
