"""Per-category McNemar tests with Holm-Bonferroni correction."""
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
from evalharness.run_eval import (build_per_category_mcnemar,
                                  render_report, run)
from evalharness.stats import holm_bonferroni, mcnemar


def _item(i, category):
    return {"id": f"q{i}", "category": category}


def _rec(i, correct):
    return {"id": f"q{i}", "execution_correct": correct}


def _gold_records(spec):
    """spec: list of (category, a_correct, b_correct) per question."""
    gold = [_item(i, cat) for i, (cat, _, _) in enumerate(spec)]
    ra = [_rec(i, a) for i, (_, a, _) in enumerate(spec)]
    rb = [_rec(i, b) for i, (_, _, b) in enumerate(spec)]
    return gold, ra, rb


class TestHolmBonferroni(unittest.TestCase):
    def test_known_values_in_original_order(self):
        # Sorted: 0.01 x3 = 0.03, 0.03 x2 = 0.06, 0.04 x1 = 0.04,
        # then the running maximum lifts the last to 0.06 — a larger
        # raw p-value must never get a smaller adjusted one. The
        # result comes back in the input's order, not sorted order.
        self.assertEqual(holm_bonferroni([0.04, 0.01, 0.03]),
                         [0.06, 0.03, 0.06])

    def test_less_conservative_than_plain_bonferroni(self):
        # Bonferroni would give [0.02, 0.08]; Holm scales only the
        # smallest by m and leaves the largest alone.
        self.assertEqual(holm_bonferroni([0.01, 0.04]), [0.02, 0.04])

    def test_caps_at_one_and_handles_ties(self):
        self.assertEqual(holm_bonferroni([0.5, 0.5, 0.9]),
                         [1.0, 1.0, 1.0])
        self.assertEqual(holm_bonferroni([1.0, 1.0]), [1.0, 1.0])

    def test_empty_and_single(self):
        self.assertEqual(holm_bonferroni([]), [])
        self.assertEqual(holm_bonferroni([0.03]), [0.03])

    def test_adjusted_never_below_raw(self):
        raw = [0.001, 0.02, 0.02, 0.2, 0.7, 1.0]
        for p, adj in zip(raw, holm_bonferroni(raw)):
            self.assertGreaterEqual(adj, p)
            self.assertLessEqual(adj, 1.0)

    def test_rejects_p_outside_unit_interval(self):
        with self.assertRaises(ValueError):
            holm_bonferroni([0.01, 1.5])
        with self.assertRaises(ValueError):
            holm_bonferroni([-0.01])


class TestBuildPerCategoryMcNemar(unittest.TestCase):
    def test_counts_p_values_and_adjustment_match_stats(self):
        # "b_wins": B alone right on 8, A alone on 0.
        # "a_wins": A alone right on 6, B alone on 1.
        # "agrees": no discordant questions at all.
        spec = ([("b_wins", False, True)] * 8
                + [("a_wins", True, False)] * 6
                + [("a_wins", False, True)]
                + [("agrees", True, True)] * 3)
        gold, ra, rb = _gold_records(spec)
        out = build_per_category_mcnemar(gold, ra, rb)
        self.assertEqual(out["category_count"], 3)
        self.assertEqual(out["correction"], "holm-bonferroni")
        self.assertEqual(list(out["categories"]),
                         ["a_wins", "agrees", "b_wins"])
        # Raw p-values are exactly stats.mcnemar on the same flags,
        # and the adjusted ones exactly holm_bonferroni over the
        # alphabetical family — the table can never disagree with
        # the statistics helpers.
        flags = {"a_wins": ([1] * 6 + [0], [0] * 6 + [1]),
                 "agrees": ([1, 1, 1], [1, 1, 1]),
                 "b_wins": ([0] * 8, [1] * 8)}
        raw = [mcnemar(*flags[cat])["p_value"]
               for cat in ("a_wins", "agrees", "b_wins")]
        for cat, adj in zip(("a_wins", "agrees", "b_wins"),
                            holm_bonferroni(raw)):
            v = out["categories"][cat]
            self.assertEqual(v["p_value"],
                             mcnemar(*flags[cat])["p_value"])
            self.assertEqual(v["holm_adjusted_p_value"], adj)
        bw = out["categories"]["b_wins"]
        self.assertEqual((bw["n"], bw["b"], bw["c"], bw["discordant"]),
                         (8, 8, 0, 8))
        self.assertEqual(bw["favours"], "system_b")
        aw = out["categories"]["a_wins"]
        self.assertEqual((aw["b"], aw["c"]), (1, 6))
        self.assertEqual(aw["favours"], "system_a")
        ag = out["categories"]["agrees"]
        self.assertEqual((ag["discordant"], ag["p_value"],
                          ag["holm_adjusted_p_value"]), (0, 1.0, 1.0))
        self.assertEqual(ag["favours"], "neither")
        self.assertFalse(ag["significant_raw"])
        self.assertFalse(ag["significant_holm"])

    def test_correction_can_remove_raw_significance(self):
        # One category B sweeps 6-0 (raw p = 2/64 = 0.03125,
        # significant alone) inside a family of ten categories:
        # Holm scales it by 10, so it is no longer significant.
        # The nine agreeing categories still count toward the
        # family — they were tested too.
        spec = [("sweep", False, True)] * 6
        for k in range(9):
            spec += [(f"quiet_{k}", True, True)] * 2
        gold, ra, rb = _gold_records(spec)
        out = build_per_category_mcnemar(gold, ra, rb)
        sweep = out["categories"]["sweep"]
        self.assertEqual(sweep["p_value"], 0.03125)
        self.assertEqual(sweep["holm_adjusted_p_value"], 0.3125)
        self.assertTrue(sweep["significant_raw"])
        self.assertFalse(sweep["significant_holm"])
        self.assertEqual(out["significant_raw_categories"], ["sweep"])
        self.assertEqual(out["significant_holm_categories"], [])
        self.assertEqual(out["raw_significant_count"], 1)
        self.assertEqual(out["holm_significant_count"], 0)
        # The same sweep as the only category survives: family size
        # is what the correction charges for.
        gold, ra, rb = _gold_records([("sweep", False, True)] * 6)
        alone = build_per_category_mcnemar(gold, ra, rb)
        self.assertTrue(alone["categories"]["sweep"]
                        ["significant_holm"])

    def test_alpha_is_respected(self):
        gold, ra, rb = _gold_records([("sweep", False, True)] * 6)
        strict = build_per_category_mcnemar(gold, ra, rb, alpha=0.01)
        self.assertFalse(strict["categories"]["sweep"]
                         ["significant_raw"])
        with self.assertRaises(ValueError):
            build_per_category_mcnemar(gold, ra, rb, alpha=0.0)
        with self.assertRaises(ValueError):
            build_per_category_mcnemar(gold, ra, rb, alpha=1.0)

    def test_empty_gold_set(self):
        out = build_per_category_mcnemar([], [], [])
        self.assertEqual(out["category_count"], 0)
        self.assertEqual(out["categories"], {})
        self.assertEqual(out["significant_holm_categories"], [])

    def test_misaligned_or_mismatched_records_raise(self):
        gold, ra, rb = _gold_records([("a", True, True)] * 2)
        with self.assertRaises(ValueError):
            build_per_category_mcnemar(gold, ra[:1], rb)
        bad = [dict(ra[0]), {"id": "nope", "execution_correct": True}]
        with self.assertRaises(ValueError):
            build_per_category_mcnemar(gold, bad, rb)


class TestRunPerCategoryMcNemar(unittest.TestCase):
    def test_run_carries_corrected_per_category_tests(self):
        res = run(runs=1, seed=42)
        pcm = res["per_category_mcnemar"]
        self.assertEqual(pcm["category_count"], 20)
        self.assertEqual(pcm["alpha"], 0.05)
        # count_by_date_range: B alone right on all 10, raw
        # p = 2/1024; Holm scales the smallest of 20 by 20 and it
        # still clears 0.05 — the one category that survives.
        d = pcm["categories"]["count_by_date_range"]
        self.assertEqual((d["n"], d["b"], d["c"]), (10, 10, 0))
        self.assertEqual(d["p_value"], 0.001953125)
        self.assertEqual(d["holm_adjusted_p_value"], 0.0390625)
        self.assertTrue(d["significant_raw"])
        self.assertTrue(d["significant_holm"])
        # sum_quantity_by_side_symbol: raw p = 2/64 = 0.03125 is
        # significant uncorrected, but 19 x 0.03125 is not — the
        # correction doing exactly its job on the real gold set.
        s = pcm["categories"]["sum_quantity_by_side_symbol"]
        self.assertEqual(s["p_value"], 0.03125)
        self.assertEqual(s["holm_adjusted_p_value"], 0.59375)
        self.assertTrue(s["significant_raw"])
        self.assertFalse(s["significant_holm"])
        self.assertEqual(pcm["significant_raw_categories"],
                         ["count_by_date_range",
                          "sum_quantity_by_side_symbol"])
        self.assertEqual(pcm["significant_holm_categories"],
                         ["count_by_date_range"])
        self.assertEqual(pcm["raw_significant_count"], 2)
        self.assertEqual(pcm["holm_significant_count"], 1)
        # The breakdown sums to the headline McNemar counts.
        mc = res["comparison"]["mcnemar"]
        self.assertEqual(sum(v["b"] for v in pcm["categories"].values()),
                         mc["b"])
        self.assertEqual(sum(v["c"] for v in pcm["categories"].values()),
                         mc["c"])
        # Adjusted p-values never undercut the raw ones.
        for v in pcm["categories"].values():
            self.assertGreaterEqual(v["holm_adjusted_p_value"],
                                    v["p_value"])

    def test_report_renders_corrected_table(self):
        report = render_report(run(runs=1, seed=42))
        self.assertIn("## Per-category McNemar tests "
                      "(Holm–Bonferroni corrected)", report)
        self.assertIn("| Category | n | b (A wrong, B right) | "
                      "c (A right, B wrong) | Raw p | "
                      "Holm-adjusted p | "
                      "Significant after correction? |", report)
        self.assertIn("| count_by_date_range | 10 | 10 | 0 | "
                      "0.001953 | 0.03906 | yes |", report)
        self.assertIn("| sum_quantity_by_side_symbol | 6 | 6 | 0 | "
                      "0.03125 | 0.5938 | no |", report)
        self.assertIn("| avg_quantity | 1 | 0 | 0 | 1 | 1 | no |",
                      report)
        self.assertIn("2 of 20 categories are significant at "
                      "alpha = 0.05 before correction; **1 remains "
                      "significant after Holm–Bonferroni "
                      "correction**: count_by_date_range.", report)
        self.assertIn("Significant raw but not after correction: "
                      "sum_quantity_by_side_symbol", report)
        self.assertIn("11 categories have no discordant questions",
                      report)

    def test_report_without_per_category_mcnemar_still_renders(self):
        # Results files written before this feature have no
        # per_category_mcnemar key; the section is skipped, the
        # rest of the report is untouched.
        res = run(runs=1, seed=42)
        res.pop("per_category_mcnemar")
        report = render_report(res)
        self.assertNotIn("Per-category McNemar tests", report)
        self.assertIn("## Per-category accuracy", report)
        self.assertIn("## Exact-match gap by category", report)

    def test_cli_writes_corrected_tests_to_results_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            argv = ["run_eval", "--runs", "1", "--seed", "42",
                    "--out-dir", tmp]
            with mock.patch.object(sys, "argv", argv):
                out = io.StringIO()
                with redirect_stdout(out):
                    run_eval.main()
            self.assertIn("per-category McNemar (Holm-Bonferroni "
                          "over 20 categories, alpha=0.05): "
                          "2 significant raw, 1 after correction "
                          "(count_by_date_range)", out.getvalue())
            with open(os.path.join(tmp, "results.json")) as f:
                res = json.load(f)
            pcm = res["per_category_mcnemar"]
            self.assertEqual(pcm["holm_significant_count"], 1)
            self.assertEqual(
                pcm["categories"]["count_by_date_range"]
                ["holm_adjusted_p_value"], 0.0390625)
            with open(os.path.join(tmp, "report.md")) as f:
                report = f.read()
            self.assertIn("Holm-adjusted p", report)
            self.assertIn("| count_by_date_range | 10 | 10 | 0 | "
                          "0.001953 | 0.03906 | yes |", report)


if __name__ == "__main__":
    unittest.main()
