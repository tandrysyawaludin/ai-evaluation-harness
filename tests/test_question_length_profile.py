"""Question-length profile: word counts per difficulty and category."""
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
from evalharness.run_eval import (build_question_length_profile,
                                  question_word_count, render_report, run)


def _gold(*specs):
    """Gold items from (word_count, difficulty, category) triples."""
    return [{"id": f"q{i:03d}",
             "question": " ".join(["word"] * n) + "?",
             "category": cat, "difficulty": diff,
             "gold_sql": "SELECT 1"}
            for i, (n, diff, cat) in enumerate(specs, 1)]


class TestQuestionWordCount(unittest.TestCase):
    def test_tokens_with_alphanumerics_count(self):
        self.assertEqual(
            question_word_count("How many orders were placed?"), 5)
        # A date and a hyphenated term each stay one token.
        self.assertEqual(
            question_word_count(
                "Orders between 2025-05-01 and 2025-05-31?"), 5)
        self.assertEqual(question_word_count("first-quarter total"), 2)

    def test_punctuation_only_tokens_do_not_count(self):
        self.assertEqual(question_word_count("How many — orders?"), 3)
        self.assertEqual(question_word_count(""), 0)
        self.assertEqual(question_word_count(None), 0)
        self.assertEqual(question_word_count("?! ..."), 0)


class TestBuildQuestionLengthProfile(unittest.TestCase):
    def test_distribution_and_outliers_per_difficulty(self):
        gold = _gold(
            # easy: median 6, Q1 5, Q3 7, upper fence 10 -> 12 flags.
            *[(n, "easy", "counts") for n in (5, 5, 6, 6, 6, 7, 7, 12)],
            # hard: median 9, Q1 8, Q3 10, lower fence 5 -> 2 flags.
            *[(n, "hard", "values")
              for n in (2, 8, 8, 9, 9, 10, 10, 11)],
            # medium: only 3 questions, below the minimum group
            # size, so even the 20-word question is not flagged.
            *[(n, "medium", "counts") for n in (8, 9, 20)],
        )
        p = build_question_length_profile(gold)
        self.assertEqual(p["total_questions"], 19)
        self.assertEqual(list(p["by_difficulty"]),
                         ["easy", "medium", "hard"])
        easy = p["by_difficulty"]["easy"]
        self.assertEqual(easy["n"], 8)
        self.assertAlmostEqual(easy["mean_words"], 54 / 8)
        self.assertEqual(easy["median_words"], 6)
        self.assertEqual(easy["q1_words"], 5)
        self.assertEqual(easy["q3_words"], 7)
        self.assertEqual(easy["iqr_words"], 2)
        self.assertEqual(easy["lower_fence_words"], 2.0)
        self.assertEqual(easy["upper_fence_words"], 10.0)
        self.assertEqual(easy["min_words"], 5)
        self.assertEqual(easy["max_words"], 12)
        self.assertEqual(easy["word_count_counts"],
                         {"5": 2, "6": 3, "7": 2, "12": 1})
        self.assertEqual(easy["outlier_ids"], ["q008"])
        hard = p["by_difficulty"]["hard"]
        self.assertEqual(hard["lower_fence_words"], 5.0)
        self.assertEqual(hard["outlier_ids"], ["q009"])
        self.assertEqual(p["by_difficulty"]["medium"]["outlier_ids"],
                         [])
        self.assertEqual(p["outlier_count"], 2)
        self.assertEqual(p["long_outlier_count"], 1)
        self.assertEqual(p["short_outlier_count"], 1)
        long_outlier, short_outlier = p["outliers"]
        self.assertEqual(long_outlier["kind"], "long_for_difficulty")
        self.assertEqual(long_outlier["word_count"], 12)
        self.assertEqual(long_outlier["category"], "counts")
        self.assertEqual(short_outlier["kind"], "short_for_difficulty")
        self.assertEqual(short_outlier["difficulty_median_words"], 9)
        # Category summaries pool across difficulties.
        counts = p["by_category"]["counts"]
        self.assertEqual(counts["n"], 11)
        self.assertEqual(counts["max_words"], 20)
        self.assertEqual(p["by_category"]["values"]["n"], 8)
        self.assertEqual(sum(p["overall"]["word_count_counts"].values()),
                         19)
        # easy 6.75 -> medium 12.33 -> hard 8.375: not a rising ladder.
        self.assertFalse(p["mean_length_increases_with_difficulty"])

    def test_rising_ladder_and_single_rung(self):
        gold = _gold(*[(n, "easy", "a") for n in (5, 5, 6, 6)],
                     *[(n, "hard", "a") for n in (9, 9, 10, 10)])
        p = build_question_length_profile(gold)
        self.assertTrue(p["mean_length_increases_with_difficulty"])
        self.assertEqual(p["outliers"], [])
        single = build_question_length_profile(
            _gold((5, "easy", "a"), (6, "easy", "a")))
        self.assertIsNone(single["mean_length_increases_with_difficulty"])

    def test_zero_iqr_does_not_flag_one_word_difference(self):
        # Seven identical 8-word questions and one 9-word: the fence
        # sits at 8, but one word from the median is not an outlier.
        gold = _gold(*[(8, "easy", "a")] * 7, (9, "easy", "a"))
        p = build_question_length_profile(gold)
        self.assertEqual(p["by_difficulty"]["easy"]["iqr_words"], 0)
        self.assertEqual(p["outliers"], [])
        # Relaxing the deviation guard lets the fence speak.
        p2 = build_question_length_profile(
            gold, min_outlier_deviation_words=1)
        self.assertEqual([o["id"] for o in p2["outliers"]], ["q008"])

    def test_invalid_parameters_raise(self):
        with self.assertRaises(ValueError):
            build_question_length_profile([], outlier_iqr_factor=0)
        with self.assertRaises(ValueError):
            build_question_length_profile([], min_outlier_group_size=0)
        with self.assertRaises(ValueError):
            build_question_length_profile(
                [], min_outlier_deviation_words=-1)

    def test_empty_input(self):
        p = build_question_length_profile([])
        self.assertEqual(p["total_questions"], 0)
        self.assertEqual(p["overall"]["n"], 0)
        self.assertEqual(p["overall"]["mean_words"], 0.0)
        self.assertEqual(p["overall"]["word_count_counts"], {})
        self.assertEqual(p["by_difficulty"], {})
        self.assertEqual(p["by_category"], {})
        self.assertEqual(p["outliers"], [])
        self.assertIsNone(p["mean_length_increases_with_difficulty"])


class TestRunQuestionLengthProfile(unittest.TestCase):
    def test_run_carries_profile(self):
        res = run(runs=1, seed=42)
        p = res["question_length_profile"]
        self.assertEqual(p["total_questions"], res["gold_size"])
        self.assertEqual(len(p["questions"]), res["gold_size"])
        self.assertEqual(
            sum(v["n"] for v in p["by_difficulty"].values()),
            res["gold_size"])
        self.assertEqual(
            sum(v["n"] for v in p["by_category"].values()),
            res["gold_size"])

    def test_real_gold_set_lengths(self):
        p = run(runs=1, seed=42)["question_length_profile"]
        self.assertEqual(
            {d: v["n"] for d, v in p["by_difficulty"].items()},
            {"easy": 36, "medium": 4, "hard": 25})
        # The two 10-word easy questions sit above the easy fence
        # (Q1 7, Q3 8, upper fence 9.5); nothing else is flagged.
        self.assertEqual([o["id"] for o in p["outliers"]],
                         ["q043", "q044"])
        self.assertTrue(all(o["kind"] == "long_for_difficulty"
                            for o in p["outliers"]))
        self.assertEqual(p["by_difficulty"]["easy"]["upper_fence_words"],
                         9.5)
        # Medium questions (9-11 words, date ranges) average longer
        # than hard ones, so length does not track the ladder.
        self.assertGreater(p["by_difficulty"]["medium"]["mean_words"],
                           p["by_difficulty"]["hard"]["mean_words"])
        self.assertFalse(p["mean_length_increases_with_difficulty"])

    def test_report_renders_section(self):
        res = run(runs=1, seed=42)
        report = render_report(res)
        self.assertIn("## Question-length profile", report)
        self.assertIn("Outlier-length questions", report)
        self.assertIn("q043", report)
        self.assertIn("does not rise at every difficulty step", report)
        self.assertIn("count_by_date_range", report)

    def test_report_without_profile_omits_section(self):
        # Results files written before this feature have no key.
        res = run(runs=1, seed=42)
        del res["question_length_profile"]
        self.assertNotIn("## Question-length profile",
                         render_report(res))

    def test_cli_writes_profile_to_results_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            argv = ["run_eval", "--runs", "1", "--seed", "42",
                    "--out-dir", tmp]
            with mock.patch.object(sys, "argv", argv):
                with redirect_stdout(io.StringIO()) as out:
                    run_eval.main()
            with open(os.path.join(tmp, "results.json")) as f:
                p = json.load(f)["question_length_profile"]
            self.assertEqual(p["outlier_count"], 2)
            with open(os.path.join(tmp, "report.md")) as f:
                self.assertIn("## Question-length profile", f.read())
            self.assertIn("question length:", out.getvalue())


if __name__ == "__main__":
    unittest.main()
