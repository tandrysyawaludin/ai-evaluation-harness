"""Gold SQL construct coverage: absent / thin / covered constructs."""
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
from evalharness.run_eval import (SQL_CONSTRUCTS,
                                  build_gold_construct_coverage,
                                  detect_sql_constructs, render_report, run)


def _gold(*sql_and_category):
    return [{"id": f"q{i}", "category": cat, "difficulty": "easy",
             "gold_sql": sql}
            for i, (sql, cat) in enumerate(sql_and_category, 1)]


class TestDetectSqlConstructs(unittest.TestCase):
    def test_each_construct_detected(self):
        sql = ("SELECT CASE WHEN COUNT(DISTINCT symbol) > 1 THEN 1 END "
               "FROM orders o JOIN accounts a ON o.account_id = a.account_id "
               "WHERE o.side IN ('BUY', 'SELL') AND o.note LIKE '%x%' "
               "AND o.closed_at IS NOT NULL "
               "AND o.placed_at BETWEEN '2026-01-01' AND '2026-01-31' "
               "GROUP BY o.symbol HAVING COUNT(*) > 2 "
               "ORDER BY o.symbol LIMIT 5")
        found = detect_sql_constructs(sql)
        for key in ("where_clause", "join", "aggregate_function",
                    "distinct", "group_by", "having", "order_by",
                    "limit", "between", "in_list", "like", "is_null",
                    "case_expression"):
            self.assertIn(key, found)
        self.assertNotIn("subquery", found)
        self.assertNotIn("union", found)

    def test_subquery_and_union(self):
        self.assertEqual(
            detect_sql_constructs(
                "SELECT * FROM orders WHERE account_id IN "
                "(SELECT account_id FROM accounts)"),
            ["where_clause", "in_list", "subquery"])
        self.assertIn("union", detect_sql_constructs(
            "SELECT symbol FROM orders UNION SELECT symbol FROM accounts"))

    def test_case_insensitive_and_defined_order(self):
        # Keys come back in SQL_CONSTRUCTS order, not SQL order.
        self.assertEqual(
            detect_sql_constructs(
                "select count(*) from orders where side = 'BUY' "
                "group by symbol"),
            ["where_clause", "aggregate_function", "group_by"])

    def test_literals_and_comments_do_not_register(self):
        # Keywords inside a string value, a quoted identifier or a
        # comment are not clauses the query exercises.
        sql = ("SELECT \"order\" FROM orders "
               "WHERE status = 'group by having' -- union case\n"
               "/* subquery (select like */")
        self.assertEqual(detect_sql_constructs(sql), ["where_clause"])
        # An escaped quote does not end the literal early.
        self.assertEqual(
            detect_sql_constructs(
                "SELECT * FROM orders WHERE note = 'it''s a case'"),
            ["where_clause"])

    def test_empty_sql(self):
        self.assertEqual(detect_sql_constructs(""), [])
        self.assertEqual(detect_sql_constructs(None), [])


class TestBuildGoldConstructCoverage(unittest.TestCase):
    def test_absent_thin_and_covered(self):
        gold = _gold(
            ("SELECT COUNT(*) FROM orders WHERE side = 'BUY'", "a"),
            ("SELECT COUNT(*) FROM orders WHERE side = 'SELL'", "a"),
            ("SELECT COUNT(DISTINCT symbol) FROM orders", "b"),
            ("SELECT COUNT(*) FROM orders", "b"),
        )
        p = build_gold_construct_coverage(gold)
        self.assertEqual(p["total_questions"], 4)
        self.assertEqual(p["construct_count"], len(SQL_CONSTRUCTS))
        agg = p["constructs"]["aggregate_function"]
        self.assertEqual(agg["count"], 4)
        self.assertEqual(agg["share"], 1.0)
        self.assertEqual(agg["categories"], ["a", "b"])
        self.assertEqual(agg["status"], "covered")
        where = p["constructs"]["where_clause"]
        self.assertEqual(where["count"], 2)
        self.assertEqual(where["share"], 0.5)
        self.assertEqual(where["status"], "thin")
        self.assertEqual(p["thin_constructs"],
                         [{"construct": "where_clause", "count": 2},
                          {"construct": "distinct", "count": 1}])
        self.assertIn("having", p["absent_constructs"])
        self.assertEqual(p["constructs"]["having"]["status"], "absent")
        self.assertEqual(p["covered_count"], 1)
        # Per-question audit trail, in gold order.
        self.assertEqual(p["questions"][2]["constructs"],
                         ["aggregate_function", "distinct"])

    def test_constructs_sorted_by_count_then_key(self):
        p = build_gold_construct_coverage(_gold(
            ("SELECT COUNT(*) FROM orders", "a"),))
        counts = [v["count"] for v in p["constructs"].values()]
        self.assertEqual(counts, sorted(counts, reverse=True))
        self.assertEqual(next(iter(p["constructs"])),
                         "aggregate_function")

    def test_exactly_threshold_is_covered(self):
        gold = _gold(*[("SELECT symbol FROM orders GROUP BY symbol", "a")] * 3)
        p = build_gold_construct_coverage(gold)
        self.assertEqual(p["constructs"]["group_by"]["status"], "covered")
        p2 = build_gold_construct_coverage(gold, thin_threshold=4)
        self.assertEqual(p2["constructs"]["group_by"]["status"], "thin")

    def test_empty_input(self):
        p = build_gold_construct_coverage([])
        self.assertEqual(p["total_questions"], 0)
        self.assertEqual(p["covered_count"], 0)
        self.assertEqual(len(p["absent_constructs"]), len(SQL_CONSTRUCTS))
        self.assertEqual(p["thin_constructs"], [])
        self.assertEqual(p["questions"], [])
        self.assertTrue(all(v["share"] == 0.0
                            for v in p["constructs"].values()))


class TestRunGoldConstructCoverage(unittest.TestCase):
    def test_run_carries_profile(self):
        res = run(runs=1, seed=42)
        p = res["gold_construct_coverage"]
        self.assertEqual(p["total_questions"], res["gold_size"])
        self.assertEqual(len(p["questions"]), res["gold_size"])
        for v in p["constructs"].values():
            self.assertAlmostEqual(
                v["share"], v["count"] / res["gold_size"])

    def test_real_gold_set_gaps(self):
        # The real gold SQL never uses HAVING, IN, LIKE, IS NULL,
        # CASE, a subquery or UNION; DISTINCT appears only twice.
        p = run(runs=1, seed=42)["gold_construct_coverage"]
        self.assertEqual(
            set(p["absent_constructs"]),
            {"having", "in_list", "like", "is_null",
             "case_expression", "subquery", "union"})
        self.assertEqual(p["thin_constructs"],
                         [{"construct": "distinct", "count": 2}])
        self.assertEqual(p["covered_count"], 7)
        self.assertEqual(p["constructs"]["aggregate_function"]["count"],
                         p["total_questions"])
        self.assertEqual(p["constructs"]["between"]["count"], 10)
        self.assertEqual(p["constructs"]["join"]["count"], 6)

    def test_report_renders_section(self):
        res = run(runs=1, seed=42)
        report = render_report(res)
        self.assertIn("## Gold SQL construct coverage", report)
        self.assertIn("7 of 15 constructs are covered", report)
        self.assertIn("Absent — unmeasured by this gold set:", report)
        self.assertIn("HAVING", report)
        self.assertIn("Thin: DISTINCT (2).", report)

    def test_report_without_profile_omits_section(self):
        # Results files written before this feature have no key.
        res = run(runs=1, seed=42)
        del res["gold_construct_coverage"]
        self.assertNotIn("## Gold SQL construct coverage",
                         render_report(res))

    def test_cli_writes_profile_to_results_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            argv = ["run_eval", "--runs", "1", "--seed", "42",
                    "--out-dir", tmp]
            with mock.patch.object(sys, "argv", argv):
                with redirect_stdout(io.StringIO()):
                    run_eval.main()
            with open(os.path.join(tmp, "results.json")) as f:
                p = json.load(f)["gold_construct_coverage"]
            self.assertIn("having", p["absent_constructs"])
            with open(os.path.join(tmp, "report.md")) as f:
                self.assertIn("## Gold SQL construct coverage", f.read())


if __name__ == "__main__":
    unittest.main()
