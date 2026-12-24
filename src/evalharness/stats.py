"""Statistics for evaluation: evals are experiments.

Wilson intervals, seeded bootstrap CIs (including a group-stratified
paired bootstrap), McNemar's paired test, Holm–Bonferroni correction
for families of tests, paired effect sizes, system-vs-system
agreement, and a sample-size estimator — all standard library.
"""
import math
import random


def wilson_interval(successes, n, z=1.96):
    """Wilson score interval for a proportion. Returns (low, high)."""
    if n == 0:
        return (0.0, 1.0)
    p = successes / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    margin = (z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))) / denom
    lo = max(0.0, centre - margin)
    hi = min(1.0, centre + margin)
    # Floating-point noise can leave a bound a hair inside [0, 1] when
    # the true value is exactly a bound (e.g. 6/6 gives hi = 0.999...9
    # instead of 1.0): snap it, so the interval always contains the
    # point estimate and never prints as 0.9999999999999999.
    if hi > 1.0 - 1e-12:
        hi = 1.0
    if lo < 1e-12:
        lo = 0.0
    return (lo, hi)


def bootstrap_ci(values, statistic=None, n_boot=2000, seed=123, alpha=0.05):
    """Percentile bootstrap CI for the mean (or a given statistic) of values."""
    if not values:
        return (0.0, 0.0)
    statistic = statistic or (lambda xs: sum(xs) / len(xs))
    rng = random.Random(seed)
    n = len(values)
    stats = []
    for _ in range(n_boot):
        sample = [values[rng.randrange(n)] for _ in range(n)]
        stats.append(statistic(sample))
    stats.sort()
    lo = stats[int((alpha / 2) * n_boot)]
    hi = stats[min(n_boot - 1, int((1 - alpha / 2) * n_boot))]
    return (lo, hi)


def bootstrap_diff_ci(a_correct, b_correct, n_boot=2000, seed=123):
    """Bootstrap CI for (accuracy_b - accuracy_a) on paired 0/1 outcomes."""
    diffs = [b - a for a, b in zip(a_correct, b_correct)]
    return bootstrap_ci(diffs, n_boot=n_boot, seed=seed)


def bootstrap_group_stratified_diff_ci(groups, n_boot=2000, seed=123,
                                       alpha=0.05):
    """Paired bootstrap CI for an equal-weight-per-group B − A difference.

    `groups` is a list of (a_correct, b_correct) paired 0/1 outcome
    lists, one per group (here: one per gold category). The point
    estimate this intervals is the plain mean of the per-group
    accuracy differences, so a group with ten questions counts the
    same as a group with one. Each replicate resamples questions
    *within* each group, holding every group's size fixed, and each
    resampled question contributes both systems' outcomes — the
    pairing is preserved and no group can grow or shrink its way
    into a different weight, which is exactly the reweighting the
    stratified estimate is meant to rule out. Resampling the pooled
    questions instead (bootstrap_diff_ci) would interval the
    question-weighted difference, a different number.

    Returns (low, high); (0.0, 0.0) when there are no groups,
    matching the other helpers. Raises ValueError on a group whose
    two outcome lists differ in length or are empty — an empty
    group has no accuracy to average and can only be a caller bug.
    The seeded RNG makes repeated runs reproduce the interval.
    """
    groups = [(list(a), list(b)) for a, b in groups]
    for a_correct, b_correct in groups:
        if len(a_correct) != len(b_correct) or not a_correct:
            raise ValueError(
                "cannot bootstrap stratified difference: each group "
                "needs the same nonzero number of outcomes per system "
                f"(got {len(a_correct)} vs {len(b_correct)})")
    if not groups:
        return (0.0, 0.0)
    rng = random.Random(seed)
    stats = []
    for _ in range(n_boot):
        total = 0.0
        for a_correct, b_correct in groups:
            n = len(a_correct)
            diff = 0
            for _ in range(n):
                i = rng.randrange(n)
                diff += (1 if b_correct[i] else 0) - (1 if a_correct[i] else 0)
            total += diff / n
        stats.append(total / len(groups))
    stats.sort()
    lo = stats[int((alpha / 2) * n_boot)]
    hi = stats[min(n_boot - 1, int((1 - alpha / 2) * n_boot))]
    return (lo, hi)


def _cohens_h(accuracy_a, accuracy_b):
    """Cohen's h for two proportions, signed so positive means B is better."""
    return (2 * math.asin(math.sqrt(accuracy_b))
            - 2 * math.asin(math.sqrt(accuracy_a)))


def bootstrap_cohens_h_ci(a_correct, b_correct, n_boot=2000, seed=123,
                          alpha=0.05):
    """Paired percentile bootstrap CI for Cohen's h.

    Questions are resampled with replacement and each resampled
    question contributes *both* systems' outcomes, so the pairing
    (and the correlation between the systems on the same question)
    is preserved in every replicate — resampling the two systems
    independently would invent discordance the data do not contain
    and overstate the interval's width. Cohen's h is recomputed
    from the resampled accuracies each time.

    The difference CI says how precisely the percentage-point gap
    is known; this says the same for the effect size, so a "large"
    h whose interval still reaches into "small" (or across zero)
    is readable as such instead of as a settled label. Returns
    (low, high); (0.0, 0.0) for an empty input, matching the other
    helpers. The seeded RNG makes repeated runs reproduce it.
    """
    if len(a_correct) != len(b_correct):
        raise ValueError(
            "cannot bootstrap Cohen's h: outcome counts differ "
            f"({len(a_correct)} vs {len(b_correct)})")
    n = len(a_correct)
    if n == 0:
        return (0.0, 0.0)
    rng = random.Random(seed)
    stats = []
    for _ in range(n_boot):
        a_hits = b_hits = 0
        for _ in range(n):
            i = rng.randrange(n)
            a_hits += 1 if a_correct[i] else 0
            b_hits += 1 if b_correct[i] else 0
        stats.append(_cohens_h(a_hits / n, b_hits / n))
    stats.sort()
    lo = stats[int((alpha / 2) * n_boot)]
    hi = stats[min(n_boot - 1, int((1 - alpha / 2) * n_boot))]
    return (lo, hi)


def mcnemar(a_correct, b_correct):
    """McNemar's test for paired binary outcomes.

    b = items A got wrong and B got right; c = items A got right and B
    got wrong. Uses the chi-square statistic with continuity correction
    and, for small discordant counts, an exact two-sided binomial p-value.
    Returns dict with b, c, statistic, p_value.
    """
    b = sum(1 for a, bb in zip(a_correct, b_correct) if not a and bb)
    c = sum(1 for a, bb in zip(a_correct, b_correct) if a and not bb)
    discordant = b + c
    if discordant == 0:
        return {"b": b, "c": c, "statistic": 0.0, "p_value": 1.0}
    if discordant < 25:
        # Exact: under H0, b ~ Binomial(discordant, 0.5)
        k = min(b, c)
        tail = sum(math.comb(discordant, i) for i in range(k + 1)) / (2 ** discordant)
        p = min(1.0, 2 * tail)
        stat = (abs(b - c) - 1) ** 2 / discordant
        return {"b": b, "c": c, "statistic": stat, "p_value": p}
    stat = (abs(b - c) - 1) ** 2 / discordant
    # chi-square with 1 df survival function via erfc
    p = math.erfc(math.sqrt(stat / 2))
    return {"b": b, "c": c, "statistic": stat, "p_value": p}


def holm_bonferroni(p_values):
    """Holm–Bonferroni adjusted p-values, in the original order.

    Testing m hypotheses at level alpha each lets the chance of at
    least one false positive (the family-wise error rate) grow with
    m — twenty categories at 5% apiece expect a spurious
    "significant" category even when nothing differs. Holm's
    step-down procedure controls that family-wise rate without
    assuming the tests are independent, and is uniformly less
    conservative than plain Bonferroni: sort the p-values ascending
    p_(1) <= ... <= p_(m), scale the i-th smallest (1-based) by
    (m - i + 1), cap at 1, then enforce monotonicity with a running
    maximum so a larger raw p-value never ends up with a smaller
    adjusted one. An adjusted p-value is read exactly like a raw
    one — significant when it falls below alpha — so callers do not
    need a separate threshold per rank.

    Returns a list the same length as the input; [] for no tests.
    Raises ValueError on a p-value outside [0, 1], which can only
    be a caller bug and would silently corrupt the ordering.
    """
    p_values = list(p_values)
    for p in p_values:
        if not 0.0 <= p <= 1.0:
            raise ValueError(
                f"cannot Holm-adjust a p-value outside [0, 1]: {p!r}")
    m = len(p_values)
    order = sorted(range(m), key=lambda i: p_values[i])
    adjusted = [0.0] * m
    running_max = 0.0
    for rank, i in enumerate(order):
        # rank is 0-based: the smallest p-value is scaled by m, the
        # next by m - 1, and so on down to the largest scaled by 1.
        scaled = min(1.0, (m - rank) * p_values[i])
        running_max = max(running_max, scaled)
        adjusted[i] = running_max
    return adjusted


def paired_effect_size(a_correct, b_correct):
    """Effect size for the paired B − A accuracy difference.

    A p-value says whether a difference is distinguishable from noise;
    it does not say how big the difference is. Two complementary sizes:

    - Cohen's h: the arcsine-transformed difference of the two
      accuracies, 2·asin(√p_b) − 2·asin(√p_a), signed so positive
      means B is better. The transform stabilises the variance, so h
      is comparable across baselines where a raw percentage-point gap
      is not (50% → 60% and 90% → 100% are both +10pp, but the second
      is the larger effect). Magnitude uses Cohen's rough conventions:
      |h| < 0.2 negligible, < 0.5 small, < 0.8 medium, otherwise large.
    - The discordant-pair odds ratio b/c, where b counts questions
      only B got right and c questions only A got right (McNemar's
      b and c): for every question A alone wins, B alone wins this
      many. It is None when c is 0 — the raw ratio would divide by
      zero (or be 0/0 when there are no discordant questions at
      all) — and a Haldane–Anscombe corrected estimate
      (b + 0.5)/(c + 0.5) is carried alongside so a clean sweep
      still has a finite, auditable number; the corrected estimate
      is None only when there are no discordant questions, where
      the odds ratio carries no information at all.

    Returns a JSON-serialisable dict (no infinities): n, accuracy_a,
    accuracy_b, cohens_h, cohens_h_magnitude, b_only, a_only,
    discordant_odds_ratio, discordant_odds_ratio_corrected.
    """
    if len(a_correct) != len(b_correct):
        raise ValueError(
            "cannot compute paired effect size: outcome counts differ "
            f"({len(a_correct)} vs {len(b_correct)})")
    n = len(a_correct)
    accuracy_a = sum(1 for a in a_correct if a) / n if n else 0.0
    accuracy_b = sum(1 for b in b_correct if b) / n if n else 0.0
    h = _cohens_h(accuracy_a, accuracy_b)
    magnitude = ("negligible" if abs(h) < 0.2 else
                 "small" if abs(h) < 0.5 else
                 "medium" if abs(h) < 0.8 else "large")
    b_only = sum(1 for a, b in zip(a_correct, b_correct) if not a and b)
    a_only = sum(1 for a, b in zip(a_correct, b_correct) if a and not b)
    return {
        "n": n,
        "accuracy_a": accuracy_a,
        "accuracy_b": accuracy_b,
        "cohens_h": h,
        "cohens_h_magnitude": magnitude,
        "b_only": b_only,
        "a_only": a_only,
        "discordant_odds_ratio": (b_only / a_only if a_only else None),
        "discordant_odds_ratio_corrected": (
            (b_only + 0.5) / (a_only + 0.5)
            if b_only + a_only else None),
    }


def system_agreement(a_correct, b_correct):
    """Raw agreement and Cohen's kappa between the systems' correctness.

    McNemar and Cohen's h describe the *difference* between the two
    systems; this describes how much they *overlap*. Raw agreement is
    the share of questions both systems get right or both get wrong.
    Kappa corrects it for the agreement expected from the two
    accuracies alone, (observed − expected) / (1 − expected), so a
    high raw agreement that is mostly "both usually right" is not
    read as the systems behaving alike question by question. The
    both-wrong count is carried alongside because it is the shared
    failure set — the questions neither system solves, which no
    difference statistic surfaces.

    The degenerate case is a constant marginal: a system that is
    correct on every question, or wrong on every one. Observed
    agreement then equals expected agreement whatever the other
    system does, so kappa collapses to exactly 0 — not because the
    systems agree no better than chance, but because kappa has no
    variance left to work with. When both systems are constant on
    the same outcome, expected agreement is 1 and kappa is 0/0:
    undefined, reported as None rather than a conventional 1.0 that
    would claim measured agreement where nothing varied. Either way
    `constant_marginal` flags it and `constant_systems` names the
    system(s), so the report can foreground the readable numbers —
    raw agreement and the both-wrong count — instead of the
    collapsed kappa.

    Returns a JSON-serialisable dict: n, both_correct, both_wrong,
    a_only, b_only, agreement, expected_agreement, cohens_kappa
    (None when undefined), constant_marginal, constant_systems.
    """
    if len(a_correct) != len(b_correct):
        raise ValueError(
            "cannot compute system agreement: outcome counts differ "
            f"({len(a_correct)} vs {len(b_correct)})")
    n = len(a_correct)
    both_correct = sum(1 for a, b in zip(a_correct, b_correct) if a and b)
    both_wrong = sum(1 for a, b in zip(a_correct, b_correct)
                     if not a and not b)
    a_only = sum(1 for a, b in zip(a_correct, b_correct) if a and not b)
    b_only = sum(1 for a, b in zip(a_correct, b_correct) if not a and b)
    a_hits = both_correct + a_only
    b_hits = both_correct + b_only
    constant_systems = []
    if n and a_hits in (0, n):
        constant_systems.append("system_a")
    if n and b_hits in (0, n):
        constant_systems.append("system_b")
    agreement = (both_correct + both_wrong) / n if n else 0.0
    if n:
        p_a, p_b = a_hits / n, b_hits / n
        expected = p_a * p_b + (1 - p_a) * (1 - p_b)
    else:
        expected = 0.0
    if not n or expected == 1.0:
        kappa = None
    elif constant_systems:
        # Exactly 0 by construction (observed == expected); stated
        # directly so floating-point noise cannot print 1e-17.
        kappa = 0.0
    else:
        kappa = (agreement - expected) / (1 - expected)
    return {
        "n": n,
        "both_correct": both_correct,
        "both_wrong": both_wrong,
        "a_only": a_only,
        "b_only": b_only,
        "agreement": agreement,
        "expected_agreement": expected,
        "cohens_kappa": kappa,
        "constant_marginal": bool(constant_systems),
        "constant_systems": constant_systems,
    }


def percentile(values, q):
    """q-th percentile (0 <= q <= 100) by the nearest-rank method.

    Returns 0.0 for an empty input, matching the other helpers' convention
    of never crashing on a degenerate set.
    """
    if not values:
        return 0.0
    if not 0 <= q <= 100:
        raise ValueError("percentile q must be between 0 and 100")
    ordered = sorted(values)
    rank = math.ceil(q / 100 * len(ordered))
    return ordered[max(0, rank - 1)]


def latency_summary(latencies_ms):
    """Mean, p95, p99 and maximum of per-question latencies, in
    milliseconds, plus a percentile bootstrap 95% CI for the mean.

    The tail statistics sit next to the mean on purpose: p95 covers the
    slowest 5% of questions, p99 the slowest 1%, and the maximum is the
    single slowest question, so a good mean cannot hide a bad tail.
    The CI is the uncertainty on the mean: it resamples the per-question
    latencies with the same deterministic seed as the other bootstrap
    CIs, so repeated runs reproduce it. A mean whose interval is wide —
    a handful of very slow questions among fast ones — is a mean driven
    by its tail, and the p95/p99/max next to it say how bad that tail is.
    """
    if not latencies_ms:
        return {"mean_ms": 0.0, "p95_ms": 0.0, "p99_ms": 0.0,
                "max_ms": 0.0, "mean_bootstrap_95ci": (0.0, 0.0)}
    return {
        "mean_ms": sum(latencies_ms) / len(latencies_ms),
        "p95_ms": percentile(latencies_ms, 95),
        "p99_ms": percentile(latencies_ms, 99),
        "max_ms": max(latencies_ms),
        "mean_bootstrap_95ci": bootstrap_ci(latencies_ms),
    }


def sample_size_for_difference(p1, delta, alpha=0.05, power=0.8):
    """Approx. per-group n to detect p1 -> p1+delta (two proportions).

    Normal approximation; z values for common alpha/power are tabled
    to keep this dependency-free and transparent.
    """
    z_alpha = {0.05: 1.96, 0.01: 2.576}.get(alpha, 1.96)
    z_beta = {0.8: 0.842, 0.9: 1.282}.get(power, 0.842)
    p2 = p1 + delta
    if not (0 < p1 < 1 and 0 < p2 < 1):
        raise ValueError("proportions must be inside (0, 1)")
    num = (z_alpha + z_beta) ** 2 * (p1 * (1 - p1) + p2 * (1 - p2))
    return math.ceil(num / (delta ** 2))
