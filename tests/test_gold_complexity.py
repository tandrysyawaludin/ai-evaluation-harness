"""Gold SQL complexity profile: joins / filters / aggregates per question."""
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
from evalharness.run_eval import (build_gold_complexity, profile_gold_sql,
                                  render_report, run)


def _gold(qid, question, sql, category="count_total", difficulty="easy"):
    return {"id": qid, "question": question, "gold_sql": sql,
            "category": category, "difficulty": difficulty}


class TestProfileGoldSql(unittest.TestCase):
    def test_plain_count_has_one_aggregate_and_nothing_else(self):
        self.assertEqual(profile_gold_sql("SELECT COUNT(*) FROM orders"),
                         {"joins": 0, "filters": 0, "aggregates": 1})

    def test_two_table_join_with_one_filter(self):
        self.assertEqual(
            profile_gold_sql(
                "SELECT COUNT(*) FROM orders o JOIN accounts a "
                "ON o.account_id = a.account_id "
                "JOIN clients cl ON a.client_id = cl.client_id "
                "WHERE cl.country = 'Japan'"),
            {"joins": 2, "filters": 1, "aggregates": 1})

    def test_two_filters_joined_by_and(self):
        self.assertEqual(
            profile_gold_sql(
                "SELECT SUM(quantity) FROM orders "
                "WHERE side = 'BUY' AND symbol = 'AAPL'"),
            {"joins": 0, "filters": 2, "aggregates": 1})

    def test_between_range_is_one_filter_not_two(self):
        # The AND inside BETWEEN ... AND ... is part of the range, not
        # a second filter.
        self.assertEqual(
            profile_gold_sql(
                "SELECT COUNT(*) FROM orders WHERE order_date "
                "BETWEEN '2025-01-01' AND '2025-01-31'"),
            {"joins": 0, "filters": 1, "aggregates": 1})

    def test_between_range_plus_a_second_filter(self):
        self.assertEqual(
            profile_gold_sql(
                "SELECT COUNT(*) FROM orders WHERE order_date "
                "BETWEEN '2025-04-01' AND '2025-04-30' "
                "AND symbol = 'AAPL'"),
            {"joins": 0, "filters": 2, "aggregates": 1})

    def test_aggregate_in_order_by_counts(self):
        self.assertEqual(
            profile_gold_sql(
                "SELECT symbol FROM orders GROUP BY symbol "
                "ORDER BY SUM(quantity) DESC LIMIT 1"),
            {"joins": 0, "filters": 0, "aggregates": 1})

    def test_case_and_whitespace_insensitive(self):
        self.assertEqual(
            profile_gold_sql(
                "select count(*)  from orders\n"
                "where status = 'FILLED'"),
            {"joins": 0, "filters": 1, "aggregates": 1})

    def test_empty_sql_is_zero_everywhere(self):
        self.assertEqual(profile_gold_sql(""),
                         {"joins": 0, "filters": 0, "aggregates": 0})


class TestBuildGoldComplexity(unittest.TestCase):
    def test_per_question_rows_and_category_summary(self):
        gold = [_gold("q1", "How many orders?", "SELECT COUNT(*) FROM orders"),
                _gold("q2", "How many BUY orders?",
                      "SELECT COUNT(*) FROM orders WHERE side = 'BUY'",
                      category="count_by_side"),
                _gold("q3", "How many orders from Japan?",
                      "SELECT COUNT(*) FROM orders o JOIN accounts a "
                      "ON o.account_id = a.account_id "
                      "JOIN clients cl ON a.client_id = cl.client_id "
                      "WHERE cl.country = 'Japan'",
                      category="count_by_country", difficulty="hard")]
        c = build_gold_complexity(gold)
        self.assertEqual(c["questions"], [
            {"id": "q1", "category": "count_total", "difficulty": "easy",
             "joins": 0, "filters": 0, "aggregates": 1, "total": 1},
            {"id": "q2", "category": "count_by_side", "difficulty": "easy",
             "joins": 0, "filters": 1, "aggregates": 1, "total": 2},
            {"id": "q3", "category": "count_by_country",
             "difficulty": "hard", "joins": 2, "filters": 1,
             "aggregates": 1, "total": 4},
        ])
        self.assertEqual(c["categories"]["count_by_country"], {
            "n": 1, "mean_joins": 2.0, "mean_filters": 1.0,
            "mean_aggregates": 1.0, "mean_total": 4.0,
            "max_joins": 2, "max_filters": 1, "max_aggregates": 1,
            "max_total": 4})
        self.assertEqual(c["overall"]["n"], 3)
        self.assertAlmostEqual(c["overall"]["mean_total"], 7 / 3)
        self.assertEqual([q["id"] for q in c["overall"]["most_complex"]],
                         ["q3", "q2", "q1"])

    def test_most_complex_ties_break_by_id(self):
        gold = [_gold(f"q{i}", f"Q{i}",
                      "SELECT COUNT(*) FROM orders WHERE side = 'BUY'")
                for i in range(1, 8)]
        c = build_gold_complexity(gold)
        self.assertEqual(len(c["overall"]["most_complex"]), 5)
        self.assertEqual([q["id"] for q in c["overall"]["most_complex"]],
                         ["q1", "q2", "q3", "q4", "q5"])

    def test_empty_input(self):
        self.assertEqual(build_gold_complexity([]),
                         {"questions": [], "categories": {},
                          "overall": {"n": 0, "mean_joins": 0.0,
                                      "mean_filters": 0.0,
                                      "mean_aggregates": 0.0,
                                      "mean_total": 0.0,
                                      "most_complex": []}})


class TestRunGoldComplexity(unittest.TestCase):
    def test_run_carries_gold_complexity(self):
        res = run(runs=1, seed=42)
        c = res["gold_complexity"]
        self.assertEqual(len(c["questions"]), res["gold_size"])
        self.assertEqual(
            [q["id"] for q in c["questions"]],
            [f"q{i:03d}" for i in range(1, res["gold_size"] + 1)])
        self.assertEqual(set(c["categories"]),
                         set(res["per_category"]))
        self.assertEqual(c["overall"]["n"], res["gold_size"])

    def test_real_gold_set_values(self):
        # Every gold question carries exactly one aggregate call, so
        # the profile's variation comes from joins and filters only.
        res = run(runs=1, seed=42)
        c = res["gold_complexity"]
        by_id = {q["id"]: q for q in c["questions"]}
        self.assertEqual(by_id["q001"],
                         {"id": "q001", "category": "count_total",
                          "difficulty": "easy", "joins": 0, "filters": 0,
                          "aggregates": 1, "total": 1})
        self.assertEqual(by_id["q010"]["joins"], 2)
        self.assertEqual(by_id["q010"]["total"], 4)
        self.assertEqual(by_id["q064"]["filters"], 2)
        self.assertEqual(by_id["q064"]["total"], 3)
        self.assertTrue(all(q["aggregates"] == 1
                            for q in c["questions"]))
        self.assertAlmostEqual(c["overall"]["mean_joins"], 12 / 65)
        self.assertAlmostEqual(c["overall"]["mean_filters"], 1.0)
        self.assertAlmostEqual(c["overall"]["mean_aggregates"], 1.0)
        self.assertEqual([q["id"] for q in c["overall"]["most_complex"]],
                         ["q010", "q011", "q012", "q013", "q051"])
        self.assertEqual(c["categories"]["count_by_country"], {
            "n": 4, "mean_joins": 2.0, "mean_filters": 1.0,
            "mean_aggregates": 1.0, "mean_total": 4.0,
            "max_joins": 2, "max_filters": 1, "max_aggregates": 1,
            "max_total": 4})

    def test_report_renders_complexity_section(self):
        res = run(runs=1, seed=42)
        report = render_report(res)
        self.assertIn("## Gold SQL complexity profile", report)
        self.assertIn("| count_by_country | 4 | 2.00 | 1.00 | 1.00 | "
                      "4.00 | 4 |", report)
        self.assertIn("Overall across 65 questions: mean 0.18 joins, "
                      "1.00 filters, 1.00 aggregates per question "
                      "(mean total 2.18).", report)
        self.assertIn("q010 (count_by_country, 2 join(s), 1 filter(s), "
                      "1 aggregate(s))", report)

    def test_report_without_complexity_data_omits_section(self):
        # Results files written before this feature have no key.
        res = run(runs=1, seed=42)
        del res["gold_complexity"]
        self.assertNotIn("## Gold SQL complexity profile",
                         render_report(res))

    def test_cli_writes_gold_complexity_to_results_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            argv = ["run_eval", "--runs", "1", "--seed", "42",
                    "--out-dir", tmp]
            with mock.patch.object(sys, "argv", argv):
                with redirect_stdout(io.StringIO()):
                    run_eval.main()
            with open(os.path.join(tmp, "results.json")) as f:
                res = json.load(f)
            self.assertEqual(res["gold_complexity"]["overall"]["n"], 65)
            self.assertEqual(
                [q["id"]
                 for q in res["gold_complexity"]["overall"]["most_complex"]],
                ["q010", "q011", "q012", "q013", "q051"])
            with open(os.path.join(tmp, "report.md")) as f:
                self.assertIn("## Gold SQL complexity profile", f.read())


if __name__ == "__main__":
    unittest.main()
