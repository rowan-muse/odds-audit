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
    a = b = 0.0
    b = 1.0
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
            break
    return a, b, math.sqrt(h11 / det), math.sqrt(h00 / det)


def cluster_bootstrap_mean(values, clusters, reps=2000, seed=12345):
    """95% percentile interval for a mean, resampling whole clusters."""
    groups = {}
    for v, c in zip(values, clusters):
        groups.setdefault(c, []).append(v)
    keys = list(groups)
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
    return means[int(0.025 * reps)], means[int(0.975 * reps) - 1]
