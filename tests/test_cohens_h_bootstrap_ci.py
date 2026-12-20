"""Bootstrap CI for Cohen's h: paired resampling interval."""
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


def _nested(n, a_correct, b_correct):
    a = [1] * a_correct + [0] * (n - a_correct)
    b = [1] * b_correct + [0] * (n - b_correct)
    return a, b


class TestBootstrapCohensHCi(unittest.TestCase):
    def test_headline_interval_is_ordered_and_wholly_large(self):
        # The current gold set's shape: A 29/65, B 65/65, h = +1.679.
        a, b = _nested(65, 29, 65)
        lo, hi = stats.bootstrap_cohens_h_ci(a, b)
        self.assertLess(lo, hi)
        # The point estimate sits inside its interval, and even the
        # lower bound stays in Cohen's "large" band (>= 0.8), so the
        # magnitude label is not a small-sample artefact.
        h = stats.paired_effect_size(a, b)["cohens_h"]
        self.assertLessEqual(lo, h)
        self.assertLessEqual(h, hi)
        self.assertGreaterEqual(lo, 0.8)

    def test_seeded_and_reproducible(self):
        a, b = _nested(65, 29, 65)
        self.assertEqual(stats.bootstrap_cohens_h_ci(a, b),
                         stats.bootstrap_cohens_h_ci(a, b))

    def test_identical_systems_give_a_zero_width_interval(self):
        # Paired resampling: when both systems agree on every
        # question, every replicate has equal accuracies, so h is
        # 0 in all of them. Resampling the systems independently
        # would invent discordance and a spuriously wide interval.
        flags = [1, 0, 1, 1, 0, 0, 1, 0]
        self.assertEqual(stats.bootstrap_cohens_h_ci(flags, flags),
                         (0.0, 0.0))

    def test_equal_accuracies_with_discordance_straddle_zero(self):
        # Equal accuracies but every question discordant: the
        # interval must reach across zero, unlike the identical-
        # systems case above — the pairing is what separates them.
        a = [1, 0] * 25
        b = [0, 1] * 25
        lo, hi = stats.bootstrap_cohens_h_ci(a, b)
        self.assertLess(lo, 0.0)
        self.assertGreater(hi, 0.0)

    def test_b_worse_interval_is_wholly_negative(self):
        a, b = _nested(100, 80, 40)
        lo, hi = stats.bootstrap_cohens_h_ci(a, b)
        self.assertLess(hi, 0.0)
        self.assertLess(lo, hi)

    def test_interval_narrows_as_the_gold_set_grows(self):
        # Same accuracies (50% vs 80%), ten times the questions:
        # the interval must shrink, roughly with sqrt(n).
        a_small, b_small = _nested(30, 15, 24)
        a_big, b_big = a_small * 10, b_small * 10
        lo_s, hi_s = stats.bootstrap_cohens_h_ci(a_small, b_small)
        lo_b, hi_b = stats.bootstrap_cohens_h_ci(a_big, b_big)
        self.assertLess(hi_b - lo_b, hi_s - lo_s)
        # Both intervals cover the same point estimate.
        h = stats.paired_effect_size(a_small, b_small)["cohens_h"]
        self.assertLessEqual(lo_b, h)
        self.assertLessEqual(h, hi_b)

    def test_empty_and_mismatched_inputs(self):
        self.assertEqual(stats.bootstrap_cohens_h_ci([], []), (0.0, 0.0))
        with self.assertRaises(ValueError):
            stats.bootstrap_cohens_h_ci([1, 0], [1])


class TestRunCohensHCi(unittest.TestCase):
    def test_run_carries_ci_matching_the_paired_flags(self):
        res = run(runs=1, seed=42)
        es = res["comparison"]["effect_size"]
        a_flags = [int(r["execution_correct"])
                   for r in res["systems"]["system_a"]["records"]]
        b_flags = [int(r["execution_correct"])
                   for r in res["systems"]["system_b"]["records"]]
        self.assertEqual(tuple(es["cohens_h_bootstrap_95ci"]),
                         stats.bootstrap_cohens_h_ci(a_flags, b_flags))
        lo, hi = es["cohens_h_bootstrap_95ci"]
        self.assertLessEqual(lo, es["cohens_h"])
        self.assertLessEqual(es["cohens_h"], hi)
        # Strict JSON, no infinities.
        json.dumps(es, allow_nan=False)

    def test_report_renders_ci_next_to_h(self):
        res = run(runs=1, seed=42)
        lo, hi = res["comparison"]["effect_size"][
            "cohens_h_bootstrap_95ci"]
        report = render_report(res)
        self.assertIn(
            f"paired bootstrap 95% CI is [{lo:+.3f}, {hi:+.3f}]",
            report)
        self.assertIn("the whole interval is above zero", report)
        # It sits with the effect size, before the win/loss table.
        self.assertLess(report.index("paired bootstrap 95% CI is"),
                        report.index("## Per-question win/loss"))

    def test_report_without_ci_still_renders_h(self):
        # Results files written before this feature have an
        # effect_size with no cohens_h_bootstrap_95ci.
        res = run(runs=1, seed=42)
        del res["comparison"]["effect_size"]["cohens_h_bootstrap_95ci"]
        report = render_report(res)
        self.assertIn("Cohen's h = **+1.679** (large", report)
        self.assertNotIn("paired bootstrap 95% CI is", report)

    def test_cli_writes_ci_to_results_json_and_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            argv = ["run_eval", "--runs", "1", "--seed", "42",
                    "--out-dir", tmp]
            with mock.patch.object(sys, "argv", argv):
                out = io.StringIO()
                with redirect_stdout(out):
                    run_eval.main()
            with open(os.path.join(tmp, "results.json")) as f:
                res = json.load(f)
            lo, hi = res["comparison"]["effect_size"][
                "cohens_h_bootstrap_95ci"]
            self.assertLess(lo, hi)
            with open(os.path.join(tmp, "report.md")) as f:
                self.assertIn("paired bootstrap 95% CI is", f.read())
            self.assertIn("paired bootstrap 95% CI", out.getvalue())


if __name__ == "__main__":
    unittest.main()
