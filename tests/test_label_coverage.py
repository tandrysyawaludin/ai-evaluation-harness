"""Human-label coverage: per-category share of gold questions with labels."""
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
from evalharness.judge import build_human_labels
from evalharness.run_eval import build_label_coverage, render_report, run


def _gold(qid, category="count_total"):
    return {"id": qid, "category": category}


def _label(lid, category="count_total"):
    return {"id": lid, "category": category}


class TestBuildLabelCoverage(unittest.TestCase):
    def test_counts_share_and_status(self):
        gold = [_gold("q1", "count_total"), _gold("q2", "count_total"),
                _gold("q3", "count_total"), _gold("q4", "sum_value"),
                _gold("q5", "sum_value")]
        labels = [_label("h01", "count_total"), _label("h02", "count_total"),
                  _label("h03", "count_total"), _label("h04", "sum_value")]
        c = build_label_coverage(gold, labels)
        self.assertEqual(c["thin_threshold"], 3)
        # count_total: 3 labels for 3 questions, covered; sum_value:
        # 1 label for 2 questions, thin.
        self.assertEqual(c["categories"]["count_total"],
                         {"gold_questions": 3, "label_count": 3,
                          "share": 1.0, "status": "covered"})
        self.assertEqual(c["categories"]["sum_value"],
                         {"gold_questions": 2, "label_count": 1,
                          "share": 0.5, "status": "thin"})
        self.assertEqual(c["no_label_categories"], [])
        self.assertEqual(c["thin_categories"],
                         [{"category": "sum_value", "label_count": 1}])
        self.assertEqual(c["total_labels"], 4)
        self.assertEqual(c["total_gold_questions"], 5)
        self.assertAlmostEqual(c["overall_share"], 4 / 5)

    def test_no_label_categories_flagged(self):
        gold = [_gold("q1", "count_total"), _gold("q2", "sum_value"),
                _gold("q3", "sum_value")]
        labels = [_label("h01", "count_total")]
        c = build_label_coverage(gold, labels)
        self.assertEqual(c["no_label_categories"], ["sum_value"])
        self.assertEqual(c["categories"]["sum_value"]["status"], "none")
        self.assertEqual(c["categories"]["sum_value"]["share"], 0.0)

    def test_share_above_one_is_kept_not_capped(self):
        # A mirrored gold answer usually carries two labels (one
        # correct, one incorrect candidate), so a fully labelled
        # category scores above 1 — that is normal, not an error.
        gold = [_gold("q1", "count_total")]
        labels = [_label("h01"), _label("h02"), _label("h03")]
        c = build_label_coverage(gold, labels)
        self.assertEqual(c["categories"]["count_total"]["share"], 3.0)
        self.assertEqual(c["categories"]["count_total"]["status"], "covered")

    def test_custom_thin_threshold(self):
        gold = [_gold("q1", "count_total"), _gold("q2", "count_total")]
        labels = [_label("h01")]
        c = build_label_coverage(gold, labels, thin_threshold=1)
        self.assertEqual(c["thin_categories"], [])
        self.assertEqual(c["no_label_categories"], [])
        self.assertEqual(c["categories"]["count_total"]["status"], "covered")

    def test_labels_outside_gold_categories_are_out_of_scope(self):
        # The --category case: the run covers a subset of the gold set,
        # so labels mirroring questions outside that subset do not
        # count toward this run's coverage — and must not fail it.
        gold = [_gold("q1", "count_total")]
        labels = [_label("h01", "count_total"),
                  _label("h02", "sum_value"),
                  _label("h03", "sum_value")]
        c = build_label_coverage(gold, labels)
        self.assertEqual(c["total_labels"], 1)
        self.assertEqual(c["categories"]["count_total"]["label_count"], 1)

    def test_empty_labels(self):
        gold = [_gold("q1", "count_total"), _gold("q2", "sum_value")]
        c = build_label_coverage(gold, [])
        self.assertEqual(c["no_label_categories"],
                         ["count_total", "sum_value"])
        self.assertEqual(c["total_labels"], 0)
        self.assertEqual(c["overall_share"], 0.0)

    def test_empty_gold(self):
        c = build_label_coverage([], [_label("h01")])
        self.assertEqual(c["categories"], {})
        self.assertEqual(c["no_label_categories"], [])
        self.assertEqual(c["thin_categories"], [])
        self.assertEqual(c["total_labels"], 0)
        self.assertEqual(c["total_gold_questions"], 0)
        self.assertEqual(c["overall_share"], 0.0)


class TestRunLabelCoverage(unittest.TestCase):
    def test_run_carries_label_coverage(self):
        res = run(runs=1, seed=42)
        c = res["label_coverage"]
        self.assertEqual(c["thin_threshold"], 3)
        self.assertEqual(c["total_labels"], 48)
        self.assertEqual(c["total_gold_questions"], res["gold_size"])
        self.assertAlmostEqual(c["overall_share"], 48 / res["gold_size"])
        # Every label is counted in the full run: no label's category
        # falls outside the gold set.
        self.assertEqual(
            sum(v["label_count"] for v in c["categories"].values()), 48)
        # Every category's counts add up to the gold set.
        self.assertEqual(
            sum(v["gold_questions"] for v in c["categories"].values()),
            res["gold_size"])

    def test_real_gold_set_has_unlabelled_categories(self):
        # Four categories have no labels at all — the judge's
        # calibration says nothing about those kinds of questions.
        # The date-range category is the worst of them: the largest
        # category in the gold set, with zero labels.
        res = run(runs=1, seed=42)
        c = res["label_coverage"]
        self.assertEqual(c["no_label_categories"],
                         ["avg_quantity_by_side", "count_by_date_range",
                          "sum_quantity_filled_by_symbol",
                          "sum_value_by_country"])
        date_range = c["categories"]["count_by_date_range"]
        self.assertEqual(date_range["gold_questions"], 10)
        self.assertEqual(date_range["label_count"], 0)
        self.assertEqual(date_range["status"], "none")

    def test_real_gold_set_thin_categories(self):
        res = run(runs=1, seed=42)
        c = res["label_coverage"]
        self.assertEqual(
            [(t["category"], t["label_count"]) for t in c["thin_categories"]],
            [("distinct_count", 2), ("sum_quantity_by_side_symbol", 2),
             ("sum_value_by_side", 2), ("top_symbol_by_value", 1),
             ("top_symbol_by_volume", 1)])
        # The best-covered category: count_total carries 7 labels for
        # 4 questions (three mirrored answers x two candidates, plus
        # one extra wording case).
        count_total = c["categories"]["count_total"]
        self.assertEqual(count_total["gold_questions"], 4)
        self.assertEqual(count_total["label_count"], 7)
        self.assertAlmostEqual(count_total["share"], 7 / 4)
        self.assertEqual(count_total["status"], "covered")

    def test_checked_in_labels_match_generator_categories(self):
        with open(os.path.join(os.path.dirname(__file__), "..",
                               "data", "human_labels.jsonl")) as f:
            checked = [json.loads(line) for line in f]
        generated = {l["id"]: l for l in build_human_labels()}
        self.assertEqual(len(checked), len(generated))
        for item in checked:
            self.assertEqual(item["category"],
                             generated[item["id"]]["category"], item["id"])

    def test_report_renders_label_coverage_section(self):
        res = run(runs=1, seed=42)
        report = render_report(res)
        self.assertIn("## Human-label coverage by category", report)
        c = res["label_coverage"]
        n_none = len(c["no_label_categories"])
        n_thin = len(c["thin_categories"])
        n_cats = len(c["categories"])
        self.assertIn(
            f"Coverage: {n_cats - n_none - n_thin} of {n_cats} "
            f"categories have at least 3 labels, {n_thin} thin, "
            f"{n_none} with no labels — 48 labels for "
            f"{res['gold_size']} gold questions", report)
        self.assertIn("No labels at all: avg_quantity_by_side "
                      "(2 gold questions), count_by_date_range "
                      "(10 gold questions)", report)
        self.assertIn("Thin: distinct_count (2)", report)
        self.assertIn("| count_by_date_range | 10 | 0 | 0.00 | "
                      "⚠ no labels |", report)
        self.assertIn("| count_total | 4 | 7 | 1.75 | ✓ |", report)

    def test_report_without_label_coverage_omits_section(self):
        # Results files written before this feature have no key.
        res = run(runs=1, seed=42)
        del res["label_coverage"]
        self.assertNotIn("## Human-label coverage by category",
                         render_report(res))

    def test_cli_writes_label_coverage_to_results_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            argv = ["run_eval", "--runs", "1", "--seed", "42",
                    "--out-dir", tmp]
            with mock.patch.object(sys, "argv", argv):
                with redirect_stdout(io.StringIO()):
                    run_eval.main()
            with open(os.path.join(tmp, "results.json")) as f:
                res = json.load(f)
            c = res["label_coverage"]
            self.assertEqual(c["total_labels"], 48)
            self.assertEqual(c["no_label_categories"],
                             ["avg_quantity_by_side", "count_by_date_range",
                              "sum_quantity_filled_by_symbol",
                              "sum_value_by_country"])
            with open(os.path.join(tmp, "report.md")) as f:
                self.assertIn("## Human-label coverage by category",
                              f.read())


if __name__ == "__main__":
    unittest.main()
