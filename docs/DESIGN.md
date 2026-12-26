# Evaluation Design

## 1. Ground truth philosophy

Ground truth is **execution against data**, not a reference string. Each gold
item carries a natural-language question and a `gold_sql` query whose result
on the seeded database *is* the answer. The database generator is seeded
(seed 42), so ground truth is stable and reproducible across machines and runs.

Gold questions are templated across at least eight question types (counts,
sums, traded value, averages, top-N, and filters by side / status / country /
account) at two difficulty levels. Templates are a starting point, not the
finish line: in production the gold set should be grown from real user
questions, double-labelled, and versioned, with disagreements adjudicated
and recorded. A gold set nobody has argued about is a gold set nobody has read.

Principles:
- **Verifiable first.** Prefer questions whose correctness can be checked
  against data over questions graded by taste.
- **Stratified, not just large.** Report accuracy per category; an aggregate
  can hide a system that is perfect on counts and broken on filters.
  The minimum of those tables is therefore pulled up next to the
  headline as worst-group accuracy — each system's lowest
  per-category and per-difficulty accuracy with its Wilson interval
  and the gap below the headline, ties at the minimum broken toward
  the largest group with every tied group named, and a worst group
  under three questions flagged thin — so a strong average cannot
  hide a broken group in the twentieth row of a table.
  Stratification only helps if no one category carries the set by
  volume, so the report also profiles category concentration: the
  largest category's share, the Shannon entropy of the shares, and
  the effective number of categories (2 ** entropy) the set behaves
  like, flagging a set whose largest category exceeds a quarter of
  all questions as dominated. Balance still does not say what SQL a
  system must write, so the report also profiles construct coverage
  over the gold SQL — WHERE, JOIN, GROUP BY, HAVING, subqueries, CASE
  and the rest — flagging constructs no gold query exercises as
  absent: those capabilities are unmeasured by the headline, however
  balanced the categories look. Coverage counts questions, not
  capability, so the report also gives per-construct accuracy: each
  system's accuracy, with a Wilson interval, on exactly the questions
  whose gold SQL uses that construct — where the B − A gain lives
  (JOIN questions, say) is visible there, absent constructs carry no
  accuracy at all rather than a misleading 0%, and the rows overlap
  because one question exercises several constructs at once.
  Neither says what part of the schema the questions are about, so
  the report also profiles schema coverage: every table and column
  of the live schema (introspected, not copied) counted over the
  gold SQL — qualified and aliased references resolved, `SELECT *`
  expanded to the columns it returns, COUNT(*) counting the table
  only, and references that cannot be attributed (ambiguous across
  a join, or a column of a table the query never references) kept
  unresolved rather than guessed. Absent tables and columns are
  unmeasured parts of the schema: the current gold set never
  touches positions at all, reaches securities only to count it,
  and leaves 15 of the 26 columns unreferenced, so the headline
  says nothing about answering over them.
  Construct coverage still does not say
  what result a system must return, so the report also profiles the
  gold answer shapes on the primary seed — empty, scalar, single-row
  and multi-row, with column counts per category — flagging a set at
  least 80% scalars as scalar-dominated: it measures aggregation to
  one number and says little about returning the right rows in the
  right columns, several of them. Counting shapes still does not say
  whether a system can return each one, so the report also splits
  accuracy by gold answer shape — each system's accuracy, with a
  Wilson interval, on the scalar / single-row / multi-row / empty
  questions, plus a non-scalar aggregate as the direct contrast with
  the scalar row. The shapes partition the gold set (unlike the
  overlapping construct rows), an absent shape carries no accuracy
  rather than a misleading 0%, and when only scalars exist the
  report says so plainly: the headline is a single-number accuracy
  and returning a table is unmeasured. That is the current gold
  set — all 65 answers scalar — so the scalar row is the headline
  and the other rows are absent. The wording itself is profiled
  too: word counts per difficulty and category, with Tukey-fence
  outliers within each difficulty flagged for a label re-read — a
  long question labelled easy or a terse one labelled hard may mean
  the label describes the intended query rather than the question
  actually asked, and mean length that does not rise easy → medium
  → hard says length is not tracking difficulty at all.
- **Frozen for comparisons.** A/B numbers are only comparable on the same
  gold-set version and the same database seed.

## 2. Metrics

- **Execution accuracy (headline).** Candidate SQL and gold SQL are both
  executed; results are compared as *unordered* row sets with floats rounded
  to 4 decimal places. Row order is not meaning for these questions
  (except where the question asks for a ranking, which is encoded by a
  single-row top-N result).
- **Normalised exact match (diagnostic).** SQL strings compared after
  lower-casing, whitespace collapsing, and semicolon stripping. A system can
  be execution-correct and exact-match-wrong — that gap measures stylistic
  divergence, not error.
- **Error categorisation.** Every failure is bucketed: `execution_error`
  (SQL raised), `empty_result`, `no_sql_generated`, or — when the result
  is wrong but non-empty — `wrong_join`, `wrong_aggregation`,
  `wrong_filter`, or generic `wrong_result`. The finer buckets are
  assigned by comparing candidate and gold SQL: joined tables, aggregate
  calls plus GROUP BY, then WHERE conjuncts (order-insensitive), in that
  priority order. A failure that matches on all three stays generic,
  e.g. a wrong SELECT column, ORDER BY, or LIMIT. Error analysis drives
  iteration; a single accuracy number does not. The report also carries
  an error-type × category cross-tab per system, so a failure mode that
  clusters in one kind of question (e.g. `wrong_filter` on date-range
  questions) is visible at a glance, with the dominant error per
  category bolded. A companion error-type × difficulty cross-tab shows
  the same split across the easy / medium / hard ladder, so a failure
  mode that dominates easy questions too reads as a basic capability
  gap rather than a hard-question problem. Every failure is also
  exported to `results/failures.csv` — one row per failed question per
  system (question, category, difficulty, error, candidate SQL, gold
  SQL, exact match, latency) — so a human can triage the errors in a
  spreadsheet without re-running the eval or digging through
  `results.json`.
- **Candidate-vs-gold complexity delta.** The gold complexity profile
  says what the questions demand, not what a system writes. Each
  candidate statement is profiled with the same joins / filters /
  aggregates counter as the gold SQL and differenced against it
  (candidate − gold), split by correct vs incorrect: over-built
  answers carry parts the question did not need, under-built ones
  dropped a join or filter. Harmless verbosity (over-built but
  correct) separates from the gap that costs accuracy — failures
  averaging well below correct answers are missing query parts.
  Matched total is kept apart from an exact profile match, since
  dropping a join and adding a filter nets to zero while building a
  different query; answers with no SQL are counted but excluded
  from the means, because no query is a generation failure, not an
  under-built one.
- **Numeric near-miss profile.** Binary execution accuracy cannot
  distinguish an answer 1% off from one ten times too large. For wrong
  answers where both gold and candidate results are a single finite
  number, the report buckets relative error (≤1%, ≤5%, ≤25%, >25%),
  separates sign flips and zero-gold answers, and gives the median
  relative error over nonzero-gold failures. Execution errors and
  non-scalar or non-numeric results are excluded by reason, so the
  eligible denominator stays auditable. A profile with no near misses
  and a large median error says the failures are structural, not
  rounding differences.
- **Latency.** Every question records the time spent inside the system
  function (generation time, not SQL execution time); the harness reports
  mean, p95, p99 and maximum per system, plus the slowest questions
  behind the tail, in the console output, `results.json`, and the
  report. Accuracy without latency hides the cost of an improvement,
  and a mean without its tail hides the slowest questions. The same
  latencies are also split by outcome — mean and median for correct
  vs incorrect answers, with the incorrect-minus-correct differences —
  so slow failures (time spent on questions still gotten wrong) and
  fast wrong answers (possible early give-up or guessing) are visible
  next to the tail; an outcome that never happened reports no latency
  rather than 0 ms.

## 3. Statistics: evals are experiments

- **Wilson score interval** for each system's accuracy — better coverage
  than the normal approximation at small n and near 0/1.
- **Bootstrap CI** (seeded RNG, percentile method) for accuracy and for the
  A−B difference, as a non-parametric cross-check.
- **McNemar's test** for the A/B comparison, because the systems are
  evaluated on the *same* questions: the data are paired, and an unpaired
  test would throw that information away. We report the discordant counts
  (b, c) alongside the p-value so the test is auditable — and the report
  carries the full per-question win/loss table (both correct, both wrong,
  A only, B only, discordant questions first), so every discordant count
  traces to named questions. The same paired test also runs inside each
  category to locate the improvement, with the raw p-values
  **Holm–Bonferroni** adjusted across the whole category family:
  testing twenty categories at 5% apiece expects about one spurious
  "significant" category by chance, so only the adjusted p-value
  decides significance. Categories with no discordant questions
  (p = 1) still count toward the family — they were tested too — and
  the per-category b/c counts sum to the headline McNemar b/c, so the
  breakdown and the headline cannot disagree.
- **Paired effect size** next to the p-value, because significance is
  not size: Cohen's h (the arcsine-transformed accuracy difference,
  signed B − A, comparable across baselines where a raw
  percentage-point gap is not) and the discordant-pair odds ratio
  b/c. A clean sweep (c = 0) makes the raw ratio infinite, so the
  report says so and carries a Haldane–Anscombe corrected estimate
  (b + 0.5)/(c + 0.5) instead of printing a bare ∞ into
  `results.json`. h carries its own paired bootstrap 95% CI — whole
  questions resampled, so both systems' outcomes on a question move
  together and no discordance is invented — next to the difference
  CI, so a magnitude label whose interval reaches across zero or
  into a smaller band is not read as settled.
- **System-vs-system agreement** next to the difference statistics:
  raw agreement (both correct or both wrong) and Cohen's kappa
  between the two systems' correctness, correcting for the agreement
  the two accuracies alone predict. The both-wrong count rides along
  as the shared failure set — questions neither system solves, which
  McNemar and Cohen's h cannot see. A constant marginal (a perfect or
  always-wrong system) collapses kappa to exactly 0 whatever the
  other system does, and leaves it undefined (0/0, reported as null)
  when both systems are constant alike; that case is flagged in
  `results.json` and the report so the collapsed kappa is never read
  as "no agreement beyond chance" and the raw agreement and
  both-wrong count carry the meaning instead. This is not a
  theoretical corner: system_b is currently perfect on the gold set,
  so its kappa against system_a is 0.000 at 44.6% raw agreement with
  0 both-wrong — the flag is what keeps that honest.
- **Category-stratified accuracy** next to the difficulty-stratified
  headline: the plain mean of the per-category accuracies, so every
  category carries equal weight whatever its size and the largest
  category cannot carry the headline by volume alone. The inflation
  (overall − stratified) per system says whether the big categories
  flatter or drag that system, and the stratified B − A difference
  carries a paired bootstrap CI that resamples within each category
  at fixed category sizes — the interval for the equal-weight
  difference actually reported, not the pooled one. Equal weighting
  amplifies one-question categories, so it is read next to the
  per-category Wilson intervals, not instead of them.
- **Sample-size estimator** (normal approximation for two proportions) so
  "how many gold questions do we need to detect a 5-point improvement?"
  has a number, not a shrug.

## 4. Judge calibration

An automated judge (here, a transparent heuristic simulating an LLM judge
grading natural-language answers) is a *measurement instrument*, and
instruments get calibrated before use:

- A human-labelled set (≥30 examples, deliberately including cases where a
  naive judge is fooled — e.g. the right number attached to the wrong
  symbol, or the right answer in words instead of digits).
- Agreement with humans: **Cohen's kappa**, plus judge **precision/recall**
  for the "correct" class and a full **confusion matrix**.
- Disagreements are data. They are listed and inspected; a judge with
  kappa below ~0.6 should not gate a release, whatever its raw accuracy.
- Calibration is only as good as label coverage: the report carries a
  per-category count of the labels, flagging categories with no labels
  or fewer than 3. A category with no labels is one the kappa says
  nothing about — unmeasured, not good — so growing the label set
  starts there.
- The calibration itself is also split by category (agreement and
  kappa per category in `results.json` and the report), because a
  judge reliable overall can still be fooled in one category. The
  interpretability floor is stricter than the coverage threshold:
  a category with fewer than 5 labels is flagged too few to
  interpret, since a kappa on 1–4 labels sits at an extreme (1.000
  or 0.000) that a single label can flip. Flagged rows stay visible
  for audit; only categories at or above the floor are read as
  evidence, and even those are diagnostics without a per-category CI.

## 5. Non-determinism

Real model systems do not always answer the same way twice. The harness
therefore supports `--runs N`: each system answers each question N times,
and we report **pass-consistency** (mean fraction of runs that are
execution-correct, and the share of questions correct on *every* run).
The rule-based systems in this repo are deterministic, so their consistency
is 1.0 — the machinery is what matters, and it is exercised by the tests
and the CLI so an LLM-backed system can be dropped in unchanged.

A second, orthogonal source of noise is the database itself: the same
questions and systems on a different seeded database can score
differently even with identical questions, because the data the
questions run against changed. The harness therefore evaluates under
two seeds by default (42 and 1234; `--seeds` overrides) and reports
the largest swing of each headline metric across seeds, with a
**stable** verdict when every swing is at most 5pp. Ground truth
stays fair across seeds because each gold SQL is re-executed on that
seed's data. The primary seed's full results remain the top-level
`systems` block, so the regression gate and `--compare` are
unaffected; the per-seed headline numbers live in
`seed_sensitivity` in `results.json` and in the report.

The headline swing does not say *which* questions move, so the same
run also records per-question failure stability in
`seed_failure_stability`: a question that fails under every seed is a
stable failure — a real weakness of the system, present whatever the
data draw, and the failure to fix first — while one that fails under
only some seeds is seed-dependent, a borderline query whose answer
flips with the data. Both are listed per question in `results.json`
and in the report, next to the seed-sensitivity table.

The gold answers themselves are audited the same way, in
`gold_degeneracy_audit`: under each seed, a gold result that is empty
(no rows), all-null (every cell NULL) or zero-only (every cell a
numeric zero) is flagged, because a candidate returning the same
trivial shape scores correct without answering the question — the
question barely discriminates on that draw. The definitions are
strict, so a result mixing nulls, zeros and real values is not
flagged. A question degenerate under every seed needs fixing in the
gold set or the data generator; one degenerate under some seeds only
is seed luck, and its pass/fail should be read next to the
seed-sensitivity table rather than as a system property.

For targeted iteration, `--category` restricts a run to the named gold
categories (e.g. `--category count_by_date_range`), so a fix for one
kind of question can be checked without re-running the whole set. A
filtered run records the filter and the full gold-set size in
`results.json` and in the report header, and its headline numbers are
only comparable to runs on the same subset — never to the full-set
baseline, and the regression gate must only be run on unfiltered
results.

## 6. Regression gates

`results/baseline.json` records the accepted execution accuracy for the
reference system. `regression_gate.py` fails (exit 1) if a new results file
drops more than **2 percentage points** below baseline. Two points is a
policy choice: tight enough to catch real regressions on a gold set of this
size, loose enough not to flap on judge/sampling noise. In CI the gate runs
on every push, after the unit tests and a fresh evaluation.

## 7. Limitations

- Rule-based candidate systems, not LLMs (see README — deliberate, for
  offline reproducibility; the harness boundary is one function).
- Templated gold questions understate the linguistic diversity of real
  users. The mitigation path is logging real questions into the gold set.
- SQLite dialect only; production text-to-SQL evals should also check
  dialect portability and query cost / safety (e.g. full-table scans,
  write statements), which are out of scope here.
- The heuristic judge simulates an LLM judge's *failure modes*; it is not
  a substitute for calibrating a real LLM judge on real model outputs.

## 8. Operating the ground truth

The rules in sections 1–4 are design; the day-to-day procedure for
changing the ground truth — adding gold questions, labelling answers,
reviewing judge disagreements, and the checklist before merging such a
change — lives in [`docs/GUIDELINES.md`](GUIDELINES.md). Read it before
touching `data/gold.jsonl` or `data/human_labels.jsonl`.
