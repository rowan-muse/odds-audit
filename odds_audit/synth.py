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
         contracts_per_event=1, noise=0.0, with_volume=True, outcomes=None, t0=None,
         hedge=False, time_evidence=""):
    """slope > 1 makes forecasts too close to 50% (favourite-longshot style).
    leaky_frac adds forecasts stamped after the start that already 'know' the outcome.
    contracts_per_event > 1 adds near-duplicate contracts on the same event (correlated).
    hedge=True: the forecaster ignores the case and states the base rate (plus a little
    noise): calibrated but with no resolution."""
    rng = random.Random(seed)
    t0 = t0 or T0
    rows, line = [], 2
    for e in range(n_events):
        true_p = rng.uniform(0.03, 0.97)
        y = outcomes[e] if outcomes else int(rng.random() < true_p)
        start = t0 + timedelta(hours=6 * e)
        for c in range(contracts_per_event):
            p = 0.5 + rng.gauss(0, 0.01) if hedge else _distort(true_p, slope)
            if noise:
                p = min(0.99, max(0.01, p + rng.gauss(0, noise)))
            vol = round(rng.lognormvariate(8, 1.5), 2) if with_volume else None
            rows.append(Row(f"E{e:05d}", source, p, start - timedelta(hours=3), start, y,
                            vol, f"c{c}", line, time_evidence)); line += 1
            # a later, still-legal update 30 minutes before start (inside a 60-min lead window)
            rows.append(Row(f"E{e:05d}", source, min(0.99, max(0.01, p + rng.gauss(0, 0.02))),
                            start - timedelta(minutes=30), start, y, vol, f"c{c}", line,
                            time_evidence)); line += 1
            if rng.random() < leaky_frac:
                late = 0.97 if y else 0.03
                rows.append(Row(f"E{e:05d}", source, late, start + timedelta(minutes=45), start,
                                y, vol, f"c{c}", line, time_evidence)); line += 1
    return rows, true_outcomes(rows)


def make_two_way(n_events=3000, seed=9, source="book:synthetic", slope=1.0, margin=0.05,
                 t0=None, longshot_margin=0.0):
    """Two-outcome markets quoted with a bookmaker margin. Each outcome is a row with
    market_id and raw_prob (margin included); forecast_prob is the proportional fair price.
    longshot_margin > 0 loads extra margin onto the underdog, as books often do."""
    rng = random.Random(seed)
    t0 = t0 or T0
    rows, line = [], 2
    for e in range(n_events):
        true_p = rng.uniform(0.05, 0.95)
        y = int(rng.random() < true_p)
        q = _distort(true_p, slope)
        raw = [q, 1 - q]
        dog = 0 if q < 0.5 else 1
        raw = [r * (1 + margin) for r in raw]
        raw[dog] += longshot_margin
        raw = [min(0.99, r) for r in raw]
        fair = [r / sum(raw) for r in raw]
        start = t0 + timedelta(hours=6 * e)
        for side, yy in ((0, y), (1, 1 - y)):
            rows.append(Row(f"M{e:05d}", source, fair[side], start - timedelta(hours=3), start, yy,
                            None, f"side{side}", line, "", "", f"M{e:05d}", raw[side]))
            line += 1
    return rows


def true_outcomes(rows):
    out = {}
    for r in rows:
        out[r.event_id] = r.outcome
    return out
