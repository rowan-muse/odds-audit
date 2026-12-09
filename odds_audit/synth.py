"""Synthetic datasets for tests and the README example. No real-world data."""
import math
import random
from datetime import datetime, timedelta, timezone

from .data import Row

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)


def _distort(p, slope):
    """Squash or stretch a true probability in log-odds space."""
    x = math.log(p / (1 - p))
    return 1 / (1 + math.exp(-x / slope))


def make(n_events=2000, seed=7, source="synth", slope=1.0, leaky_frac=0.0,
         contracts_per_event=1, noise=0.0, with_volume=True, outcomes=None):
    """slope > 1 makes forecasts too close to 50% (favourite-longshot style).
    leaky_frac adds forecasts stamped after the start that already 'know' the outcome.
    contracts_per_event > 1 adds near-duplicate contracts on the same event (correlated)."""
    rng = random.Random(seed)
    rows, line = [], 2
    for e in range(n_events):
        true_p = rng.uniform(0.03, 0.97)
        y = outcomes[e] if outcomes else int(rng.random() < true_p)
        start = T0 + timedelta(hours=6 * e)
        for c in range(contracts_per_event):
            p = _distort(true_p, slope)
            if noise:
                p = min(0.99, max(0.01, p + rng.gauss(0, noise)))
            vol = round(rng.lognormvariate(8, 1.5), 2) if with_volume else None
            rows.append(Row(f"E{e:05d}", source, p, start - timedelta(hours=3), start, y,
                            vol, f"c{c}", line)); line += 1
            # a later, still-legal update 30 minutes before start (inside a 60-min lead window)
            rows.append(Row(f"E{e:05d}", source, min(0.99, max(0.01, p + rng.gauss(0, 0.02))),
                            start - timedelta(minutes=30), start, y, vol, f"c{c}", line)); line += 1
            if rng.random() < leaky_frac:
                late = 0.97 if y else 0.03
                rows.append(Row(f"E{e:05d}", source, late, start + timedelta(minutes=45), start,
                                y, vol, f"c{c}", line)); line += 1
    return rows, true_outcomes(rows)


def true_outcomes(rows):
    out = {}
    for r in rows:
        out[r.event_id] = r.outcome
    return out
