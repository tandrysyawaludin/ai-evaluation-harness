"""Metrics: execution accuracy, exact match, error categorisation."""
import re
import sqlite3
import statistics
import time

from .stats import latency_summary


def normalise_sql(sql):
    if not sql:
        return ""
    s = re.sub(r"\s+", " ", sql.strip().lower()).rstrip(";")
    return s


# Words that can never be a table alias: a word after a table name that
# is one of these starts the next clause, not an alias definition.
_ALIAS_KEYWORDS = {"where", "group", "order", "limit", "join", "on",
                   "left", "right", "inner", "outer", "cross", "having",
                   "union", "select", "from", "and", "or", "between"}


def canonicalise_sql(sql):
    """Canonical form of a SQL statement for near-duplicate detection.

    Builds on `normalise_sql` (lowercase, whitespace, trailing `;`)
    and additionally removes table aliases and identifier quoting, so
    two gold statements that differ only in aliasing or quoting
    canonicalise to the same string:

    - quoted identifiers lose their quotes: `"orders"`, `` `orders` ``
      and `[orders]` all become `orders`. String literals in single
      quotes are untouched — they are values, not names. (Double-quoted
      strings are treated as identifiers, matching this harness's
      SQLite usage; a double-quoted literal containing spaces would
      not match the identifier pattern and survives.)
    - alias definitions after a table name are dropped: `FROM orders o`,
      `JOIN accounts AS a` and `JOIN clients cl` all become the bare
      table name. A word that is a clause keyword (`WHERE`, `JOIN`, ...)
      is never treated as an alias.
    - `alias.` qualifiers on columns are dropped: `o.quantity` and
      `quantity` are the same column once the alias is gone. This is
      a heuristic for duplicate detection, not a semantic equivalence:
      it assumes aliases never disambiguate two columns of the same
      name, which holds for this gold set's one-alias-per-table style.
      Decimal literals are safe: the qualifier pattern only matches a
      qualifier starting with a letter, so `1.5` is untouched.
    """
    s = normalise_sql(sql)
    if not s:
        return ""
    s = re.sub(r'"(\w+)"', r"\1", s)
    s = re.sub(r"`(\w+)`", r"\1", s)
    s = re.sub(r"\[(\w+)\]", r"\1", s)

    def _strip_alias(m):
        keyword, table, alias = m.group(1), m.group(2), m.group(3)
        if alias in _ALIAS_KEYWORDS:
            return m.group(0)
        return f"{keyword} {table}"

    s = re.sub(r"\b(from|join)\s+(\w+)(?:\s+as)?\s+(\w+)",
               _strip_alias, s)
    s = re.sub(r"\b[a-z_]\w*\.", "", s)
    return re.sub(r"\s+", " ", s).strip()


def exact_match(candidate_sql, gold_sql):
    return normalise_sql(candidate_sql) == normalise_sql(gold_sql)


def _normalise_rows(rows):
    def cell(x):
        return round(x, 4) if isinstance(x, float) else x
    return sorted(tuple(cell(c) for c in row) for row in rows)


def execute(conn, sql):
    """Return (rows, error). Rows is None on error / no SQL."""
    if not sql:
        return None, "no_sql"
    try:
        return conn.execute(sql).fetchall(), None
    except sqlite3.Error as e:
        return None, str(e)


def results_equal(conn, candidate_sql, gold_sql):
    gold_rows, gold_err = execute(conn, gold_sql)
    cand_rows, cand_err = execute(conn, candidate_sql)
    if cand_err is not None:
        return False
    if gold_err is not None:
        raise ValueError(f"gold SQL failed: {gold_err}")
    return _normalise_rows(cand_rows) == _normalise_rows(gold_rows)


def _where_conjuncts(sql):
    """Sorted set of top-level AND-conjuncts of the WHERE clause.

    Conjunct order does not matter (`A AND B` is the same filter as
    `B AND A`), so the clause is split and sorted before comparison.
    """
    m = re.search(r"\bwhere\b(.*?)(?:\bgroup by\b|\border by\b|\blimit\b|$)",
                  sql, re.DOTALL)
    if not m:
        return frozenset()
    clause = m.group(1)
    # Protect BETWEEN ... AND ... so its inner AND is not a conjunct split.
    protected = re.sub(r"(\bbetween\b\s+\S+\s+)\band\b(\s+\S+)",
                       r"\1@@@\2", clause)
    parts = [p.strip() for p in protected.split(" and ")]
    return frozenset(p.replace("@@@", " and ") for p in parts if p)


def _join_tables(sql):
    """Set of tables named after a JOIN keyword (empty when no join)."""
    return frozenset(re.findall(r"\bjoin\s+(\w+)", sql))


def _aggregation_signature(sql):
    """Aggregate calls plus GROUP BY, with table qualifiers stripped.

    `SUM(o.quantity * o.price)` and `SUM(quantity * price)` are the same
    aggregation written against an aliased table, so `alias.` prefixes are
    removed before comparing. The GROUP BY clause is part of the
    signature: grouping by the wrong column is an aggregation failure,
    not a filter failure.
    """
    s = re.sub(r"\b\w+\.", "", sql)
    calls = re.findall(r"\b(?:avg|sum|count|min|max)\s*\([^)]*\)", s)
    m = re.search(r"\bgroup by\b(.*?)(?:\border by\b|\blimit\b|$)", s, re.DOTALL)
    group_by = m.group(1).strip() if m else ""
    return (tuple(sorted(calls)), group_by)


def _classify_wrong_result(candidate_sql, gold_sql):
    """Split a wrong result into wrong_join / wrong_aggregation /
    wrong_filter / wrong_result, where the SQL shows which part diverged.

    Priority is deliberate: a missing join also drops the join's filter,
    so the join is checked first; an aggregation error is checked before
    the filter because a wrong aggregate changes the number even when the
    rows selected are right. Anything else stays generic wrong_result —
    e.g. a wrong SELECT column, ORDER BY, or LIMIT with the filter, join,
    and aggregation all intact.
    """
    cand, gold = normalise_sql(candidate_sql), normalise_sql(gold_sql)
    if _join_tables(cand) != _join_tables(gold):
        return "wrong_join"
    if _aggregation_signature(cand) != _aggregation_signature(gold):
        return "wrong_aggregation"
    if _where_conjuncts(cand) != _where_conjuncts(gold):
        return "wrong_filter"
    return "wrong_result"


def categorise_error(conn, candidate_sql, gold_sql):
    """None if correct, else one of the error categories.

    Categories: no_sql_generated, execution_error, empty_result,
    wrong_join, wrong_aggregation, wrong_filter, wrong_result.
    """
    if not candidate_sql:
        return "no_sql_generated"
    cand_rows, cand_err = execute(conn, candidate_sql)
    if cand_err is not None:
        return "execution_error"
    gold_rows, _ = execute(conn, gold_sql)
    if _normalise_rows(cand_rows) == _normalise_rows(gold_rows):
        return None
    if len(cand_rows) == 0:
        return "empty_result"
    return _classify_wrong_result(candidate_sql, gold_sql)


def slowest_questions(records, limit=5):
    """The `limit` slowest questions in `records`, slowest first.

    Ties break on question id so the list is deterministic. Each entry
    carries the id, category and difficulty alongside the latency, so
    the tail can be read as "which questions are slow" without joining
    back to the full records.
    """
    ordered = sorted(records,
                     key=lambda r: (-r["latency_ms"], r["id"]))
    return [{"id": r["id"], "category": r["category"],
             "difficulty": r["difficulty"],
             "latency_ms": r["latency_ms"]}
            for r in ordered[:limit]]


def _outcome_latency(latencies_ms):
    """Count, mean and median for one outcome's latencies.

    Mean and median are None (not 0.0) when the outcome never
    happened — a system with no incorrect answers has no incorrect
    latency, and reporting 0 ms would read as "failures are instant"
    instead of "there were no failures".
    """
    if not latencies_ms:
        return {"n": 0, "mean_ms": None, "median_ms": None}
    return {"n": len(latencies_ms),
            "mean_ms": statistics.fmean(latencies_ms),
            "median_ms": statistics.median(latencies_ms)}


def latency_by_outcome(records):
    """Mean / median latency split by correct vs incorrect answers.

    The overall mean and tail say how slow a system is; this split
    says where the time goes. Slow failures (incorrect mean/median
    well above correct) mean the system spends its budget on
    questions it still gets wrong — retries, long generations that
    fail anyway. Fast wrong answers (incorrect well below correct)
    can mean it gives up or guesses quickly on hard questions
    instead of working on them. Neither pattern is visible in the
    pooled mean.

    The differences are incorrect minus correct, so a positive value
    means failures are slower. They are None when either outcome
    never happened, since there is nothing to compare.
    """
    correct = _outcome_latency(
        [r["latency_ms"] for r in records if r["execution_correct"]])
    incorrect = _outcome_latency(
        [r["latency_ms"] for r in records if not r["execution_correct"]])

    def _diff(key):
        if correct[key] is None or incorrect[key] is None:
            return None
        return incorrect[key] - correct[key]

    return {
        "correct": correct,
        "incorrect": incorrect,
        "incorrect_minus_correct_mean_ms": _diff("mean_ms"),
        "incorrect_minus_correct_median_ms": _diff("median_ms"),
    }


def evaluate_system(conn, system_fn, gold_items):
    """Run one system over the gold set. Returns per-item records + summary.

    Each record carries `latency_ms`: wall time spent inside the system
    function for that question (generation time, not SQL execution time).
    Generation is what an LLM-backed system would spend its budget on, so
    it is the latency that matters when comparing candidate systems; the
    summary reports its mean, p95, p99 and maximum, a bootstrap 95% CI
    for the mean, the slowest questions behind the tail, and the
    mean / median split by correct vs incorrect answers.
    """
    records = []
    for item in gold_items:
        start = time.perf_counter()
        sql = system_fn(item["question"])
        latency_ms = (time.perf_counter() - start) * 1000
        err = categorise_error(conn, sql, item["gold_sql"])
        records.append({
            "id": item["id"], "category": item["category"],
            "difficulty": item["difficulty"],
            "candidate_sql": sql, "gold_sql": item["gold_sql"],
            "execution_correct": err is None,
            "exact_match": exact_match(sql, item["gold_sql"]),
            "error": err,
            "latency_ms": latency_ms,
        })
    n = len(records)
    correct = sum(r["execution_correct"] for r in records)
    return {
        "records": records,
        "n": n,
        "execution_accuracy": correct / n if n else 0.0,
        "exact_match_rate": (sum(r["exact_match"] for r in records) / n) if n else 0.0,
        "latency": {
            **latency_summary([r["latency_ms"] for r in records]),
            "slowest_questions": slowest_questions(records),
            "by_outcome": latency_by_outcome(records),
        },
    }
