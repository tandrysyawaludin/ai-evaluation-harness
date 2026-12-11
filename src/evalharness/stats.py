"""Statistics for evaluation: evals are experiments.

Wilson intervals, seeded bootstrap CIs, McNemar's paired test, and a
sample-size estimator — all standard library.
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
