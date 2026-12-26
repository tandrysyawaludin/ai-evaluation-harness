# Evaluation Report — Brokerage Text-to-SQL Agent

Provenance: gold set `data/gold.jsonl` SHA-256 `e383917514ff10694b673f614d892910917f107176e181c710611bc8b9cc8ea1` · harness commit `38743f9cddfb602211f4ae830f5bc05ca3971e6d` — ⚠ working tree had uncommitted changes

Gold set: **65 questions** · DB seed: 42 · Runs per system: 3

## Headline results

| System | Execution accuracy | 95% Wilson CI | 95% bootstrap CI | Exact match | Pass-consistency |
|---|---|---|---|---|---|
| system_a (baseline) | 44.6% (29/65) | [0.332, 0.567] | [0.323, 0.569] | 44.6% | 0.446 |
| system_b (improved) | 100.0% (65/65) | [0.944, 1.000] | [1.000, 1.000] | 92.3% | 1.000 |

## Stratified headline accuracy

The headline accuracy above weights every question equally, so a gold set heavy in easy questions inflates it — this set has easy n=36, medium n=4, hard n=25. The stratified accuracy weights every difficulty equally instead: it is the plain mean of the per-difficulty accuracies, so no difficulty can dominate the headline by volume alone. A system that is strong only where the questions are most numerous scores lower here than in the headline; a system equally strong everywhere scores the same.

| System | Overall accuracy | Stratified accuracy | Inflation (overall − stratified) |
|---|---|---|---|
| system_a | 44.6% (29/65) | 30.1% | +14.5% |
| system_b | 100.0% (65/65) | 100.0% | +0.0% |

The stratified B − A difference is +69.9%, against +55.4% overall. When the two disagree, the stratified number is the one that survives rebalancing the gold set.

## Category-stratified headline accuracy\n
The same guard on the category axis: the headline weights every question equally, so a category's voice is its share of the questions — here the largest category, count_by_date_range (n=10), carries 15.4% of the headline against an equal weight of 5.0% (3.1×), while the smallest, avg_quantity (n=1), carries 1.5%. The category-stratified accuracy weights every one of the 20 categories equally instead — the plain mean of the per-category accuracies — so no category can carry the headline by volume alone. Equal weighting is not free: a one-question category counts as much as the largest, so read this next to the per-category Wilson intervals below, not instead of them.\n
| System | Overall accuracy | Category-stratified accuracy | Inflation (overall − stratified) |
|---|---|---|---|
| system_a | 44.6% (29/65) | 55.0% | -10.4% |
| system_b | 100.0% (65/65) | 100.0% | +0.0% |

The category-stratified B − A difference is +45.0% (paired bootstrap 95% CI [+0.450, +0.450], resampling within each category at fixed category sizes), against +55.4% overall. When the two disagree, the stratified number is the one that survives rebalancing the categories; a positive inflation means the big categories flatter that system, a negative one means they drag it down.
The interval has zero width because every category's per-question B − A difference is constant — inside each category the systems are unanimous — so resampling within categories cannot move the stratified difference. That is a property of this gold set's unanimity, not proof the difference is known exactly; the per-category Wilson intervals still carry the small-n uncertainty.


## Worst-group accuracy

The headline is an average, and an average can look healthy while one kind of question is completely broken. This is each system's lowest per-category and per-difficulty accuracy next to that headline, with the gap between them. Where several groups tie at the minimum, the one shown is the largest — the minimum backed by the most evidence — and every tied group is named below the table. A worst group under 3 questions is flagged thin: a minimum over many small groups is partly a small-sample artefact, which is also why each cell carries its Wilson interval.

| System | Headline | Worst category | Worst difficulty |
|---|---|---|---|
| system_a | 44.6% (29/65) | count_by_date_range — 0.0% (0/10), Wilson CI [0.000, 0.278], -44.6% vs headline | medium — 0.0% (0/4), Wilson CI [0.000, 0.490], -44.6% vs headline |
| system_b | 100.0% (65/65) | count_by_date_range — 100.0% (10/10), Wilson CI [0.722, 1.000], +0.0% vs headline | easy — 100.0% (36/36), Wilson CI [0.904, 1.000], +0.0% vs headline |

- system_a's worst category accuracy (0.0%) is tied across 9 categories: avg_price_by_symbol, avg_quantity_by_side, count_by_country, count_by_date_range, count_by_side, sum_quantity_by_side_symbol, sum_quantity_filled_by_symbol, sum_value_by_country, sum_value_by_side.
- system_a's single worst group is the category count_by_date_range at 0.0% (0/10), 44.6% below its headline.
- system_b's worst category accuracy (100.0%) is tied across 20 categories: avg_price_by_symbol, avg_quantity, avg_quantity_by_side, count_by_account, count_by_country, count_by_date_range, count_by_side, count_by_status, count_total, distinct_count, max_quantity, sum_quantity_by_side_symbol, sum_quantity_by_symbol, sum_quantity_filled_by_symbol, sum_value_by_country, sum_value_by_side, sum_value_by_symbol, top_account_by_orders, top_symbol_by_value, top_symbol_by_volume.
- system_b's worst difficulty accuracy (100.0%) is tied across 3 difficulties: easy, medium, hard.
- system_b's single worst group is the difficulty easy at 100.0% (36/36), 0.0% below its headline.

## Is the improvement real? (paired comparison)

- Accuracy difference (B − A): **+55.4%**, bootstrap 95% CI [+0.431, +0.677]
- McNemar's test (paired, same questions): b = 36 (A wrong, B right), c = 0 (A right, B wrong), p = 5.433e-09
- Effect size: Cohen's h = **+1.679** (large by Cohen's rough 0.2 / 0.5 / 0.8 conventions). Its paired bootstrap 95% CI is [+1.432, +1.932] (whole questions resampled, so both systems' outcomes on a question move together) — the whole interval is above zero. The p-value above says whether the difference is distinguishable from noise; h says how big it is, on an arcsine scale that stays comparable across baselines where a raw percentage-point gap does not.
- Discordant-pair odds ratio (b/c): **∞** (b = 36, c = 0 — B wins every discordant question, so the raw ratio divides by zero; the Haldane–Anscombe corrected estimate (b + 0.5)/(c + 0.5) is 73.0).
- System-vs-system agreement: raw agreement **44.6%** (29/65: 29 both correct, 0 both wrong, 36 B only, 0 A only); Cohen's kappa = **0.000**, against 44.6% agreement expected from the two accuracies alone.
  - ⚠ Constant marginal: system_b is correct on every question, so kappa collapses to 0 whatever the other system does — do not read it as agreement no better than chance. The readable numbers here are the raw agreement and the both-wrong count (0), the shared failures neither system solves.
- Verdict: the difference is **statistically significant at the 5% level**.
- To detect a further 5pp improvement over system_a with 80% power would need ~1562 gold questions per system (normal approximation) — a concrete argument for growing the gold set.

## Per-question win/loss (paired comparison)

Every question, one row: 29 both correct, 0 both wrong, 36 B only (McNemar b), 0 A only (McNemar c). Discordant questions come first — they are the whole paired difference; the rest is agreement.

| ID | Category | Difficulty | system_a | system_b | Outcome |
|---|---|---|---|---|---|
| q005 | count_by_side | easy | ✗ | ✓ | B wins |
| q006 | count_by_side | easy | ✗ | ✓ | B wins |
| q010 | count_by_country | hard | ✗ | ✓ | B wins |
| q011 | count_by_country | hard | ✗ | ✓ | B wins |
| q012 | count_by_country | hard | ✗ | ✓ | B wins |
| q013 | count_by_country | hard | ✗ | ✓ | B wins |
| q024 | avg_price_by_symbol | easy | ✗ | ✓ | B wins |
| q025 | avg_price_by_symbol | easy | ✗ | ✓ | B wins |
| q026 | avg_price_by_symbol | easy | ✗ | ✓ | B wins |
| q027 | avg_price_by_symbol | easy | ✗ | ✓ | B wins |
| q028 | avg_price_by_symbol | easy | ✗ | ✓ | B wins |
| q029 | sum_quantity_by_side_symbol | hard | ✗ | ✓ | B wins |
| q030 | sum_quantity_by_side_symbol | hard | ✗ | ✓ | B wins |
| q031 | sum_quantity_by_side_symbol | hard | ✗ | ✓ | B wins |
| q032 | sum_quantity_by_side_symbol | hard | ✗ | ✓ | B wins |
| q033 | sum_quantity_by_side_symbol | hard | ✗ | ✓ | B wins |
| q034 | sum_quantity_by_side_symbol | hard | ✗ | ✓ | B wins |
| q043 | sum_value_by_side | easy | ✗ | ✓ | B wins |
| q044 | sum_value_by_side | easy | ✗ | ✓ | B wins |
| q049 | avg_quantity_by_side | easy | ✗ | ✓ | B wins |
| q050 | avg_quantity_by_side | easy | ✗ | ✓ | B wins |
| q051 | sum_value_by_country | hard | ✗ | ✓ | B wins |
| q052 | sum_value_by_country | hard | ✗ | ✓ | B wins |
| q053 | sum_quantity_filled_by_symbol | hard | ✗ | ✓ | B wins |
| q054 | sum_quantity_filled_by_symbol | hard | ✗ | ✓ | B wins |
| q055 | sum_quantity_filled_by_symbol | hard | ✗ | ✓ | B wins |
| q056 | count_by_date_range | easy | ✗ | ✓ | B wins |
| q057 | count_by_date_range | easy | ✗ | ✓ | B wins |
| q058 | count_by_date_range | easy | ✗ | ✓ | B wins |
| q059 | count_by_date_range | easy | ✗ | ✓ | B wins |
| q060 | count_by_date_range | medium | ✗ | ✓ | B wins |
| q061 | count_by_date_range | medium | ✗ | ✓ | B wins |
| q062 | count_by_date_range | medium | ✗ | ✓ | B wins |
| q063 | count_by_date_range | medium | ✗ | ✓ | B wins |
| q064 | count_by_date_range | hard | ✗ | ✓ | B wins |
| q065 | count_by_date_range | hard | ✗ | ✓ | B wins |
| q001 | count_total | easy | ✓ | ✓ | Both correct |
| q002 | count_total | easy | ✓ | ✓ | Both correct |
| q003 | count_total | easy | ✓ | ✓ | Both correct |
| q004 | count_total | easy | ✓ | ✓ | Both correct |
| q007 | count_by_status | easy | ✓ | ✓ | Both correct |
| q008 | count_by_status | easy | ✓ | ✓ | Both correct |
| q009 | count_by_status | easy | ✓ | ✓ | Both correct |
| q014 | sum_quantity_by_symbol | easy | ✓ | ✓ | Both correct |
| q015 | sum_quantity_by_symbol | easy | ✓ | ✓ | Both correct |
| q016 | sum_quantity_by_symbol | easy | ✓ | ✓ | Both correct |
| q017 | sum_quantity_by_symbol | easy | ✓ | ✓ | Both correct |
| q018 | sum_quantity_by_symbol | easy | ✓ | ✓ | Both correct |
| q019 | sum_value_by_symbol | hard | ✓ | ✓ | Both correct |
| q020 | sum_value_by_symbol | hard | ✓ | ✓ | Both correct |
| q021 | sum_value_by_symbol | hard | ✓ | ✓ | Both correct |
| q022 | sum_value_by_symbol | hard | ✓ | ✓ | Both correct |
| q023 | sum_value_by_symbol | hard | ✓ | ✓ | Both correct |
| q035 | top_symbol_by_volume | hard | ✓ | ✓ | Both correct |
| q036 | top_symbol_by_value | hard | ✓ | ✓ | Both correct |
| q037 | top_account_by_orders | hard | ✓ | ✓ | Both correct |
| q038 | count_by_account | easy | ✓ | ✓ | Both correct |
| q039 | count_by_account | easy | ✓ | ✓ | Both correct |
| q040 | count_by_account | easy | ✓ | ✓ | Both correct |
| q041 | count_by_account | easy | ✓ | ✓ | Both correct |
| q042 | count_by_account | easy | ✓ | ✓ | Both correct |
| q045 | distinct_count | easy | ✓ | ✓ | Both correct |
| q046 | distinct_count | easy | ✓ | ✓ | Both correct |
| q047 | max_quantity | easy | ✓ | ✓ | Both correct |
| q048 | avg_quantity | easy | ✓ | ✓ | Both correct |

## Seed sensitivity

Same systems, same 65 questions, re-evaluated on 2 database seeds (42, 1234). The gold SQL is re-executed on each seed's data, so the ground truth moves with the data — what varies is only the database contents, never the questions.

| DB seed | system_a | system_b | B − A | McNemar p |
|---|---|---|---|---|
| 42 | 44.6% (29/65) | 100.0% (65/65) | +55.4% | 5.433e-09 |
| 1234 | 44.6% (29/65) | 100.0% (65/65) | +55.4% | 5.433e-09 |

Largest swing across seeds: system_a 0.0%, system_b 0.0%, B − A difference 0.0%.
Verdict: the headline metrics are **stable — every headline metric moves at most 5% across seeds, so the headline numbers are a property of the systems, not of one database draw**.

## Stable vs seed-dependent failures

The seed-sensitivity table above says whether the headline numbers move across seeds; this table says which questions move. A question is a **stable failure** for a system when it fails under every seed (42, 1234): a real weakness, present whatever the data draw — fix these first. It is **seed-dependent** when it fails under some seeds only: the answer flips with the data, so the query is borderline on that draw (a tie broken differently, an empty result on one seed) and the fix is robustness, not a missing capability.

- system_a: **36 stable failure(s)**, **0 seed-dependent failure(s)**.
- system_b: **0 stable failure(s)**, **0 seed-dependent failure(s)**.

| ID | Category | Difficulty | system_a | system_b |
|---|---|---|---|---|
| q005 | count_by_side | easy | stable failure (all seeds) | passing |
| q006 | count_by_side | easy | stable failure (all seeds) | passing |
| q010 | count_by_country | hard | stable failure (all seeds) | passing |
| q011 | count_by_country | hard | stable failure (all seeds) | passing |
| q012 | count_by_country | hard | stable failure (all seeds) | passing |
| q013 | count_by_country | hard | stable failure (all seeds) | passing |
| q024 | avg_price_by_symbol | easy | stable failure (all seeds) | passing |
| q025 | avg_price_by_symbol | easy | stable failure (all seeds) | passing |
| q026 | avg_price_by_symbol | easy | stable failure (all seeds) | passing |
| q027 | avg_price_by_symbol | easy | stable failure (all seeds) | passing |
| q028 | avg_price_by_symbol | easy | stable failure (all seeds) | passing |
| q029 | sum_quantity_by_side_symbol | hard | stable failure (all seeds) | passing |
| q030 | sum_quantity_by_side_symbol | hard | stable failure (all seeds) | passing |
| q031 | sum_quantity_by_side_symbol | hard | stable failure (all seeds) | passing |
| q032 | sum_quantity_by_side_symbol | hard | stable failure (all seeds) | passing |
| q033 | sum_quantity_by_side_symbol | hard | stable failure (all seeds) | passing |
| q034 | sum_quantity_by_side_symbol | hard | stable failure (all seeds) | passing |
| q043 | sum_value_by_side | easy | stable failure (all seeds) | passing |
| q044 | sum_value_by_side | easy | stable failure (all seeds) | passing |
| q049 | avg_quantity_by_side | easy | stable failure (all seeds) | passing |
| q050 | avg_quantity_by_side | easy | stable failure (all seeds) | passing |
| q051 | sum_value_by_country | hard | stable failure (all seeds) | passing |
| q052 | sum_value_by_country | hard | stable failure (all seeds) | passing |
| q053 | sum_quantity_filled_by_symbol | hard | stable failure (all seeds) | passing |
| q054 | sum_quantity_filled_by_symbol | hard | stable failure (all seeds) | passing |
| q055 | sum_quantity_filled_by_symbol | hard | stable failure (all seeds) | passing |
| q056 | count_by_date_range | easy | stable failure (all seeds) | passing |
| q057 | count_by_date_range | easy | stable failure (all seeds) | passing |
| q058 | count_by_date_range | easy | stable failure (all seeds) | passing |
| q059 | count_by_date_range | easy | stable failure (all seeds) | passing |
| q060 | count_by_date_range | medium | stable failure (all seeds) | passing |
| q061 | count_by_date_range | medium | stable failure (all seeds) | passing |
| q062 | count_by_date_range | medium | stable failure (all seeds) | passing |
| q063 | count_by_date_range | medium | stable failure (all seeds) | passing |
| q064 | count_by_date_range | hard | stable failure (all seeds) | passing |
| q065 | count_by_date_range | hard | stable failure (all seeds) | passing |

Reading: if a system shows only seed-dependent failures, its headline accuracy is a property of the data draw as much as of the system — more seeds would move it. Stable failures are the ones a fix can reliably remove, whatever the next database draw looks like.

## Gold-answer degeneracy audit

A gold result can itself be weakly discriminating: **empty** (no rows), **all-null** (every cell NULL) or **zero-only** (every cell a numeric zero). A candidate returning the same trivial shape scores correct without answering the question, so such a question says little about either system on that data draw. The definitions are strict — a result mixing nulls, zeros and real values still discriminates and is not flagged. Gold SQL is re-executed under each DB seed (42, 1234).

| DB seed | Gold questions | Degenerate | Empty | All-null | Zero-only |
|---|---:|---:|---:|---:|---:|
| 42 | 65 | 1 (2%) | 0 | 0 | 1 |
| 1234 | 65 | 0 (0%) | 0 | 0 | 0 |

1 question(s) degenerate under at least one seed: **0 under every seed**, **1 under some seeds only**.

| ID | Category | Difficulty | Status | Kind by seed |
|---|---|---|---|---|
| q064 | count_by_date_range | hard | degenerate (some seeds) | 42: zero_only; 1234: — |

Reading: a question degenerate under every seed needs fixing in the gold set or the data generator — it cannot discriminate on any draw. One degenerate under some seeds only is seed luck: its score contribution moves with the database contents, so read its pass/fail next to the seed-sensitivity table, not as a system property.

## Latency (per-question generation time, first pass)

| System | Mean | Mean 95% bootstrap CI | p95 | p99 | Max |
|---|---|---|---|---|---|
| system_a | 0.03 ms | [0.01, 0.08] ms | 0.02 ms | 1.09 ms | 1.09 ms |
| system_b | 0.01 ms | [0.01, 0.01] ms | 0.02 ms | 0.05 ms | 0.05 ms |

The p99 and maximum are the tail profile: p95 covers the slowest 5% of questions, p99 the slowest 1%, and the maximum is the single slowest question, so a good mean cannot hide a bad tail. The slowest questions behind each tail:

- system_a slowest: q001 (count_total, easy, 1.09 ms), q002 (count_total, easy, 0.02 ms), q006 (count_by_side, easy, 0.02 ms), q043 (sum_value_by_side, easy, 0.02 ms), q005 (count_by_side, easy, 0.01 ms).
- system_b slowest: q054 (sum_quantity_filled_by_symbol, hard, 0.05 ms), q001 (count_total, easy, 0.04 ms), q007 (count_by_status, easy, 0.03 ms), q053 (sum_quantity_filled_by_symbol, hard, 0.02 ms), q049 (avg_quantity_by_side, easy, 0.02 ms).

Latency by outcome — the same latencies split by whether the answer was correct, so slow failures and fast wrong answers are visible next to the tail. A positive difference means incorrect answers are slower than correct ones; "—" means that outcome never happened, so there is no latency for it (not a 0 ms latency).

| System | Correct n | Correct mean | Correct median | Incorrect n | Incorrect mean | Incorrect median | Mean diff (incorrect − correct) | Median diff (incorrect − correct) |
|---|---|---|---|---|---|---|---|---|
| system_a | 29 | 0.05 ms | 0.01 ms | 36 | 0.01 ms | 0.01 ms | -0.04 ms | +0.00 ms |
| system_b | 65 | 0.01 ms | 0.01 ms | 0 | — | — | — | — |

Reading: incorrect answers much slower than correct ones mean the system spends its time budget on questions it still gets wrong; incorrect answers much faster can mean it gives up or guesses quickly on the hard questions instead of working on them. Read the median next to the mean — a mean gap with no median gap is a few very slow failures, not a typical failure being slow.

The rule-based systems here answer in well under a millisecond, so these numbers are a floor, not a finding: they exist so that when an LLM-backed system is dropped into the same harness boundary, its latency cost shows up next to its accuracy gain instead of hiding behind it. A system that is 5 points more accurate but 100x slower is a different trade-off, and this table is where it becomes visible.

The bootstrap CI is the uncertainty on the mean: it resamples the per-question latencies, so a handful of very slow questions widens it. Read the interval next to the p95 — a mean whose interval is wide while the p95 sits far above it is a mean driven by its tail, not by typical questions, and the two systems' intervals say whether a mean-latency gap between them is real or just a few slow questions landing on one side.

## Flaky questions (pass-consistency across repeated runs)

Each system answered every question 3 times in the repeated runs (plus the recorded first pass). A question that is right on some runs and wrong on others is flaky: its contribution to the headline accuracy is luck, not capability. For a deterministic system this list is empty — which is itself the finding. A non-deterministic system (for example an LLM-backed one) will show its wobble here first, before it shows up as noise in the headline number.

- system_a: **0 flaky questions** — every question was correct on every run or wrong on every run.
- system_b: **0 flaky questions** — every question was correct on every run or wrong on every run.

## Per-category accuracy

A category's headline percentage alone overstates how much is known when the category holds only a handful of questions: 100% on n=4 has a Wilson interval roughly [0.40, 1.00]. Read the interval, not just the point estimate — a wide interval means the category needs more questions before its accuracy can be trusted.

The B − A column is the paired difference inside the category, with its own bootstrap 95% CI: both systems answer the same questions, so this interval is narrower than the two Wilson intervals would suggest, and an interval that excludes 0 is evidence B really is better (or worse) than A *on that kind of question* — the headline difference alone cannot say where the improvement lives.

| Category | n | system_a | system_a 95% Wilson CI | system_b | system_b 95% Wilson CI | B − A | B − A 95% bootstrap CI |
|---|---|---|---|---|---|---|---|
| avg_price_by_symbol | 5 | 0% | [0.000, 0.434] | 100% | [0.566, 1.000] | +100% | [1.000, 1.000] |
| avg_quantity | 1 | 100% | [0.207, 1.000] | 100% | [0.207, 1.000] | +0% | [0.000, 0.000] |
| avg_quantity_by_side | 2 | 0% | [0.000, 0.658] | 100% | [0.342, 1.000] | +100% | [1.000, 1.000] |
| count_by_account | 5 | 100% | [0.566, 1.000] | 100% | [0.566, 1.000] | +0% | [0.000, 0.000] |
| count_by_country | 4 | 0% | [0.000, 0.490] | 100% | [0.510, 1.000] | +100% | [1.000, 1.000] |
| count_by_date_range | 10 | 0% | [0.000, 0.278] | 100% | [0.722, 1.000] | +100% | [1.000, 1.000] |
| count_by_side | 2 | 0% | [0.000, 0.658] | 100% | [0.342, 1.000] | +100% | [1.000, 1.000] |
| count_by_status | 3 | 100% | [0.438, 1.000] | 100% | [0.438, 1.000] | +0% | [0.000, 0.000] |
| count_total | 4 | 100% | [0.510, 1.000] | 100% | [0.510, 1.000] | +0% | [0.000, 0.000] |
| distinct_count | 2 | 100% | [0.342, 1.000] | 100% | [0.342, 1.000] | +0% | [0.000, 0.000] |
| max_quantity | 1 | 100% | [0.207, 1.000] | 100% | [0.207, 1.000] | +0% | [0.000, 0.000] |
| sum_quantity_by_side_symbol | 6 | 0% | [0.000, 0.390] | 100% | [0.610, 1.000] | +100% | [1.000, 1.000] |
| sum_quantity_by_symbol | 5 | 100% | [0.566, 1.000] | 100% | [0.566, 1.000] | +0% | [0.000, 0.000] |
| sum_quantity_filled_by_symbol | 3 | 0% | [0.000, 0.562] | 100% | [0.438, 1.000] | +100% | [1.000, 1.000] |
| sum_value_by_country | 2 | 0% | [0.000, 0.658] | 100% | [0.342, 1.000] | +100% | [1.000, 1.000] |
| sum_value_by_side | 2 | 0% | [0.000, 0.658] | 100% | [0.342, 1.000] | +100% | [1.000, 1.000] |
| sum_value_by_symbol | 5 | 100% | [0.566, 1.000] | 100% | [0.566, 1.000] | +0% | [0.000, 0.000] |
| top_account_by_orders | 1 | 100% | [0.207, 1.000] | 100% | [0.207, 1.000] | +0% | [0.000, 0.000] |
| top_symbol_by_value | 1 | 100% | [0.207, 1.000] | 100% | [0.207, 1.000] | +0% | [0.000, 0.000] |
| top_symbol_by_volume | 1 | 100% | [0.207, 1.000] | 100% | [0.207, 1.000] | +0% | [0.000, 0.000] |

## Per-category McNemar tests (Holm–Bonferroni corrected)

The headline McNemar test says whether B beats A overall; these paired tests run inside each category to say where. Testing many categories at once manufactures false positives — at alpha = 0.05, a family of 20 categories expects about 1.0 "significant" category by chance alone even when the systems are identical — so the raw p-values are Holm–Bonferroni adjusted across the whole family (including categories with no discordant questions, which were still tested) and only the adjusted column decides significance. Holm controls the family-wise error rate without assuming the categories are independent, and is less conservative than plain Bonferroni, which matters when most categories hold only a handful of questions. The b/c counts are the discordant questions the test runs on (b: A wrong, B right; c: A right, B wrong) and sum to the headline McNemar b/c above.

| Category | n | b (A wrong, B right) | c (A right, B wrong) | Raw p | Holm-adjusted p | Significant after correction? |
|---|---|---|---|---|---|---|
| avg_price_by_symbol | 5 | 5 | 0 | 0.0625 | 1 | no |
| avg_quantity | 1 | 0 | 0 | 1 | 1 | no |
| avg_quantity_by_side | 2 | 2 | 0 | 0.5 | 1 | no |
| count_by_account | 5 | 0 | 0 | 1 | 1 | no |
| count_by_country | 4 | 4 | 0 | 0.125 | 1 | no |
| count_by_date_range | 10 | 10 | 0 | 0.001953 | 0.03906 | yes |
| count_by_side | 2 | 2 | 0 | 0.5 | 1 | no |
| count_by_status | 3 | 0 | 0 | 1 | 1 | no |
| count_total | 4 | 0 | 0 | 1 | 1 | no |
| distinct_count | 2 | 0 | 0 | 1 | 1 | no |
| max_quantity | 1 | 0 | 0 | 1 | 1 | no |
| sum_quantity_by_side_symbol | 6 | 6 | 0 | 0.03125 | 0.5938 | no |
| sum_quantity_by_symbol | 5 | 0 | 0 | 1 | 1 | no |
| sum_quantity_filled_by_symbol | 3 | 3 | 0 | 0.25 | 1 | no |
| sum_value_by_country | 2 | 2 | 0 | 0.5 | 1 | no |
| sum_value_by_side | 2 | 2 | 0 | 0.5 | 1 | no |
| sum_value_by_symbol | 5 | 0 | 0 | 1 | 1 | no |
| top_account_by_orders | 1 | 0 | 0 | 1 | 1 | no |
| top_symbol_by_value | 1 | 0 | 0 | 1 | 1 | no |
| top_symbol_by_volume | 1 | 0 | 0 | 1 | 1 | no |

2 of 20 categories are significant at alpha = 0.05 before correction; **1 remains significant after Holm–Bonferroni correction**: count_by_date_range.
Significant raw but not after correction: sum_quantity_by_side_symbol — exactly the false-positive risk the correction exists for; treat those categories as unproven, not as wins, until they hold more questions.
11 categories have no discordant questions (b = c = 0, p = 1): avg_quantity, count_by_account, count_by_status, count_total, distinct_count, max_quantity, sum_quantity_by_symbol, sum_value_by_symbol, top_account_by_orders, top_symbol_by_value, top_symbol_by_volume — the systems agree there, so there is no difference for the test to find.

## Exact-match gap by category

Execution accuracy says the answer is right; exact match says the SQL is the gold SQL. The gap is the questions a system got right by a different query — the same answer reached another way. A gap concentrated in one category means the gold SQL there is one of several equivalent forms, so exact-match rate understates the system there; a zero gap means that when the system is right it writes exactly the gold query. Read the gap before trusting exact match as a proxy for correctness: a system can be 100% execution-correct in a category and still show a large gap, and that is a property of the gold SQL, not a failure of the system.

| Category | n | system_a exec | system_a exact | system_a gap | system_b exec | system_b exact | system_b gap |
|---|---|---|---|---|---|---|---|
| avg_price_by_symbol | 5 | 0 (0%) | 0 (0%) | 0 (0%) | 5 (100%) | 5 (100%) | 0 (0%) |
| avg_quantity | 1 | 1 (100%) | 1 (100%) | 0 (0%) | 1 (100%) | 1 (100%) | 0 (0%) |
| avg_quantity_by_side | 2 | 0 (0%) | 0 (0%) | 0 (0%) | 2 (100%) | 2 (100%) | 0 (0%) |
| count_by_account | 5 | 5 (100%) | 5 (100%) | 0 (0%) | 5 (100%) | 5 (100%) | 0 (0%) |
| count_by_country | 4 | 0 (0%) | 0 (0%) | 0 (0%) | 4 (100%) | 4 (100%) | 0 (0%) |
| count_by_date_range | 10 | 0 (0%) | 0 (0%) | 0 (0%) | 10 (100%) | 5 (50%) | 5 (50%) |
| count_by_side | 2 | 0 (0%) | 0 (0%) | 0 (0%) | 2 (100%) | 2 (100%) | 0 (0%) |
| count_by_status | 3 | 3 (100%) | 3 (100%) | 0 (0%) | 3 (100%) | 3 (100%) | 0 (0%) |
| count_total | 4 | 4 (100%) | 4 (100%) | 0 (0%) | 4 (100%) | 4 (100%) | 0 (0%) |
| distinct_count | 2 | 2 (100%) | 2 (100%) | 0 (0%) | 2 (100%) | 2 (100%) | 0 (0%) |
| max_quantity | 1 | 1 (100%) | 1 (100%) | 0 (0%) | 1 (100%) | 1 (100%) | 0 (0%) |
| sum_quantity_by_side_symbol | 6 | 0 (0%) | 0 (0%) | 0 (0%) | 6 (100%) | 6 (100%) | 0 (0%) |
| sum_quantity_by_symbol | 5 | 5 (100%) | 5 (100%) | 0 (0%) | 5 (100%) | 5 (100%) | 0 (0%) |
| sum_quantity_filled_by_symbol | 3 | 0 (0%) | 0 (0%) | 0 (0%) | 3 (100%) | 3 (100%) | 0 (0%) |
| sum_value_by_country | 2 | 0 (0%) | 0 (0%) | 0 (0%) | 2 (100%) | 2 (100%) | 0 (0%) |
| sum_value_by_side | 2 | 0 (0%) | 0 (0%) | 0 (0%) | 2 (100%) | 2 (100%) | 0 (0%) |
| sum_value_by_symbol | 5 | 5 (100%) | 5 (100%) | 0 (0%) | 5 (100%) | 5 (100%) | 0 (0%) |
| top_account_by_orders | 1 | 1 (100%) | 1 (100%) | 0 (0%) | 1 (100%) | 1 (100%) | 0 (0%) |
| top_symbol_by_value | 1 | 1 (100%) | 1 (100%) | 0 (0%) | 1 (100%) | 1 (100%) | 0 (0%) |
| top_symbol_by_volume | 1 | 1 (100%) | 1 (100%) | 0 (0%) | 1 (100%) | 1 (100%) | 0 (0%) |

Overall gap: system_a 0 of 65 (0%), system_b 5 of 65 (8%).
The gap is concentrated: 5 of system_b's 5 gap questions sit in count_by_date_range — its month questions are written with `strftime('%Y-%m', order_date)` where the gold SQL uses `BETWEEN`, the same filter in another form.

## Per-difficulty accuracy

Same reading as the per-category table: a difficulty's headline percentage alone overstates how much is known when the difficulty holds only a handful of questions. Read the interval, not just the point estimate — a wide interval means the difficulty needs more questions before its accuracy can be trusted.

The B − A column is the paired difference inside the difficulty, with its own bootstrap 95% CI — the same reading as in the per-category table: an interval that excludes 0 is evidence B really is better (or worse) than A *at that difficulty*, so the improvement can be located by difficulty as well as by category. A difficulty where the interval covers 0 is one where the headline gap could be a handful of questions either way.

| Difficulty | n | system_a | system_a 95% Wilson CI | system_b | system_b 95% Wilson CI | B − A | B − A 95% bootstrap CI |
|---|---|---|---|---|---|---|---|
| easy | 36 | 58% | [0.422, 0.729] | 100% | [0.904, 1.000] | +42% | [0.250, 0.583] |
| medium | 4 | 0% | [0.000, 0.490] | 100% | [0.510, 1.000] | +100% | [1.000, 1.000] |
| hard | 25 | 32% | [0.172, 0.516] | 100% | [0.867, 1.000] | +68% | [0.480, 0.840] |

## Difficulty monotonicity

Accuracy should fall easy → medium → hard: harder questions should be harder. A system that scores higher on a harder difficulty than on an easier one is a warning — either the difficulty labels are wrong for those questions, or the system has a blind spot on the "easier" kind. Check the n in the table above before reading much into a gap: a violation on a 4-question cell is a handful of questions, not a pattern.

- system_a: **not monotonic** — hard 32% (n=25) beats medium 0% (n=4) by 32%.
- system_b: **monotonic** — accuracy falls easy → medium → hard as it should.

## Observed difficulty index

The declared difficulty is a label written when the question was authored; the observed difficulty is what the systems actually do with it. A question's observed pass rate is the mean of the two systems' fractions correct over the repeated runs, so 0 means neither system ever passes it and 1 means both pass it every time. Read the per-difficulty means against the labels: if a harder difficulty averages above an easier one, the ladder itself is suspect — and the flagged questions are the individual labels to re-check first. A flag is a candidate for re-labelling, not a verdict: a question can be hard for a system because of a blind spot rather than intrinsic difficulty.

| Difficulty | n | Mean observed pass rate |
|---|---|---|
| easy | 36 | 0.79 |
| medium | 4 | 0.50 |
| hard | 25 | 0.66 |

**8 easier than labelled** (labelled medium / hard, observed pass rate 1.00 — both systems pass them every time):

| ID | Category | Labelled |
|---|---|---|
| q019 | sum_value_by_symbol | hard |
| q020 | sum_value_by_symbol | hard |
| q021 | sum_value_by_symbol | hard |
| q022 | sum_value_by_symbol | hard |
| q023 | sum_value_by_symbol | hard |
| q035 | top_symbol_by_volume | hard |
| q036 | top_symbol_by_value | hard |
| q037 | top_account_by_orders | hard |


## Gold-set coverage matrix

Every category × difficulty cell should hold enough questions for its per-category and per-difficulty numbers to mean something. A cell with fewer than 3 questions is **thin**; an empty cell means that difficulty is unmeasured for that category at all. Growing the gold set should start with the empty cells, then the thin ones.

| Category | easy | medium | hard |
|---|---|---|---|
| avg_price_by_symbol | 5 | 0 ⚠ empty | 0 ⚠ empty |
| avg_quantity | 1 ⚠ thin | 0 ⚠ empty | 0 ⚠ empty |
| avg_quantity_by_side | 2 ⚠ thin | 0 ⚠ empty | 0 ⚠ empty |
| count_by_account | 5 | 0 ⚠ empty | 0 ⚠ empty |
| count_by_country | 0 ⚠ empty | 0 ⚠ empty | 4 |
| count_by_date_range | 4 | 4 | 2 ⚠ thin |
| count_by_side | 2 ⚠ thin | 0 ⚠ empty | 0 ⚠ empty |
| count_by_status | 3 | 0 ⚠ empty | 0 ⚠ empty |
| count_total | 4 | 0 ⚠ empty | 0 ⚠ empty |
| distinct_count | 2 ⚠ thin | 0 ⚠ empty | 0 ⚠ empty |
| max_quantity | 1 ⚠ thin | 0 ⚠ empty | 0 ⚠ empty |
| sum_quantity_by_side_symbol | 0 ⚠ empty | 0 ⚠ empty | 6 |
| sum_quantity_by_symbol | 5 | 0 ⚠ empty | 0 ⚠ empty |
| sum_quantity_filled_by_symbol | 0 ⚠ empty | 0 ⚠ empty | 3 |
| sum_value_by_country | 0 ⚠ empty | 0 ⚠ empty | 2 ⚠ thin |
| sum_value_by_side | 2 ⚠ thin | 0 ⚠ empty | 0 ⚠ empty |
| sum_value_by_symbol | 0 ⚠ empty | 0 ⚠ empty | 5 |
| top_account_by_orders | 0 ⚠ empty | 0 ⚠ empty | 1 ⚠ thin |
| top_symbol_by_value | 0 ⚠ empty | 0 ⚠ empty | 1 ⚠ thin |
| top_symbol_by_volume | 0 ⚠ empty | 0 ⚠ empty | 1 ⚠ thin |

Coverage: 11 of 60 cells have at least 3 questions, 11 thin, 38 empty.
Empty cells: avg_price_by_symbol / medium, avg_price_by_symbol / hard, avg_quantity / medium, avg_quantity / hard, avg_quantity_by_side / medium, avg_quantity_by_side / hard, count_by_account / medium, count_by_account / hard, count_by_country / easy, count_by_country / medium, count_by_side / medium, count_by_side / hard, count_by_status / medium, count_by_status / hard, count_total / medium, count_total / hard, distinct_count / medium, distinct_count / hard, max_quantity / medium, max_quantity / hard, sum_quantity_by_side_symbol / easy, sum_quantity_by_side_symbol / medium, sum_quantity_by_symbol / medium, sum_quantity_by_symbol / hard, sum_quantity_filled_by_symbol / easy, sum_quantity_filled_by_symbol / medium, sum_value_by_country / easy, sum_value_by_country / medium, sum_value_by_side / medium, sum_value_by_side / hard, sum_value_by_symbol / easy, sum_value_by_symbol / medium, top_account_by_orders / easy, top_account_by_orders / medium, top_symbol_by_value / easy, top_symbol_by_value / medium, top_symbol_by_volume / easy, top_symbol_by_volume / medium.
Thin cells: avg_quantity / easy (1), avg_quantity_by_side / easy (2), count_by_date_range / hard (2), count_by_side / easy (2), distinct_count / easy (2), max_quantity / easy (1), sum_value_by_country / hard (2), sum_value_by_side / easy (2), top_account_by_orders / hard (1), top_symbol_by_value / hard (1), top_symbol_by_volume / hard (1).

## Category concentration profile

Per-category accuracy only stratifies the headline if no one category carries it. This profile weights the categories by their share of the gold set: the largest share, the Shannon entropy of the shares, and the effective number of categories (2 ** entropy) — the number of evenly sized categories this set behaves like. A largest share above 25% is flagged **dominated**: the headline then mostly measures that one category, however many categories exist.

| Category | n | Share |
|---|---|---|
| count_by_date_range | 10 | 15.4% ⚠ largest |
| sum_quantity_by_side_symbol | 6 | 9.2% |
| avg_price_by_symbol | 5 | 7.7% |
| count_by_account | 5 | 7.7% |
| sum_quantity_by_symbol | 5 | 7.7% |
| sum_value_by_symbol | 5 | 7.7% |
| count_by_country | 4 | 6.2% |
| count_total | 4 | 6.2% |
| count_by_status | 3 | 4.6% |
| sum_quantity_filled_by_symbol | 3 | 4.6% |
| avg_quantity_by_side | 2 | 3.1% |
| count_by_side | 2 | 3.1% |
| distinct_count | 2 | 3.1% |
| sum_value_by_country | 2 | 3.1% |
| sum_value_by_side | 2 | 3.1% |
| avg_quantity | 1 | 1.5% |
| max_quantity | 1 | 1.5% |
| top_account_by_orders | 1 | 1.5% |
| top_symbol_by_value | 1 | 1.5% |
| top_symbol_by_volume | 1 | 1.5% |

Largest category: count_by_date_range with 10 of 65 questions (15.4%). Shannon entropy 4.01 bits of a maximum 4.32 bits for 20 categories (normalised 0.93); effective number of categories 16.1.
Verdict: the gold set is **not dominated — no category exceeds 25% of the gold set, so the headline is not carried by one category by volume alone**.

## Gold SQL complexity profile

Each gold question is profiled by its gold SQL: how many joins, how many WHERE filters, and how many aggregate calls (COUNT / SUM / AVG / MIN / MAX) it carries. A BETWEEN range counts as one filter. The table summarises each category; the per-question profile is in results.json. Read it against the difficulty labels: a category labelled easy whose SQL joins two tables and filters twice is mislabelled, not easy — and a category whose failures cluster where its SQL is most complex points at a capability gap, not a labelling one.

| Category | n | Mean joins | Mean filters | Mean aggregates | Mean total | Max total |
|---|---|---|---|---|---|---|
| avg_price_by_symbol | 5 | 0.00 | 1.00 | 1.00 | 2.00 | 2 |
| avg_quantity | 1 | 0.00 | 0.00 | 1.00 | 1.00 | 1 |
| avg_quantity_by_side | 2 | 0.00 | 1.00 | 1.00 | 2.00 | 2 |
| count_by_account | 5 | 0.00 | 1.00 | 1.00 | 2.00 | 2 |
| count_by_country | 4 | 2.00 | 1.00 | 1.00 | 4.00 | 4 |
| count_by_date_range | 10 | 0.00 | 1.20 | 1.00 | 2.20 | 3 |
| count_by_side | 2 | 0.00 | 1.00 | 1.00 | 2.00 | 2 |
| count_by_status | 3 | 0.00 | 1.00 | 1.00 | 2.00 | 2 |
| count_total | 4 | 0.00 | 0.00 | 1.00 | 1.00 | 1 |
| distinct_count | 2 | 0.00 | 0.00 | 1.00 | 1.00 | 1 |
| max_quantity | 1 | 0.00 | 0.00 | 1.00 | 1.00 | 1 |
| sum_quantity_by_side_symbol | 6 | 0.00 | 2.00 | 1.00 | 3.00 | 3 |
| sum_quantity_by_symbol | 5 | 0.00 | 1.00 | 1.00 | 2.00 | 2 |
| sum_quantity_filled_by_symbol | 3 | 0.00 | 2.00 | 1.00 | 3.00 | 3 |
| sum_value_by_country | 2 | 2.00 | 1.00 | 1.00 | 4.00 | 4 |
| sum_value_by_side | 2 | 0.00 | 1.00 | 1.00 | 2.00 | 2 |
| sum_value_by_symbol | 5 | 0.00 | 1.00 | 1.00 | 2.00 | 2 |
| top_account_by_orders | 1 | 0.00 | 0.00 | 1.00 | 1.00 | 1 |
| top_symbol_by_value | 1 | 0.00 | 0.00 | 1.00 | 1.00 | 1 |
| top_symbol_by_volume | 1 | 0.00 | 0.00 | 1.00 | 1.00 | 1 |

Overall across 65 questions: mean 0.18 joins, 1.00 filters, 1.00 aggregates per question (mean total 2.18).

Most complex questions: q010 (count_by_country, 2 join(s), 1 filter(s), 1 aggregate(s)), q011 (count_by_country, 2 join(s), 1 filter(s), 1 aggregate(s)), q012 (count_by_country, 2 join(s), 1 filter(s), 1 aggregate(s)), q013 (count_by_country, 2 join(s), 1 filter(s), 1 aggregate(s)), q051 (sum_value_by_country, 2 join(s), 1 filter(s), 1 aggregate(s)).

## Candidate-vs-gold SQL complexity delta

The gold profile above says what the questions demand; this says what each system actually writes. Every candidate statement is profiled with the same joins / filters / aggregates counter and the delta is candidate minus gold: positive is **over-built** (extra parts the question did not need), negative is **under-built** (a dropped join or filter). Split by outcome, harmless verbosity (over-built but correct) separates from the gap that costs accuracy. Matched total is not an exact profile match — dropping a join and adding a filter nets to zero while building a different query. Answers with no SQL are counted but excluded from the means: no query is a generation failure, not an under-built one.

| System | Outcome | n | With SQL | Mean Δ joins | Mean Δ filters | Mean Δ aggregates | Mean Δ total | Mean |Δ total| | Over-built | Under-built | Matched total | Exact profile |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| system_a | overall | 65 | 65 | -0.18 | -0.48 | +0.00 | -0.66 | 0.66 | 0 | 31 | 34 | 34 |
| system_a | correct | 29 | 29 | +0.00 | +0.00 | +0.00 | +0.00 | 0.00 | 0 | 0 | 29 | 29 |
| system_a | incorrect | 36 | 36 | -0.33 | -0.86 | +0.00 | -1.19 | 1.19 | 0 | 31 | 5 | 5 |
| system_b | overall | 65 | 65 | +0.00 | +0.00 | +0.00 | +0.00 | 0.00 | 0 | 0 | 65 | 65 |
| system_b | correct | 65 | 65 | +0.00 | +0.00 | +0.00 | +0.00 | 0.00 | 0 | 0 | 65 | 65 |
| system_b | incorrect | 0 | 0 | — | — | — | — | — | 0 | 0 | 0 | 0 |

system_a: incorrect mean Δ total -1.19 vs correct +0.00 (incorrect − correct -1.19; mean |Δ total| gap +1.19) — failures are under-built relative to correct answers — missing query parts, not extra ones.
system_a most under-built: q010 (count_by_country, Δ total -3, incorrect), q011 (count_by_country, Δ total -3, incorrect), q012 (count_by_country, Δ total -3, incorrect), q013 (count_by_country, Δ total -3, incorrect), q051 (sum_value_by_country, Δ total -3, incorrect).
system_b: no correct-vs-incorrect delta comparison — one outcome produced no candidate SQL.

## Gold SQL construct coverage\n
Category balance does not say what SQL a system must be able to write. This profile counts, over the gold SQL, how many questions exercise each construct: **absent** means no gold query uses it, so the headline accuracy measures nothing about that capability; **thin** (fewer than 3 questions) means a reading on it would rest on too little. Growing the gold set should start with the absent constructs.\n
| Construct | Questions | Share | Categories | Status |
|---|---|---|---|---|
| aggregate function | 65 | 100.0% | 20 | covered |
| WHERE clause | 54 | 83.1% | 13 | covered |
| BETWEEN | 10 | 15.4% | 1 | covered |
| JOIN | 6 | 9.2% | 2 | covered |
| GROUP BY | 3 | 4.6% | 3 | covered |
| LIMIT | 3 | 4.6% | 3 | covered |
| ORDER BY | 3 | 4.6% | 3 | covered |
| DISTINCT | 2 | 3.1% | 1 | thin ⚠ |
| CASE expression | 0 | 0.0% | 0 | absent ⚠ |
| HAVING | 0 | 0.0% | 0 | absent ⚠ |
| IN list | 0 | 0.0% | 0 | absent ⚠ |
| IS NULL | 0 | 0.0% | 0 | absent ⚠ |
| LIKE | 0 | 0.0% | 0 | absent ⚠ |
| subquery | 0 | 0.0% | 0 | absent ⚠ |
| UNION | 0 | 0.0% | 0 | absent ⚠ |

7 of 15 constructs are covered by at least 3 of the 65 gold questions.
Absent — unmeasured by this gold set: CASE expression, HAVING, IN list, IS NULL, LIKE, subquery, UNION.
Thin: DISTINCT (2).

## Per-construct accuracy

Construct coverage above counts the questions exercising each construct; this says whether the systems can write it. Each row is the accuracy on exactly the questions whose gold SQL uses that construct, with a Wilson 95% CI — a construct carried by a handful of questions can show 100% while meaning almost nothing. Constructs overlap (one question can carry WHERE, JOIN and an aggregate at once), so the rows are readings on overlapping subsets, not a partition of the gold set. **Absent** rows are unmeasured capabilities, not failures; **thin** rows (fewer than 3 questions) rest on too little to read.

| Construct | n | system_a | 95% Wilson CI | system_b | 95% Wilson CI | B − A | Status |
|---|---|---|---|---|---|---|---|
| WHERE clause | 54 | 33.3% (18/54) | [0.222, 0.466] | 100.0% (54/54) | [0.934, 1.000] | +66.7% | covered |
| JOIN | 6 | 0.0% (0/6) | [0.000, 0.390] | 100.0% (6/6) | [0.610, 1.000] | +100.0% | covered |
| aggregate function | 65 | 44.6% (29/65) | [0.332, 0.567] | 100.0% (65/65) | [0.944, 1.000] | +55.4% | covered |
| DISTINCT | 2 | 100.0% (2/2) | [0.342, 1.000] | 100.0% (2/2) | [0.342, 1.000] | +0.0% | thin ⚠ |
| GROUP BY | 3 | 100.0% (3/3) | [0.438, 1.000] | 100.0% (3/3) | [0.438, 1.000] | +0.0% | covered |
| HAVING | 0 | — | — | — | — | — | absent ⚠ |
| ORDER BY | 3 | 100.0% (3/3) | [0.438, 1.000] | 100.0% (3/3) | [0.438, 1.000] | +0.0% | covered |
| LIMIT | 3 | 100.0% (3/3) | [0.438, 1.000] | 100.0% (3/3) | [0.438, 1.000] | +0.0% | covered |
| BETWEEN | 10 | 0.0% (0/10) | [0.000, 0.278] | 100.0% (10/10) | [0.722, 1.000] | +100.0% | covered |
| IN list | 0 | — | — | — | — | — | absent ⚠ |
| LIKE | 0 | — | — | — | — | — | absent ⚠ |
| IS NULL | 0 | — | — | — | — | — | absent ⚠ |
| CASE expression | 0 | — | — | — | — | — | absent ⚠ |
| subquery | 0 | — | — | — | — | — | absent ⚠ |
| UNION | 0 | — | — | — | — | — | absent ⚠ |

Absent — no accuracy exists to report: HAVING, IN list, LIKE, IS NULL, CASE expression, subquery, UNION.
Thin — read the interval, not the percentage: DISTINCT (2).

## Gold schema coverage

Construct coverage says what SQL a system must write; this says what part of the schema the questions are about. Each table and column of the live schema is counted over the gold SQL: **absent** means no gold query references it, so the headline accuracy measures nothing about answering over it; **thin** (fewer than 3 questions) means a reading on it would rest on too little. `SELECT *` counts every column it returns; COUNT(*) counts the table only. Growing the gold set should start with the absent tables and columns.

| Table | Questions | Share | Columns covered | Status |
|---|---|---|---|---|
| clients | 7 | 10.8% | 2/4 | covered |
| accounts | 7 | 10.8% | 2/5 | covered |
| securities | 1 | 1.5% | 0/4 | thin ⚠ |
| orders | 62 | 95.4% | 7/8 | covered |
| positions | 0 | 0.0% | 0/5 | absent ⚠ |

| Column | Questions | Share | Status |
|---|---|---|---|
| clients.client_id | 6 | 9.2% | covered |
| clients.name | 0 | 0.0% | absent ⚠ |
| clients.country | 6 | 9.2% | covered |
| clients.segment | 0 | 0.0% | absent ⚠ |
| accounts.account_id | 6 | 9.2% | covered |
| accounts.client_id | 6 | 9.2% | covered |
| accounts.account_type | 0 | 0.0% | absent ⚠ |
| accounts.currency | 0 | 0.0% | absent ⚠ |
| accounts.opened_year | 0 | 0.0% | absent ⚠ |
| securities.symbol | 0 | 0.0% | absent ⚠ |
| securities.name | 0 | 0.0% | absent ⚠ |
| securities.asset_class | 0 | 0.0% | absent ⚠ |
| securities.sector | 0 | 0.0% | absent ⚠ |
| orders.order_id | 0 | 0.0% | absent ⚠ |
| orders.account_id | 13 | 20.0% | covered |
| orders.symbol | 29 | 44.6% | covered |
| orders.side | 12 | 18.5% | covered |
| orders.quantity | 29 | 44.6% | covered |
| orders.price | 15 | 23.1% | covered |
| orders.status | 6 | 9.2% | covered |
| orders.order_date | 10 | 15.4% | covered |
| positions.position_id | 0 | 0.0% | absent ⚠ |
| positions.account_id | 0 | 0.0% | absent ⚠ |
| positions.symbol | 0 | 0.0% | absent ⚠ |
| positions.quantity | 0 | 0.0% | absent ⚠ |
| positions.avg_cost | 0 | 0.0% | absent ⚠ |

3 of 5 tables and 11 of 26 columns are covered by at least 3 of the 65 gold questions.
Absent tables — unmeasured by this gold set: positions.
Thin tables: securities (1).
Absent columns: clients.name, clients.segment, accounts.account_type, accounts.currency, accounts.opened_year, securities.symbol, securities.name, securities.asset_class, securities.sector, orders.order_id, positions.position_id, positions.account_id, positions.symbol, positions.quantity, positions.avg_cost.

## Gold answer-shape profile

Construct coverage says what SQL a system must write; this says what result it must return. Each gold answer on the primary seed (42) is classified as **empty** (no rows), **scalar** (one row, one column), **single-row** (one row, any other width) or **multi-row**. A set that is at least 80% scalars is flagged **scalar-dominated**: it measures single-number aggregation, and says little about returning the right rows in the right columns, several of them.

| Category | n | Scalar | Single-row | Multi-row | Empty | Scalar share | Columns | Mean rows |
|---|---|---|---|---|---|---|---|---|
| avg_price_by_symbol | 5 | 5 | 0 | 0 | 0 | 100.0% ⚠ all scalar | 1×5 | 1.00 |
| avg_quantity | 1 | 1 | 0 | 0 | 0 | 100.0% ⚠ all scalar | 1×1 | 1.00 |
| avg_quantity_by_side | 2 | 2 | 0 | 0 | 0 | 100.0% ⚠ all scalar | 1×2 | 1.00 |
| count_by_account | 5 | 5 | 0 | 0 | 0 | 100.0% ⚠ all scalar | 1×5 | 1.00 |
| count_by_country | 4 | 4 | 0 | 0 | 0 | 100.0% ⚠ all scalar | 1×4 | 1.00 |
| count_by_date_range | 10 | 10 | 0 | 0 | 0 | 100.0% ⚠ all scalar | 1×10 | 1.00 |
| count_by_side | 2 | 2 | 0 | 0 | 0 | 100.0% ⚠ all scalar | 1×2 | 1.00 |
| count_by_status | 3 | 3 | 0 | 0 | 0 | 100.0% ⚠ all scalar | 1×3 | 1.00 |
| count_total | 4 | 4 | 0 | 0 | 0 | 100.0% ⚠ all scalar | 1×4 | 1.00 |
| distinct_count | 2 | 2 | 0 | 0 | 0 | 100.0% ⚠ all scalar | 1×2 | 1.00 |
| max_quantity | 1 | 1 | 0 | 0 | 0 | 100.0% ⚠ all scalar | 1×1 | 1.00 |
| sum_quantity_by_side_symbol | 6 | 6 | 0 | 0 | 0 | 100.0% ⚠ all scalar | 1×6 | 1.00 |
| sum_quantity_by_symbol | 5 | 5 | 0 | 0 | 0 | 100.0% ⚠ all scalar | 1×5 | 1.00 |
| sum_quantity_filled_by_symbol | 3 | 3 | 0 | 0 | 0 | 100.0% ⚠ all scalar | 1×3 | 1.00 |
| sum_value_by_country | 2 | 2 | 0 | 0 | 0 | 100.0% ⚠ all scalar | 1×2 | 1.00 |
| sum_value_by_side | 2 | 2 | 0 | 0 | 0 | 100.0% ⚠ all scalar | 1×2 | 1.00 |
| sum_value_by_symbol | 5 | 5 | 0 | 0 | 0 | 100.0% ⚠ all scalar | 1×5 | 1.00 |
| top_account_by_orders | 1 | 1 | 0 | 0 | 0 | 100.0% ⚠ all scalar | 1×1 | 1.00 |
| top_symbol_by_value | 1 | 1 | 0 | 0 | 0 | 100.0% ⚠ all scalar | 1×1 | 1.00 |
| top_symbol_by_volume | 1 | 1 | 0 | 0 | 0 | 100.0% ⚠ all scalar | 1×1 | 1.00 |

Overall: 65 scalar, 0 single-row, 0 multi-row and 0 empty of 65 gold answers (100.0% scalar); mean 1.00 rows (max 1) and mean 1.00 columns (max 1).
All-scalar categories: avg_price_by_symbol, avg_quantity, avg_quantity_by_side, count_by_account, count_by_country, count_by_date_range, count_by_side, count_by_status, count_total, distinct_count, max_quantity, sum_quantity_by_side_symbol, sum_quantity_by_symbol, sum_quantity_filled_by_symbol, sum_value_by_country, sum_value_by_side, sum_value_by_symbol, top_account_by_orders, top_symbol_by_value, top_symbol_by_volume.
Verdict: the gold set is **scalar-dominated — at least 80% of gold answers are a single value, so the headline mostly measures aggregation to one number; multi-row and multi-column questions are what would measure returning a table**.

## Accuracy by gold answer shape

The profile above counts the shapes; this says whether the systems can return each one. Each row is the accuracy on exactly the questions whose gold answer has that shape on the primary seed (42), with a Wilson 95% CI. Unlike constructs, the shapes partition the gold set — every question has exactly one — so the counts sum to the gold-set size and the headline is their weighted mean. **Absent** rows are unmeasured: no gold answer has that shape, so nothing here says the systems can or cannot return it. **Thin** rows (fewer than 3 questions) rest on too little to read.

| Gold answer shape | n | Share | system_a | 95% Wilson CI | system_b | 95% Wilson CI | B − A | Status |
|---|---|---|---|---|---|---|---|---|
| Empty | 0 | 0.0% | — | — | — | — | — | absent ⚠ |
| Scalar | 65 | 100.0% | 44.6% (29/65) | [0.332, 0.567] | 100.0% (65/65) | [0.944, 1.000] | +55.4% | covered |
| Single-row | 0 | 0.0% | — | — | — | — | — | absent ⚠ |
| Multi-row | 0 | 0.0% | — | — | — | — | — | absent ⚠ |

Non-scalar aggregate: no non-scalar gold answers — only scalar accuracy is measured, so the headline says nothing about returning rows or columns.
Absent — no accuracy exists to report: Empty, Single-row, Multi-row.

## Question-length profile

Difficulty labels the SQL a question needs, but the wording carries part of the load. This profile counts words per gold question (a date or hyphenated term is one token) per difficulty and category, and flags **outlier-length** questions by Tukey fences within their own difficulty — beyond Q1/Q3 ± 1.5 × IQR, at least 2 words from the difficulty median, in a difficulty with at least 4 questions. A flag means re-read the label, not relabel it: a date range legitimately takes more words than a plain count.

| Difficulty | n | Mean words | Median | Q1 | Q3 | Min | Max | Outliers |
|---|---|---|---|---|---|---|---|---|
| easy | 36 | 7.64 | 8 | 7 | 8 | 6 | 10 | 2 ⚠ |
| medium | 4 | 10.00 | 10 | 9 | 11 | 9 | 11 | 0 |
| hard | 25 | 8.68 | 8 | 8 | 10 | 6 | 11 | 0 |

| Category | n | Mean words | Median | Min | Max |
|---|---|---|---|---|---|
| avg_price_by_symbol | 5 | 8.00 | 8 | 8 | 8 |
| avg_quantity | 1 | 9.00 | 9 | 9 | 9 |
| avg_quantity_by_side | 2 | 8.00 | 8 | 8 | 8 |
| count_by_account | 5 | 8.00 | 8 | 8 | 8 |
| count_by_country | 4 | 9.25 | 9 | 9 | 10 |
| count_by_date_range | 10 | 9.10 | 9 | 8 | 11 |
| count_by_side | 2 | 6.00 | 6 | 6 | 6 |
| count_by_status | 3 | 6.00 | 6 | 6 | 6 |
| count_total | 4 | 7.00 | 7 | 7 | 7 |
| distinct_count | 2 | 6.50 | 6.5 | 6 | 7 |
| max_quantity | 1 | 7.00 | 7 | 7 | 7 |
| sum_quantity_by_side_symbol | 6 | 8.00 | 8 | 8 | 8 |
| sum_quantity_by_symbol | 5 | 8.00 | 8 | 8 | 8 |
| sum_quantity_filled_by_symbol | 3 | 10.00 | 10 | 10 | 10 |
| sum_value_by_country | 2 | 10.50 | 10.5 | 10 | 11 |
| sum_value_by_side | 2 | 10.00 | 10 | 10 | 10 |
| sum_value_by_symbol | 5 | 8.00 | 8 | 8 | 8 |
| top_account_by_orders | 1 | 6.00 | 6 | 6 | 6 |
| top_symbol_by_value | 1 | 8.00 | 8 | 8 | 8 |
| top_symbol_by_volume | 1 | 8.00 | 8 | 8 | 8 |

Overall: mean 8.18 words (median 8, range 6–11) over 65 questions; distribution: 6 words × 7, 7 words × 6, 8 words × 34, 9 words × 7, 10 words × 8, 11 words × 3.
Mean length does not rise at every difficulty step (easy 7.64, medium 10.00, hard 8.68 words), so wording length alone does not track the declared difficulty in this gold set.
Outlier-length questions to re-check against their difficulty labels: q043 (easy, sum_value_by_side, 10 words vs difficulty median 8, long for its difficulty), q044 (easy, sum_value_by_side, 10 words vs difficulty median 8, long for its difficulty).
Verdict: **2 outlier-length question(s) (2 long, 0 short for their difficulty) — re-read those labels before trusting the per-difficulty split at face value**.

## Gold-set near-duplicates

1 group(s) of gold questions measure the same thing twice: they share a normalised question (same wording, different case / punctuation), the same gold SQL under different wording, or the same gold SQL once table aliases and identifier quoting are stripped (canonical form). A shared gold SQL is a paraphrase — it tests robustness to phrasing, but it also double-counts one query in the headline accuracy. A canonical-form match is the same query written with different aliases or quoting. A shared question is a plain repeat.

| Kind | IDs | Shared text / SQL |
|---|---|---|
| gold_sql | q061, q063 | `select count(*) from orders where order_date between '2025-07-01' and '2025-09-30'` |

## Split-half reliability

The gold set is split into two interleaved halves (even- vs odd-positioned questions, so both halves span every category). If a headline accuracy is real, both halves should tell roughly the same story; if it is driven by one half of the questions, the halves diverge — and so does the B − A improvement.

| Half | n | system_a | system_b | B − A |
|---|---|---|---|---|
| Half 1 | 33 | 45.5% (15/33) | 100.0% (33/33) | +54.5% |
| Half 2 | 32 | 43.8% (14/32) | 100.0% (32/32) | +56.2% |

Half-to-half gap: system_a 1.7%, system_b 0.0%, B − A difference 1.7%.
Verdict: the split-half reliability is **balanced — every gap is within 5%, so the headline numbers are not carried by one half of the gold set**.

## Leave-one-out sensitivity

One bad gold row should not move the headline. Each question is dropped in turn and the headline numbers recomputed: the largest move is the headline's sensitivity to a single question. With 65 questions, one question can move an accuracy by at most 1.5% — a headline that moves more than that on one question is a headline carried by that question, and the most influential question is the gold row to re-check first.

| Number | Overall | Without most influential question | Max single-question influence | Most influential question |
|---|---|---|---|---|
| system_a accuracy | 44.6% | 43.8% | 0.9% | q001 (29 tie) |
| system_b accuracy | 100.0% | 100.0% | 0.0% | q001 (65 tie) |
| B − A difference | +55.4% | +56.2% | 0.9% | q001 (29 tie) |

The most sensitive headline number moves by at most 0.9% when one question is dropped. For scale, one question is 1.5% of the 65-question set: a headline that moved by several times that on one question would be a headline carried by that question.

## Error analysis — system_a

system_a failed 36 of 65 questions. Error categories: {'wrong_filter': 25, 'wrong_join': 6, 'wrong_aggregation': 5}.

| ID | Category | Error | Candidate SQL |
|---|---|---|---|
| q005 | count_by_side | wrong_filter | `SELECT COUNT(*) FROM orders` |
| q006 | count_by_side | wrong_filter | `SELECT COUNT(*) FROM orders` |
| q010 | count_by_country | wrong_join | `SELECT COUNT(*) FROM orders` |
| q011 | count_by_country | wrong_join | `SELECT COUNT(*) FROM orders` |
| q012 | count_by_country | wrong_join | `SELECT COUNT(*) FROM orders` |
| q013 | count_by_country | wrong_join | `SELECT COUNT(*) FROM orders` |
| q024 | avg_price_by_symbol | wrong_aggregation | `SELECT AVG(quantity) FROM orders WHERE symbol = 'AAPL'` |
| q025 | avg_price_by_symbol | wrong_aggregation | `SELECT AVG(quantity) FROM orders WHERE symbol = 'MSFT'` |
| q026 | avg_price_by_symbol | wrong_aggregation | `SELECT AVG(quantity) FROM orders WHERE symbol = 'NVDA'` |
| q027 | avg_price_by_symbol | wrong_aggregation | `SELECT AVG(quantity) FROM orders WHERE symbol = 'TSLA'` |
| q028 | avg_price_by_symbol | wrong_aggregation | `SELECT AVG(quantity) FROM orders WHERE symbol = 'AMZN'` |
| q029 | sum_quantity_by_side_symbol | wrong_filter | `SELECT SUM(quantity) FROM orders WHERE symbol = 'AAPL'` |
| q030 | sum_quantity_by_side_symbol | wrong_filter | `SELECT SUM(quantity) FROM orders WHERE symbol = 'NVDA'` |
| q031 | sum_quantity_by_side_symbol | wrong_filter | `SELECT SUM(quantity) FROM orders WHERE symbol = 'TSLA'` |
| q032 | sum_quantity_by_side_symbol | wrong_filter | `SELECT SUM(quantity) FROM orders WHERE symbol = 'AAPL'` |
| q033 | sum_quantity_by_side_symbol | wrong_filter | `SELECT SUM(quantity) FROM orders WHERE symbol = 'NVDA'` |
| q034 | sum_quantity_by_side_symbol | wrong_filter | `SELECT SUM(quantity) FROM orders WHERE symbol = 'TSLA'` |
| q043 | sum_value_by_side | wrong_filter | `SELECT SUM(quantity * price) FROM orders` |
| q044 | sum_value_by_side | wrong_filter | `SELECT SUM(quantity * price) FROM orders` |
| q049 | avg_quantity_by_side | wrong_filter | `SELECT AVG(quantity) FROM orders` |
| q050 | avg_quantity_by_side | wrong_filter | `SELECT AVG(quantity) FROM orders` |
| q051 | sum_value_by_country | wrong_join | `SELECT SUM(quantity * price) FROM orders` |
| q052 | sum_value_by_country | wrong_join | `SELECT SUM(quantity * price) FROM orders` |
| q053 | sum_quantity_filled_by_symbol | wrong_filter | `SELECT SUM(quantity) FROM orders WHERE symbol = 'AAPL'` |
| q054 | sum_quantity_filled_by_symbol | wrong_filter | `SELECT SUM(quantity) FROM orders WHERE symbol = 'MSFT'` |
| q055 | sum_quantity_filled_by_symbol | wrong_filter | `SELECT SUM(quantity) FROM orders WHERE symbol = 'NVDA'` |
| q056 | count_by_date_range | wrong_filter | `SELECT COUNT(*) FROM orders` |
| q057 | count_by_date_range | wrong_filter | `SELECT COUNT(*) FROM orders` |
| q058 | count_by_date_range | wrong_filter | `SELECT COUNT(*) FROM orders` |
| q059 | count_by_date_range | wrong_filter | `SELECT COUNT(*) FROM orders` |
| q060 | count_by_date_range | wrong_filter | `SELECT COUNT(*) FROM orders` |
| q061 | count_by_date_range | wrong_filter | `SELECT COUNT(*) FROM orders` |
| q062 | count_by_date_range | wrong_filter | `SELECT COUNT(*) FROM orders` |
| q063 | count_by_date_range | wrong_filter | `SELECT COUNT(*) FROM orders` |
| q064 | count_by_date_range | wrong_filter | `SELECT COUNT(*) FROM orders WHERE symbol = 'AAPL'` |
| q065 | count_by_date_range | wrong_filter | `SELECT COUNT(*) FROM orders WHERE symbol = 'NVDA'` |

Reading: system_a's failures are not random. They cluster exactly on questions with a side, status, country, or date-range filter, and on average-price questions — the documented weaknesses in `systems.py`. That clustering, not the headline number, is what tells engineering what to fix, and system_b is precisely that fix.

## Error-type × category cross-tab

Which error types cluster in which categories: one row per category, one column per error type, a cell counts that system's failures of that type in that category. The bold count in a row is that category's dominant error — the failure mode to fix first for that kind of question. A column that is all zeros is itself a finding: that error never happens anywhere.

### system_a (36 failures)

| Category | no_sql_generated | execution_error | empty_result | wrong_join | wrong_aggregation | wrong_filter | wrong_result | Total |
|---|---|---|---|---|---|---|---|---|
| avg_price_by_symbol | 0 | 0 | 0 | 0 | **5** | 0 | 0 | 5 |
| avg_quantity | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| avg_quantity_by_side | 0 | 0 | 0 | 0 | 0 | **2** | 0 | 2 |
| count_by_account | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| count_by_country | 0 | 0 | 0 | **4** | 0 | 0 | 0 | 4 |
| count_by_date_range | 0 | 0 | 0 | 0 | 0 | **10** | 0 | 10 |
| count_by_side | 0 | 0 | 0 | 0 | 0 | **2** | 0 | 2 |
| count_by_status | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| count_total | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| distinct_count | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| max_quantity | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| sum_quantity_by_side_symbol | 0 | 0 | 0 | 0 | 0 | **6** | 0 | 6 |
| sum_quantity_by_symbol | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| sum_quantity_filled_by_symbol | 0 | 0 | 0 | 0 | 0 | **3** | 0 | 3 |
| sum_value_by_country | 0 | 0 | 0 | **2** | 0 | 0 | 0 | 2 |
| sum_value_by_side | 0 | 0 | 0 | 0 | 0 | **2** | 0 | 2 |
| sum_value_by_symbol | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| top_account_by_orders | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| top_symbol_by_value | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| top_symbol_by_volume | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

Dominant error per category: wrong_join dominates 2 categories (count_by_country, sum_value_by_country); wrong_aggregation dominates 1 category (avg_price_by_symbol); wrong_filter dominates 6 categories (avg_quantity_by_side, count_by_date_range, count_by_side, sum_quantity_by_side_symbol, sum_quantity_filled_by_symbol, sum_value_by_side).

- system_b: **0 failures** — nothing to cross-tabulate.

## Error-type × difficulty cross-tab

Which error types cluster at which difficulty: one row per difficulty, one column per error type, a cell counts that system's failures of that type at that difficulty. The bold count in a row is that difficulty's dominant error. A failure mode that dominates easy questions too is a basic capability gap, not a hard-question problem.

### system_a (36 failures)

| Difficulty | no_sql_generated | execution_error | empty_result | wrong_join | wrong_aggregation | wrong_filter | wrong_result | Total |
|---|---|---|---|---|---|---|---|---|
| easy | 0 | 0 | 0 | 0 | 5 | **10** | 0 | 15 |
| medium | 0 | 0 | 0 | 0 | 0 | **4** | 0 | 4 |
| hard | 0 | 0 | 0 | 6 | 0 | **11** | 0 | 17 |

Dominant error per difficulty: wrong_filter dominates 3 difficulties (easy, medium, hard).
wrong_filter dominates every difficulty — the failure mode is not a hard-question problem; it spans the whole ladder, easy questions included.

- system_b: **0 failures** — nothing to cross-tabulate.

## Numeric near-miss profile

Execution accuracy treats an answer 1% off and an answer ten times too large as the same failure. This profile looks only at wrong answers where both the gold and candidate results are a single finite number, and buckets their relative error. Candidate execution errors and non-scalar or non-numeric results are excluded and counted, not silently dropped. Buckets are mutually exclusive: sign flips and zero-gold answers are separated before the relative-error bands, and the median relative error excludes zero-gold answers because that ratio is undefined.

| System | Wrong | Scalar numeric wrong | Excluded | ≤1% | >1–5% | >5–25% | >25% | Sign flip | Zero gold | Median relative error |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| system_a | 36 | 36 | 0 | 0 (0%) | 0 (0%) | 2 (6%) | 33 (92%) | 0 (0%) | 1 (3%) | 117.5% |
| system_b | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | — |

- system_a: 0 of 36 scalar numeric failures (0%) are within 5% of the gold answer. Median relative error is 117.5%. These are structural misses, not rounding differences.
- system_b: no failures to profile.


Full failure list for manual error review: `results/failures.csv` (one row per failed question, both systems).

## Judge calibration (judge vs human labels)

On 48 human-labelled answers, the heuristic judge agreed with humans 75.0% of the time: **Cohen's kappa = 0.500** (95% bootstrap CI [0.250, 0.743]) (moderate agreement), precision 0.773, recall 0.708, confusion {'tp': 17, 'fp': 5, 'fn': 7, 'tn': 19}.

Conclusion: at kappa ≈ 0.50 this judge is useful as a cheap first pass but **must not gate a release alone** — it is fooled by the right number attached to the wrong symbol/side/metric, and it rejects correct answers written in words or sensibly rounded. Execution accuracy against ground truth remains the headline metric; the judge is a supplement with known, measured limits.

### Disagreement patterns

The judge disagreed with humans on 12 labelled answers. Classified by pattern — the false positives are the judge matching the right number to the wrong thing, the false negatives are right answers its verbatim number matching cannot see:

| Pattern | Shape | Count |
|---|---|---|
| wording | false negative — correct answer written in words, no digits for the judge to match | 4 |
| other | disagreement fitting none of the named patterns | 2 |
| wrong_scope | false positive — right number, wrong scope (country, account, or other identifier) | 2 |
| rounding | false negative — correct number sensibly rounded (e.g. 1.23 million for 1,234,500) | 1 |
| wrong_metric | false positive — right number, wrong metric (price vs quantity vs value) | 1 |
| wrong_side | false positive — right number, wrong side (BUY/SELL) | 1 |
| wrong_symbol | false positive — right number, wrong symbol | 1 |

Per disagreement: h35 (wrong_symbol), h36 (wrong_side), h37 (wrong_scope), h38 (wrong_scope), h39 (wrong_metric), h40 (wording), h41 (rounding), h42 (wording), h43 (wording), h44 (wording), h45 (other), h46 (other).

Reading: the pattern counts say where the judge's matching is blind. Wrong-symbol / wrong-side / wrong-metric false positives all come from matching a bare number with no check on what the number refers to — fixing the judge means checking the referent, not the number. Wording and rounding false negatives are the same lesson from the other side: a correct answer need not repeat the gold digits verbatim.

### Calibration by answer type

Split by whether the gold answer states its headline as digits (numeric) or as a name, symbol, status or country with no digits at all (text):

| Answer type | n | Agreement | Cohen's kappa | Precision | Recall |
|---|---|---|---|---|---|
| numeric | 44 | 77.3% | 0.545 | 0.773 | 0.773 |
| text | 4 | 50.0% | 0.000 | 0.000 | 0.000 |

Reading: the judge matches digits only, so a text gold answer can never earn a 'correct' verdict — every correct text answer is a false negative by construction, whatever the threshold. Text answers need a different judge (a lookup, or a judge that reads words), not a tuned number matcher. The text split is small, so its kappa is a diagnostic of that blind spot, not a precise estimate — more text labels would sharpen it.

### Calibration by question difficulty

Split by the difficulty of the gold question each labelled answer mirrors (easy / medium / hard, as in gold.jsonl):

| Difficulty | n | Agreement | Cohen's kappa | Precision | Recall |
|---|---|---|---|---|---|
| easy | 35 | 74.3% | 0.486 | 0.765 | 0.722 |
| medium | 0 | 0.0% | 0.000 | 0.000 | 0.000 |
| hard | 13 | 76.9% | 0.530 | 0.800 | 0.667 |

Reading: the split does not show the judge degrading on hard questions — hard agreement (76.9%) is on par with easy (74.3%), and hard kappa (0.530) is even a touch above easy (0.486). The hard tier is where the text blind spot lives: 2 of its 7 human-correct answers are text answers the digit-matching judge can never mark correct, which is what holds hard recall at 0.667. The medium row is empty — no label mirrors a medium (date-range) question yet — so it says nothing about the judge and everything about label coverage; adding medium labels is the way to fill it. Like the answer-type split, the per-difficulty kappas are diagnostics, not precise estimates — no bootstrap CI is reported per tier.

### Calibration by category

Split by the category of the gold question each labelled answer mirrors. A category with fewer than 5 labels is flagged ⚠ too few labels: its agreement and kappa are shown for audit, but one label can flip them, so they are not interpretable as evidence about the judge in that category. Categories with no labels do not appear here — the label-coverage table below lists those.

| Category | n | Agreement | Cohen's kappa | Precision | Recall | Status |
|---|---|---|---|---|---|---|
| avg_price_by_symbol | 3 | 66.7% | 0.400 | 0.500 | 1.000 | ⚠ too few labels (< 5) |
| avg_quantity | 3 | 66.7% | 0.400 | 1.000 | 0.500 | ⚠ too few labels (< 5) |
| count_by_account | 4 | 50.0% | 0.000 | 0.500 | 0.500 | ⚠ too few labels (< 5) |
| count_by_country | 3 | 66.7% | 0.400 | 0.500 | 1.000 | ⚠ too few labels (< 5) |
| count_by_side | 3 | 66.7% | 0.400 | 0.500 | 1.000 | ⚠ too few labels (< 5) |
| count_by_status | 5 | 100.0% | 1.000 | 1.000 | 1.000 | ✓ |
| count_total | 7 | 85.7% | 0.720 | 1.000 | 0.750 | ✓ |
| distinct_count | 2 | 100.0% | 1.000 | 1.000 | 1.000 | ⚠ too few labels (< 5) |
| max_quantity | 3 | 66.7% | 0.400 | 1.000 | 0.500 | ⚠ too few labels (< 5) |
| sum_quantity_by_side_symbol | 2 | 100.0% | 1.000 | 1.000 | 1.000 | ⚠ too few labels (< 5) |
| sum_quantity_by_symbol | 3 | 66.7% | 0.400 | 0.500 | 1.000 | ⚠ too few labels (< 5) |
| sum_value_by_side | 2 | 100.0% | 1.000 | 1.000 | 1.000 | ⚠ too few labels (< 5) |
| sum_value_by_symbol | 3 | 66.7% | 0.400 | 1.000 | 0.500 | ⚠ too few labels (< 5) |
| top_account_by_orders | 3 | 100.0% | 1.000 | 1.000 | 1.000 | ⚠ too few labels (< 5) |
| top_symbol_by_value | 1 | 0.0% | 0.000 | 0.000 | 0.000 | ⚠ too few labels (< 5) |
| top_symbol_by_volume | 1 | 0.0% | 0.000 | 0.000 | 0.000 | ⚠ too few labels (< 5) |

Reading: 14 of 16 categories with labels are flagged too few to interpret — a kappa of 1.000 or 0.000 on fewer than 5 labels is a small-sample artefact, not a verdict on the judge there. Only count_by_status, count_total reach the 5-label floor, and even those rows are diagnostics, not precise estimates — no bootstrap CI is reported per category. Growing the label set in the flagged categories is what turns this table from an audit trail into a measurement.
## Human-label coverage by category

The judge is calibrated on the human labels, so a category with no labels is a category the calibration says nothing about: the kappa above is unmeasured there, not good. Each label carries the category of the gold question its gold answer mirrors, so this table counts, per category, how many labels mirror its questions. "Labels per gold question" is labels divided by gold questions — a mirrored gold answer usually carries two labels (one correct, one incorrect candidate), so a fully labelled category scores around 2.00 and a share above 1 is normal, not an error. A category with no labels, or fewer than 3, is where growing the label set should start.

| Category | Gold questions | Human labels | Labels per gold question | Status |
|---|---|---|---|---|
| avg_price_by_symbol | 5 | 3 | 0.60 | ✓ |
| avg_quantity | 1 | 3 | 3.00 | ✓ |
| avg_quantity_by_side | 2 | 0 | 0.00 | ⚠ no labels |
| count_by_account | 5 | 4 | 0.80 | ✓ |
| count_by_country | 4 | 3 | 0.75 | ✓ |
| count_by_date_range | 10 | 0 | 0.00 | ⚠ no labels |
| count_by_side | 2 | 3 | 1.50 | ✓ |
| count_by_status | 3 | 5 | 1.67 | ✓ |
| count_total | 4 | 7 | 1.75 | ✓ |
| distinct_count | 2 | 2 | 1.00 | ⚠ thin (< 3) |
| max_quantity | 1 | 3 | 3.00 | ✓ |
| sum_quantity_by_side_symbol | 6 | 2 | 0.33 | ⚠ thin (< 3) |
| sum_quantity_by_symbol | 5 | 3 | 0.60 | ✓ |
| sum_quantity_filled_by_symbol | 3 | 0 | 0.00 | ⚠ no labels |
| sum_value_by_country | 2 | 0 | 0.00 | ⚠ no labels |
| sum_value_by_side | 2 | 2 | 1.00 | ⚠ thin (< 3) |
| sum_value_by_symbol | 5 | 3 | 0.60 | ✓ |
| top_account_by_orders | 1 | 3 | 3.00 | ✓ |
| top_symbol_by_value | 1 | 1 | 1.00 | ⚠ thin (< 3) |
| top_symbol_by_volume | 1 | 1 | 1.00 | ⚠ thin (< 3) |

Coverage: 11 of 20 categories have at least 3 labels, 5 thin, 4 with no labels — 48 labels for 65 gold questions (0.74 per question).
No labels at all: avg_quantity_by_side (2 gold questions), count_by_date_range (10 gold questions), sum_quantity_filled_by_symbol (3 gold questions), sum_value_by_country (2 gold questions).
Thin: distinct_count (2), sum_quantity_by_side_symbol (2), sum_value_by_side (2), top_symbol_by_value (1), top_symbol_by_volume (1).

