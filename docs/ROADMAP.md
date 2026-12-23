# Roadmap

One small, verified improvement at a time. Each item ships as a single
commit with tests passing and the regression gate green.

## Queue

- [x] Bootstrap confidence interval for the judge's Cohen's kappa, with tests
- [x] Per-difficulty breakdown (easy / medium / hard) in the eval report
- [x] New gold category: date-range questions over orders
- [x] Per-system latency measurement (mean / p95) in harness output and report
- [x] Sample-size planner CLI built on the existing estimator in stats.py
- [x] Schema validation for gold.jsonl and human_labels.jsonl, with tests
- [x] Finer error taxonomy: separate wrong-filter, wrong-aggregation and
      wrong-join failures from generic wrong-result where determinable
- [x] `--compare` mode in run_eval that diffs two results.json files
- [x] Seed-sensitivity run: evaluate under a second database seed and
      report how stable the headline metrics are
- [x] Failures export (CSV) for manual error review
- [x] Per-question win/loss table for the paired system comparison in the report
- [x] Evaluation guidelines document: how to add questions, label answers,
      and review judge disagreements (extends docs/DESIGN.md)
- [x] Flaky-question report: per-question pass-consistency across the
      repeated runs, listing questions correct on some runs but not all,
      in results.json and report.md, with tests
- [x] Gold-set coverage matrix: category × difficulty counts in the report,
      flagging empty or thin (< 3 questions) cells, with tests
- [x] Split-half reliability: split the gold set into two halves and report
      per-system accuracy per half, so a headline number driven by one
      half is visible, with tests
- [x] Judge disagreement pattern summary: classify judge-vs-human
      disagreements by pattern (right number on the wrong symbol/side/
      metric vs wording/rounding) and report the counts, with tests
- [x] Error-type × category cross-tab in the report: which error types
      cluster in which categories, with tests
- [x] Near-duplicate gold questions: flag groups sharing a normalised
      question or the same gold SQL, in results.json and the report,
      with tests
- [x] Difficulty-monotonicity check: flag when per-difficulty accuracy
      does not fall easy → medium → hard, in the report, with tests
- [x] Results provenance: record the gold-set hash and harness git
      commit in results.json and the report header, with tests
- [x] `--category` filter flag: run the eval on a subset of gold
      categories for targeted iteration, with tests
- [x] Per-category Wilson 95% CIs in the per-category accuracy table,
      with tests
- [x] Per-difficulty Wilson 95% CIs in the per-difficulty accuracy table,
      with tests
- [x] Stratified headline accuracy: equal-weight average of the
      per-difficulty accuracies, so a gold set heavy in easy questions
      cannot inflate the headline, in results.json and the report, with
      tests
- [x] Per-category paired bootstrap CI for the B − A accuracy difference,
      in results.json and the per-category table, with tests
- [x] Exact-match gap per category: questions execution-correct but with
      SQL different from gold, in results.json and the report, with tests
- [x] Bootstrap CI for per-system mean latency, in results.json and the
      latency table, with tests
- [x] Judge calibration split by answer type: numeric vs text answers,
      so a judge that is good on numbers and bad on words is visible,
      with tests
- [x] Leave-one-out headline sensitivity: how much each system's
      accuracy and the B − A difference move when any single question
      is dropped, in results.json and the report, with tests
- [x] Per-difficulty paired bootstrap CI for the B − A accuracy
      difference, in results.json and the per-difficulty table, with
      tests
- [x] Stable vs seed-dependent failures: questions failing under both
      DB seeds vs one seed only, in results.json and the report, with
      tests
- [x] Judge calibration split by question difficulty, in results.json
      and the report, with tests
- [x] Gold SQL complexity profile: joins / filters / aggregates per
      question, summarised per category in the report, with tests
- [x] Observed difficulty index: per-question pass rate across the
      repeated runs, pooled across both systems, compared with the
      declared difficulty — flag questions labelled easy / medium that
      neither system ever passes and questions labelled medium / hard
      that both systems always pass, plus a per-difficulty mean pass
      rate, in results.json and the report, with tests
- [x] Human-label coverage: per-category share of gold questions with
      human labels, flagging categories with no labels or thin (< 3)
      label coverage, in the report, with tests
- [x] Error-type × difficulty cross-tab in the report: which error
      types cluster at which difficulty, with tests
- [x] Gold SQL canonical-form near-duplicates: normalise away table
      aliases and quoting in gold SQL and flag groups that match only
      after canonicalisation, extending the near-duplicate check, with
      tests
- [x] Results staleness warning: when the report is rendered from a
      results.json whose recorded harness commit differs from the
      current checkout, warn in the report header that the numbers
      predate the current harness, with tests
- [x] Numeric near-miss profile: for wrong scalar numeric answers,
      bucket relative error (≤1%, ≤5%, ≤25%, >25%), with sign flips
      and zero-gold answers separated, in results.json and the
      report, with tests
- [x] Gold-answer degeneracy audit: flag empty, all-null and zero-only
      gold results under each DB seed, so weakly discriminating
      questions are visible, in results.json and the report, with tests
- [x] Judge calibration by category: agreement and Cohen's kappa per
      category where human labels exist, flagging categories with too
      few labels to interpret, in results.json and the report, with tests
- [x] Latency tail profile: p99, maximum and the slowest questions per
      system, so a good mean cannot hide a bad tail, in results.json
      and the report, with tests
- [x] Category concentration profile: largest category share, Shannon
      entropy and effective number of categories, flagging a gold set
      dominated by one category, in results.json and the report, with
      tests
- [x] Gold SQL construct coverage: which SQL constructs (GROUP BY /
      HAVING / subquery / CASE / IN / LIKE / IS NULL / UNION and the
      rest) the gold SQL actually exercises, flagging absent and thin
      (< 3 questions) constructs the headline cannot measure, in
      results.json and the report, with tests
- [x] Gold answer-shape profile: scalar vs single-row vs multi-row
      gold results and column counts per category, flagging a gold
      set whose answers are almost all scalars, in results.json and
      the report, with tests
- [x] Latency by outcome: mean / median latency for correct vs
      incorrect answers per system, so slow failures and fast wrong
      answers are visible next to the latency tail, in results.json
      and the report, with tests
- [x] Question-length profile: word-count distribution of the gold
      questions per difficulty and category, flagging outlier-length
      questions whose wording may not match their difficulty label,
      in results.json and the report, with tests
- [x] Paired effect size: Cohen's h and the discordant-pair odds
      ratio for the B − A difference, so the size of the improvement
      is readable next to its p-value and bootstrap CI, in
      results.json and the report, with tests
- [x] Per-construct accuracy: execution accuracy per system on the
      questions whose gold SQL uses each construct (JOIN / GROUP BY /
      BETWEEN and the rest), with Wilson 95% CIs, so a capability
      weakness is visible where construct coverage only counted
      questions, in results.json and the report, with tests
- [x] Worst-group accuracy: the lowest per-category and
      per-difficulty accuracy per system next to the headline, so a
      strong average cannot hide a broken group, in results.json
      and the report, with tests
- [x] Bootstrap CI for Cohen's h: paired resampling interval for the
      effect size, so its precision is readable next to the
      difference CI, in results.json and the report, with tests
- [x] Candidate-vs-gold SQL complexity delta: joins / filters /
      aggregates of each system's SQL against the gold SQL, split
      by correct vs incorrect, so over- and under-built queries are
      visible, in results.json and the report, with tests
- [x] Per-category McNemar tests with Holm–Bonferroni correction:
      paired p-values per category, corrected for testing many
      categories at once, in results.json and the report, with tests
- [x] Category-stratified headline accuracy: equal-weight average of
      the per-category accuracies with a within-category paired
      bootstrap CI for the stratified B − A difference, so the
      largest category cannot carry the headline by volume alone,
      in results.json and the report, with tests
- [ ] System-vs-system agreement: raw agreement and Cohen's kappa
      between the two systems' correctness, flagging a constant
      marginal (a perfect or always-wrong system) where kappa
      collapses and the both-wrong count is the readable number,
      in results.json and the report, with tests
- [ ] Accuracy by gold answer shape: execution accuracy per system
      on scalar vs single-row vs multi-row gold answers, so a
      system that only ever returns one number is visible where
      the shape profile only counted questions, in results.json
      and the report, with tests
- [ ] Gold schema coverage: which tables and columns the gold SQL
      references, flagging schema elements no gold question
      exercises, in results.json and the report, with tests
- [ ] Majority-vote accuracy across the repeated runs: per-system
      accuracy of the majority outcome per question against the
      single-pass headline, so run-to-run noise a vote would
      remove (or entrench) is visible, in results.json and the
      report, with tests

## Done

- [x] Evaluation guidelines, metrics, judge calibration, regression gate,
      CI — see git history and docs/DESIGN.md
