"""How many resolved claims do you need? A small simulation power table.

For each sample size it simulates a perfectly calibrated forecaster (to measure how often
the tool raises a false alarm) and a forecaster with a moderate favourite-longshot
distortion (to measure how often the tool catches it). Run before sealing a plan, so the
plan's min_n is chosen with eyes open, not after seeing results.
"""
from .checks import _verdict, score_source
from .prereg import make_prereg
from .synth import make


def power_table(sizes=(30, 100, 300), reps=200, slope=1.3, seed=1000):
    edges = make_prereg()["bins"]
    out = []
    for n in sizes:
        fp = hit = 0
        for i in range(reps):
            for kind, s in (("calibrated", 1.0), ("distorted", slope)):
                rows, _ = make(n_events=n, seed=seed + 7919 * i + n, slope=s, with_volume=False)
                rows = rows[0::2]                       # the 3h-before snapshot, one per event
                r = score_source(rows, edges, min_n=0, boot_reps=0)
                flagged = _verdict(r, False).startswith("miscalibrated")
                if kind == "calibrated":
                    fp += flagged
                else:
                    hit += flagged
        out.append({"n": n, "reps": reps, "false_alarm_rate": fp / reps,
                    f"power_at_slope_{slope}": hit / reps})
    return out


def render_power(rows):
    k = [x for x in rows[0] if x.startswith("power")][0]
    L = ["resolved claims   false alarms (calibrated)   caught (" + k.replace("power_at_", "") + ")"]
    for r in rows:
        L.append(f"{r['n']:>15d}   {100 * r['false_alarm_rate']:>24.0f}%   {100 * r[k]:>8.0f}%")
    return "\n".join(L) + "\n"
