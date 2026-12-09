"""Gold-answer degeneracy audit: empty, all-null and zero-only gold
results under each DB seed.

A degenerate gold answer barely discriminates — a candidate returning
the same trivial shape scores correct without answering the question —
so the audit flags those questions per seed and separates the ones
degenerate under every seed from seed-luck cases.
"""
import copy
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
from evalharness.run_eval import (_gold_degeneracy_kind,
                                  build_gold_degeneracy,
                                  build_gold_degeneracy_audit,
                                  render_report, run)


def _gold_item(qid, gold_sql):
    return {"id": qid, "category": "counts", "difficulty": "easy",
            "gold_sql": gold_sql}


class TestGoldDegeneracyKind(unittest.TestCase):
    def test_kinds_are_strict(self):
        self.assertEqual(_gold_degeneracy_kind([]), "empty")
        self.assertEqual(_gold_degeneracy_kind([()]), "empty")
        self.assertEqual(_gold_degeneracy_kind([(None,)]), "all_null")
        self.assertEqual(
            _gold_degeneracy_kind([(None, None), (None, None)]),
            "all_null")
        self.assertEqual(_gold_degeneracy_kind([(0,)]), "zero_only")
        self.assertEqual(
            _gold_degeneracy_kind([(0, 0.0), (0.0, 0)]), "zero_only")
        # Mixed or informative results still discriminate: not flagged.
        self.assertIsNone(_gold_degeneracy_kind([(None, 0)]))
        self.assertIsNone(_gold_degeneracy_kind([(0, "text")]))
        self.assertIsNone(_gold_degeneracy_kind([(0,), (1,)]))
        self.assertIsNone(_gold_degeneracy_kind([("text",)]))
        # False is not a numeric zero answer.
        self.assertIsNone(_gold_degeneracy_kind([(False,)]))


class TestBuildGoldDegeneracy(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")

    def tearDown(self):
        self.conn.close()

    def test_flags_each_kind_and_counts(self):
        gold = [
            _gold_item("q001", "SELECT 1 WHERE 0"),
            _gold_item("q002", "SELECT AVG(x) FROM (SELECT 1 AS x) "
                               "WHERE x > 100"),
            _gold_item("q003", "SELECT 0"),
            _gold_item("q004", "SELECT 0 UNION ALL SELECT 0"),
            _gold_item("q005", "SELECT 42"),
            _gold_item("q006", "SELECT NULL, 0"),
        ]
        audit = build_gold_degeneracy(self.conn, gold, seed=42)
        self.assertEqual(audit["db_seed"], 42)
        self.assertEqual(audit["gold_size"], 6)
        self.assertEqual(audit["degenerate_count"], 4)
        self.assertAlmostEqual(audit["degenerate_share"], 4 / 6)
        self.assertEqual(audit["kind_counts"], {
            "empty": 1, "all_null": 1, "zero_only": 2})
        self.assertEqual(audit["degenerate_ids"],
                         ["q001", "q002", "q003", "q004"])
        by_id = {r["id"]: r for r in audit["rows"]}
        self.assertEqual(by_id["q001"]["kind"], "empty")
        self.assertEqual(by_id["q001"]["row_count"], 0)
        self.assertEqual(by_id["q002"]["kind"], "all_null")
        self.assertEqual(by_id["q004"]["kind"], "zero_only")
        self.assertEqual(by_id["q004"]["row_count"], 2)

    def test_no_degenerate_gold_is_empty(self):
        audit = build_gold_degeneracy(
            self.conn, [_gold_item("q001", "SELECT 1")], seed=7)
        self.assertEqual(audit["degenerate_count"], 0)
        self.assertEqual(audit["degenerate_share"], 0.0)
        self.assertEqual(audit["rows"], [])

    def test_broken_gold_sql_raises(self):
        with self.assertRaisesRegex(ValueError,
                                    "gold SQL failed for q001"):
            build_gold_degeneracy(
                self.conn,
                [_gold_item("q001", "SELECT * FROM missing_table")])


def _seed_result(audit):
    return {"gold_degeneracy": audit}


def _audit(gold_size, rows):
    return {"gold_size": gold_size, "rows": rows}


class TestBuildGoldDegeneracyAudit(unittest.TestCase):
    def _per_seed(self):
        # Two data draws: q001 zero-only and q003 all-null under both
        # seeds (always degenerate); q002 zero-only only where no row
        # clears the filter (sometimes degenerate); q004 healthy.
        gold = [
            _gold_item("q001", "SELECT COUNT(*) FROM t WHERE x > 100"),
            _gold_item("q002", "SELECT COUNT(*) FROM t WHERE x > 5"),
            _gold_item("q003", "SELECT AVG(x) FROM t WHERE x > 100"),
            _gold_item("q004", "SELECT MAX(x) FROM t"),
        ]
        per_seed = {}
        for seed, value in ((42, 1), (1234, 10)):
            conn = sqlite3.connect(":memory:")
            conn.execute("CREATE TABLE t (x INTEGER)")
            conn.execute("INSERT INTO t VALUES (?)", (value,))
            per_seed[seed] = _seed_result(
                build_gold_degeneracy(conn, gold, seed=seed))
            conn.close()
        return gold, per_seed

    def test_always_vs_sometimes_degenerate(self):
        gold, per_seed = self._per_seed()
        audit = build_gold_degeneracy_audit(per_seed, gold)
        self.assertEqual(audit["seeds"], [42, 1234])
        self.assertEqual(audit["kinds"],
                         ["empty", "all_null", "zero_only"])
        self.assertEqual(audit["gold_size"], 4)
        self.assertEqual(
            audit["per_seed"]["42"]["degenerate_ids"],
            ["q001", "q002", "q003"])
        self.assertEqual(
            audit["per_seed"]["1234"]["degenerate_ids"],
            ["q001", "q003"])
        self.assertEqual(audit["total_questions_with_any_degeneracy"], 3)
        self.assertEqual(audit["always_degenerate_ids"],
                         ["q001", "q003"])
        self.assertEqual(audit["always_degenerate_count"], 2)
        self.assertEqual(audit["sometimes_degenerate_ids"], ["q002"])
        self.assertEqual(audit["sometimes_degenerate_count"], 1)
        # Always-degenerate questions lead, then sometimes, by id.
        self.assertEqual([q["id"] for q in audit["questions"]],
                         ["q001", "q003", "q002"])
        by_id = {q["id"]: q for q in audit["questions"]}
        self.assertEqual(by_id["q001"]["status"], "always_degenerate")
        self.assertEqual(by_id["q001"]["degenerate_seeds"], [42, 1234])
        self.assertEqual(by_id["q001"]["kinds_by_seed"],
                         {"42": "zero_only", "1234": "zero_only"})
        self.assertEqual(by_id["q002"]["status"],
                         "sometimes_degenerate")
        self.assertEqual(by_id["q002"]["degenerate_seeds"], [42])
        self.assertEqual(by_id["q002"]["kinds_by_seed"],
                         {"42": "zero_only", "1234": None})

    def test_invalid_audits_rejected(self):
        gold = [_gold_item("q001", "SELECT 1")]
        with self.assertRaisesRegex(ValueError, "no seeds given"):
            build_gold_degeneracy_audit({}, gold)
        with self.assertRaisesRegex(ValueError,
                                    "no gold degeneracy audit"):
            build_gold_degeneracy_audit({42: {}}, gold)
        with self.assertRaisesRegex(ValueError, "counts differ"):
            build_gold_degeneracy_audit(
                {42: _seed_result(_audit(2, []))}, gold)
        with self.assertRaisesRegex(ValueError, "not in the gold set"):
            build_gold_degeneracy_audit(
                {42: _seed_result(_audit(
                    1, [{"id": "qX", "kind": "empty"}]))}, gold)
        with self.assertRaisesRegex(ValueError, "duplicate"):
            build_gold_degeneracy_audit(
                {42: _seed_result(_audit(1, [
                    {"id": "q001", "kind": "empty"},
                    {"id": "q001", "kind": "zero_only"},
                ]))}, gold)
        with self.assertRaisesRegex(ValueError, "unknown degeneracy"):
            build_gold_degeneracy_audit(
                {42: _seed_result(_audit(
                    1, [{"id": "q001", "kind": "trivial"}]))}, gold)


class TestRunGoldDegeneracy(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.res = run(runs=1, seeds=(42, 1234))
        cls.report = render_report(cls.res)

    def test_run_carries_audit_under_each_seed(self):
        audit = self.res["gold_degeneracy_audit"]
        self.assertEqual(audit["seeds"], [42, 1234])
        self.assertEqual(audit["gold_size"], 65)
        # q064's gold answer is zero under seed 42 and non-zero under
        # seed 1234: the one sometimes-degenerate question.
        seed42 = audit["per_seed"]["42"]
        self.assertEqual(seed42["degenerate_count"], 1)
        self.assertEqual(seed42["kind_counts"], {
            "empty": 0, "all_null": 0, "zero_only": 1})
        self.assertEqual(seed42["degenerate_ids"], ["q064"])
        self.assertEqual(
            audit["per_seed"]["1234"]["degenerate_count"], 0)
        self.assertEqual(audit["total_questions_with_any_degeneracy"], 1)
        self.assertEqual(audit["always_degenerate_count"], 0)
        self.assertEqual(audit["sometimes_degenerate_ids"], ["q064"])
        (question,) = audit["questions"]
        self.assertEqual(question["category"], "count_by_date_range")
        self.assertEqual(question["kinds_by_seed"],
                         {"42": "zero_only", "1234": None})
        # The primary seed's own audit is recorded on the result too.
        self.assertEqual(self.res["gold_degeneracy"]["degenerate_ids"],
                         ["q064"])

    def test_single_seed_run_still_carries_audit(self):
        res = run(runs=1, seed=42)
        audit = res["gold_degeneracy_audit"]
        self.assertEqual(audit["seeds"], [42])
        self.assertEqual(audit["always_degenerate_ids"], ["q064"])
        self.assertEqual(audit["sometimes_degenerate_count"], 0)

    def test_report_renders_audit(self):
        self.assertIn("## Gold-answer degeneracy audit", self.report)
        self.assertIn("| 42 | 65 | 1 (2%) | 0 | 0 | 1 |", self.report)
        self.assertIn("| 1234 | 65 | 0 (0%) | 0 | 0 | 0 |",
                      self.report)
        self.assertIn(
            "| q064 | count_by_date_range | hard | "
            "degenerate (some seeds) | 42: zero_only; 1234: — |",
            self.report)

    def test_report_without_audit_still_renders(self):
        res = copy.deepcopy(self.res)
        del res["gold_degeneracy_audit"]
        self.assertNotIn("## Gold-answer degeneracy audit",
                         render_report(res))

    def test_cli_writes_audit_to_results_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            argv = ["run_eval", "--runs", "1", "--seeds", "42", "1234",
                    "--out-dir", tmp]
            with mock.patch.object(sys, "argv", argv):
                with redirect_stdout(io.StringIO()):
                    run_eval.main()
            with open(os.path.join(tmp, "results.json")) as f:
                res = json.load(f)
            audit = res["gold_degeneracy_audit"]
            self.assertEqual(audit["sometimes_degenerate_ids"],
                             ["q064"])
            with open(os.path.join(tmp, "report.md")) as f:
                self.assertIn("## Gold-answer degeneracy audit",
                              f.read())


if __name__ == "__main__":
    unittest.main()
