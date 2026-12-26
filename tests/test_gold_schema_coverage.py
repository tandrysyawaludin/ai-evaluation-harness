"""Gold schema coverage: absent / thin / covered tables and columns."""
import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from evalharness import run_eval
from evalharness.db import build_db
from evalharness.run_eval import (build_gold_schema_coverage,
                                  detect_schema_references,
                                  render_report, run)

SCHEMA = {
    "clients": ["client_id", "name", "country", "segment"],
    "accounts": ["account_id", "client_id", "account_type",
                 "currency", "opened_year"],
    "securities": ["symbol", "name", "asset_class", "sector"],
    "orders": ["order_id", "account_id", "symbol", "side",
               "quantity", "price", "status", "order_date"],
    "positions": ["position_id", "account_id", "symbol",
                  "quantity", "avg_cost"],
}


def _gold(*sql_and_category):
    return [{"id": f"q{i}", "category": cat, "difficulty": "easy",
             "gold_sql": sql}
            for i, (sql, cat) in enumerate(sql_and_category, 1)]


class TestDetectSchemaReferences(unittest.TestCase):
    def test_qualified_and_unqualified_columns(self):
        refs = detect_schema_references(
            "SELECT SUM(o.quantity * o.price) FROM orders o "
            "JOIN accounts a ON o.account_id = a.account_id "
            "JOIN clients cl ON a.client_id = cl.client_id "
            "WHERE cl.country = 'Japan' AND side = 'BUY'", SCHEMA)
        self.assertEqual(refs["tables"],
                         ["clients", "accounts", "orders"])
        self.assertEqual(
            refs["columns"],
            ["clients.client_id", "clients.country",
             "accounts.account_id", "accounts.client_id",
             "orders.account_id", "orders.side", "orders.quantity",
             "orders.price"])
        self.assertEqual(refs["unresolved"], [])

    def test_count_star_counts_table_only(self):
        refs = detect_schema_references(
            "SELECT COUNT(*) FROM securities", SCHEMA)
        self.assertEqual(refs["tables"], ["securities"])
        self.assertEqual(refs["columns"], [])

    def test_select_star_expands_columns(self):
        refs = detect_schema_references(
            "SELECT * FROM clients", SCHEMA)
        self.assertEqual(
            refs["columns"],
            [f"clients.{c}" for c in SCHEMA["clients"]])
        refs = detect_schema_references(
            "SELECT o.*, cl.country FROM orders o "
            "JOIN accounts a ON o.account_id = a.account_id "
            "JOIN clients cl ON a.client_id = cl.client_id", SCHEMA)
        self.assertIn("orders.order_id", refs["columns"])
        self.assertIn("clients.country", refs["columns"])
        self.assertNotIn("clients.name", refs["columns"])
        self.assertNotIn("accounts.currency", refs["columns"])

    def test_multiplication_is_not_a_wildcard(self):
        refs = detect_schema_references(
            "SELECT SUM(quantity * price), 2 * quantity FROM orders",
            SCHEMA)
        self.assertEqual(refs["columns"],
                         ["orders.quantity", "orders.price"])

    def test_literals_and_comments_do_not_register(self):
        refs = detect_schema_references(
            "SELECT symbol FROM orders WHERE status = 'positions' "
            "-- clients.segment\n/* accounts.currency */", SCHEMA)
        self.assertEqual(refs["tables"], ["orders"])
        self.assertEqual(refs["columns"],
                         ["orders.symbol", "orders.status"])

    def test_quoted_identifiers_register(self):
        refs = detect_schema_references(
            'SELECT "symbol" FROM "orders" WHERE `side` = \'BUY\'',
            SCHEMA)
        self.assertEqual(refs["tables"], ["orders"])
        self.assertEqual(refs["columns"],
                         ["orders.symbol", "orders.side"])

    def test_alias_definitions_are_not_columns(self):
        # AS and bare aliases, even ones spelled like schema columns
        # of other tables, are definitions, not references.
        refs = detect_schema_references(
            "SELECT symbol AS name, quantity segment, COUNT(*) total "
            "FROM orders GROUP BY symbol, quantity", SCHEMA)
        self.assertEqual(refs["columns"],
                         ["orders.symbol", "orders.quantity"])
        self.assertEqual(refs["unresolved"], [])

    def test_comma_from_list_and_subquery(self):
        refs = detect_schema_references(
            "SELECT c.country FROM clients c, accounts a "
            "WHERE a.client_id = c.client_id AND a.account_id IN "
            "(SELECT account_id FROM positions)", SCHEMA)
        self.assertEqual(refs["tables"],
                         ["clients", "accounts", "positions"])
        self.assertIn("positions.account_id", refs["columns"])

    def test_ambiguous_and_unknown_references_are_unresolved(self):
        # symbol exists on both joined tables: ambiguous SQL counts
        # for neither. segment is a schema column, but not of orders.
        refs = detect_schema_references(
            "SELECT symbol, segment, o.nope FROM orders o "
            "JOIN positions p ON o.account_id = p.account_id", SCHEMA)
        self.assertEqual(refs["columns"],
                         ["orders.account_id", "positions.account_id"])
        self.assertEqual(refs["unresolved"],
                         ["symbol", "segment", "o.nope"])

    def test_empty_sql(self):
        for sql in ("", None):
            refs = detect_schema_references(sql, SCHEMA)
            self.assertEqual(refs["tables"], [])
            self.assertEqual(refs["columns"], [])
            self.assertEqual(refs["unresolved"], [])


class TestBuildGoldSchemaCoverage(unittest.TestCase):
    def _conn(self):
        conn = sqlite3.connect(":memory:")
        conn.executescript(
            "CREATE TABLE alpha (id INTEGER, label TEXT);"
            "CREATE TABLE beta (id INTEGER, amount REAL);"
            "CREATE TABLE gamma (id INTEGER);")
        return conn

    def test_absent_thin_and_covered(self):
        gold = _gold(
            ("SELECT label FROM alpha", "a"),
            ("SELECT label FROM alpha WHERE id = 1", "a"),
            ("SELECT label FROM alpha WHERE id = 2", "b"),
            ("SELECT amount FROM beta", "b"),
        )
        p = build_gold_schema_coverage(self._conn(), gold)
        self.assertEqual(p["total_questions"], 4)
        self.assertEqual(p["table_count"], 3)
        self.assertEqual(p["column_count"], 5)
        alpha = p["tables"]["alpha"]
        self.assertEqual(alpha["count"], 3)
        self.assertEqual(alpha["share"], 0.75)
        self.assertEqual(alpha["status"], "covered")
        self.assertEqual(alpha["columns"]["label"]["count"], 3)
        self.assertEqual(alpha["columns"]["label"]["categories"],
                         ["a", "b"])
        self.assertEqual(alpha["columns"]["id"]["status"], "thin")
        self.assertEqual(p["tables"]["beta"]["status"], "thin")
        self.assertEqual(p["thin_tables"],
                         [{"table": "beta", "count": 1}])
        self.assertEqual(p["absent_tables"], ["gamma"])
        self.assertEqual(p["absent_columns"],
                         ["beta.id", "gamma.id"])
        self.assertEqual(p["thin_columns"],
                         [{"column": "alpha.id", "count": 2},
                          {"column": "beta.amount", "count": 1}])
        self.assertEqual(p["covered_table_count"], 1)
        self.assertEqual(p["covered_column_count"], 1)
        # Per-question audit trail, in gold order.
        self.assertEqual(p["questions"][3]["tables"], ["beta"])
        self.assertEqual(p["questions"][3]["columns"],
                         ["beta.amount"])

    def test_schema_order_preserved(self):
        p = build_gold_schema_coverage(self._conn(), [])
        self.assertEqual(list(p["tables"]),
                         ["alpha", "beta", "gamma"])
        self.assertEqual(list(p["tables"]["beta"]["columns"]),
                         ["id", "amount"])

    def test_exactly_threshold_is_covered(self):
        gold = _gold(*[("SELECT label FROM alpha", "a")] * 3)
        p = build_gold_schema_coverage(self._conn(), gold)
        self.assertEqual(p["tables"]["alpha"]["status"], "covered")
        p2 = build_gold_schema_coverage(self._conn(), gold,
                                        thin_threshold=4)
        self.assertEqual(p2["tables"]["alpha"]["status"], "thin")

    def test_empty_input(self):
        p = build_gold_schema_coverage(self._conn(), [])
        self.assertEqual(p["total_questions"], 0)
        self.assertEqual(p["covered_table_count"], 0)
        self.assertEqual(p["covered_column_count"], 0)
        self.assertEqual(p["absent_tables"],
                         ["alpha", "beta", "gamma"])
        self.assertEqual(len(p["absent_columns"]), 5)
        self.assertEqual(p["thin_tables"], [])
        self.assertEqual(p["thin_columns"], [])
        self.assertEqual(p["questions"], [])
        self.assertTrue(all(v["share"] == 0.0
                            for v in p["tables"].values()))

    def test_real_schema_introspected(self):
        p = build_gold_schema_coverage(build_db(), [])
        self.assertEqual(list(p["tables"]), list(SCHEMA))
        for table, cols in SCHEMA.items():
            self.assertEqual(list(p["tables"][table]["columns"]),
                             cols)


class TestRunGoldSchemaCoverage(unittest.TestCase):
    def test_run_carries_profile(self):
        res = run(runs=1, seed=42)
        p = res["gold_schema_coverage"]
        self.assertEqual(p["total_questions"], res["gold_size"])
        self.assertEqual(len(p["questions"]), res["gold_size"])
        for v in p["tables"].values():
            self.assertAlmostEqual(
                v["share"], v["count"] / res["gold_size"])

    def test_real_gold_set_gaps(self):
        # The real gold SQL never touches positions, reaches
        # securities only to count it, and leaves 15 of the 26
        # columns unreferenced; no column is merely thin.
        p = run(runs=1, seed=42)["gold_schema_coverage"]
        self.assertEqual(p["absent_tables"], ["positions"])
        self.assertEqual(p["thin_tables"],
                         [{"table": "securities", "count": 1}])
        self.assertEqual(p["covered_table_count"], 3)
        self.assertEqual(p["covered_column_count"], 11)
        self.assertEqual(p["column_count"], 26)
        self.assertEqual(
            p["absent_columns"],
            ["clients.name", "clients.segment",
             "accounts.account_type", "accounts.currency",
             "accounts.opened_year", "securities.symbol",
             "securities.name", "securities.asset_class",
             "securities.sector", "orders.order_id",
             "positions.position_id", "positions.account_id",
             "positions.symbol", "positions.quantity",
             "positions.avg_cost"])
        self.assertEqual(p["thin_columns"], [])
        self.assertEqual(p["tables"]["orders"]["count"], 62)
        self.assertEqual(
            p["tables"]["orders"]["columns"]["symbol"]["count"], 29)
        self.assertEqual(
            p["tables"]["orders"]["columns"]["price"]["count"], 15)
        self.assertTrue(all(not q["unresolved_references"]
                            for q in p["questions"]))

    def test_report_renders_section(self):
        res = run(runs=1, seed=42)
        report = render_report(res)
        self.assertIn("## Gold schema coverage", report)
        self.assertIn("3 of 5 tables and 11 of 26 columns are "
                      "covered", report)
        self.assertIn("Absent tables — unmeasured by this gold "
                      "set: positions.", report)
        self.assertIn("Thin tables: securities (1).", report)
        self.assertIn("positions.avg_cost", report)

    def test_report_without_profile_omits_section(self):
        # Results files written before this feature have no key.
        res = run(runs=1, seed=42)
        del res["gold_schema_coverage"]
        self.assertNotIn("## Gold schema coverage",
                         render_report(res))

    def test_cli_writes_profile_to_results_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            argv = ["run_eval", "--runs", "1", "--seed", "42",
                    "--out-dir", tmp]
            with mock.patch.object(sys, "argv", argv):
                with redirect_stdout(io.StringIO()):
                    run_eval.main()
            with open(os.path.join(tmp, "results.json")) as f:
                p = json.load(f)["gold_schema_coverage"]
            self.assertEqual(p["absent_tables"], ["positions"])
            with open(os.path.join(tmp, "report.md")) as f:
                self.assertIn("## Gold schema coverage", f.read())


if __name__ == "__main__":
    unittest.main()
