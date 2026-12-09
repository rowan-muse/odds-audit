"""Scores and intervals. Standard library only."""
import math
import random

EPS = 1e-6


def brier(ps, ys):
    return sum((p - y) ** 2 for p, y in zip(ps, ys)) / len(ps)


def log_loss(ps, ys):
    tot = 0.0
    for p, y in zip(ps, ys):
        p = min(max(p, EPS), 1 - EPS)
        tot -= y * math.log(p) + (1 - y) * math.log(1 - p)
    return tot / len(ps)


def wilson(k, n, z=1.959964):
    """95% Wilson score interval for k successes in n trials."""
    if n == 0:
        return (0.0, 1.0)
    ph = k / n
    den = 1 + z * z / n
    centre = (ph + z * z / (2 * n)) / den
    half = z * math.sqrt(ph * (1 - ph) / n + z * z / (4 * n * n)) / den
    return (max(0.0, centre - half), min(1.0, centre + half))


def bin_index(p, edges):
    for i in range(len(edges) - 1):
        if p < edges[i + 1] or i == len(edges) - 2:
            return i
    return len(edges) - 2


def calibration_table(ps, ys, edges):
    bins = [[] for _ in range(len(edges) - 1)]
    for p, y in zip(ps, ys):
        bins[bin_index(p, edges)].append((p, y))
    out, n = [], len(ps)
    ece = 0.0
    for i, b in enumerate(bins):
        k = sum(y for _, y in b)
        m = len(b)
        mean_p = sum(p for p, _ in b) / m if m else None
        obs = k / m if m else None
        lo, hi = wilson(k, m)
        outside = bool(m) and not (lo <= mean_p <= hi)
        if m:
            ece += m / n * abs(obs - mean_p)
        out.append({"bin": f"{edges[i]:.2f}-{edges[i+1]:.2f}", "n": m, "mean_forecast": mean_p,
                    "observed": obs, "wilson_lo": lo, "wilson_hi": hi,
                    "forecast_outside_interval": outside})
    return out, ece


def clustered_ess(values, clusters):
    """Effective sample size of a mean when values in the same cluster are correlated.

    ESS = n * naive_variance / cluster_robust_variance. Equals n when every value is
    its own cluster; drops toward the number of clusters when cluster members move together.
    """
    n = len(values)
    if n < 2:
        return float(n), len(set(clusters))
    mean = sum(values) / n
    naive = sum((v - mean) ** 2 for v in values)
    sums = {}
    for v, c in zip(values, clusters):
        sums[c] = sums.get(c, 0.0) + (v - mean)
    robust = sum(s * s for s in sums.values())
    if robust <= 0:
        return float(n), len(sums)
    return min(float(n), n * naive / robust), len(sums)


def logistic_calibration(ps, ys, iters=50):
    """Fit outcome ~ a + b*logit(p). b == 1 and a == 0 for perfect calibration.

    b > 1: forecasts too compressed toward 50% (longshots overpriced, favourites
    underpriced: the classic favourite-longshot pattern). b < 1: overconfident.
    Returns (a, b, se_a, se_b) or None if the fit fails.
    """
    xs = [math.log(min(max(p, EPS), 1 - EPS) / (1 - min(max(p, EPS), 1 - EPS))) for p in ps]
    a, b = 0.0, 1.0
    converged = False
    for _ in range(iters):
        g0 = g1 = h00 = h01 = h11 = 0.0
        for x, y in zip(xs, ys):
            z = a + b * x
            mu = 1 / (1 + math.exp(-z)) if z > -700 else 0.0
            w = mu * (1 - mu)
            g0 += y - mu
            g1 += (y - mu) * x
            h00 += w
            h01 += w * x
            h11 += w * x * x
        det = h00 * h11 - h01 * h01
        if det <= 1e-12:
            return None
        da = (h11 * g0 - h01 * g1) / det
        db = (-h01 * g0 + h00 * g1) / det
        a += da
        b += db
        if abs(da) < 1e-10 and abs(db) < 1e-10:
            converged = True
            break
    if not converged or abs(b) > 1e6:
        return None                # no stable fit (e.g. separation): report nothing, not noise
    return a, b, math.sqrt(h11 / det), math.sqrt(h00 / det)


def cluster_bootstrap_mean(values, clusters, reps=2000, seed=12345):
    """95% percentile interval for a mean, resampling whole clusters."""
    groups = {}
    for v, c in zip(values, clusters):
        groups.setdefault(c, []).append(v)
    if not groups:
        return (None, None)
    keys = sorted(groups)          # fixed order: identical output whatever the row order
    rng = random.Random(seed)
    means = []
    for _ in range(reps):
        tot = cnt = 0
        for _ in keys:
            g = groups[keys[rng.randrange(len(keys))]]
            tot += sum(g)
            cnt += len(g)
        means.append(tot / cnt)
    means.sort()
    k = int(0.025 * reps)          # same number of draws cut from each tail
    return means[k], means[reps - 1 - k]


def murphy(ps, ys, edges):
    """Binned Murphy decomposition of the Brier score.

    Brier ~= reliability - resolution + uncertainty (exact up to the within-bin spread of
    forecasts, reported as 'within_bin'). Reliability: how far each bin's forecast sits from
    what happened (lower is better). Resolution: how much the forecasts separate cases that
    turn out differently (higher is better). A forecaster who always says the base rate is
    perfectly reliable and has zero resolution: calibrated but useless.
    """
    n = len(ps)
    obar = sum(ys) / n
    bins = [[] for _ in range(len(edges) - 1)]
    for p, y in zip(ps, ys):
        bins[bin_index(p, edges)].append((p, y))
    rel = res = 0.0
    for b in bins:
        if not b:
            continue
        m = len(b)
        pk = sum(p for p, _ in b) / m
        ok = sum(y for _, y in b) / m
        rel += m / n * (pk - ok) ** 2
        res += m / n * (ok - obar) ** 2
    unc = obar * (1 - obar)
    bs = brier(ps, ys)
    return {"reliability": rel, "resolution": res, "uncertainty": unc,
            "within_bin": bs - (rel - res + unc),
            "brier_skill_score": (1 - bs / unc) if unc > 0 else None,
            "resolution_share": (res / unc) if unc > 0 else None}


def spread(ps, edges):
    """Distribution of stated probabilities: counts per bin, SD, and share near 50%."""
    counts = [0] * (len(edges) - 1)
    for p in ps:
        counts[bin_index(p, edges)] += 1
    n = len(ps)
    m = sum(ps) / n
    sd = math.sqrt(sum((p - m) ** 2 for p in ps) / n)
    return {"counts_per_bin": counts, "sd": sd,
            "share_0.4_to_0.6": sum(1 for p in ps if 0.4 <= p <= 0.6) / n}


def pearson(xs, ys):
    n = len(xs)
    if n < 3:
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    if sxx <= 0 or syy <= 0:
        return None
    return sxy / math.sqrt(sxx * syy)


def within_outcome_correlation(pa, pb, ys):
    """Correlation of two sources' forecasts after removing what the outcome explains:
    pooled within the y=0 and y=1 groups. Plain correlation of errors (p - y) is dominated
    by the shared outcome, so two unrelated forecasters would look strongly correlated."""
    sxy = sxx = syy = 0.0
    for g in (0, 1):
        A = [a for a, y in zip(pa, ys) if y == g]
        B = [b for b, y in zip(pb, ys) if y == g]
        if len(A) < 2:
            continue
        ma, mb = sum(A) / len(A), sum(B) / len(B)
        sxy += sum((a - ma) * (b - mb) for a, b in zip(A, B))
        sxx += sum((a - ma) ** 2 for a in A)
        syy += sum((b - mb) ** 2 for b in B)
    if sxx <= 0 or syy <= 0:
        return None
    return sxy / math.sqrt(sxx * syy)
