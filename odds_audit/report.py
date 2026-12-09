"""Plain-text rendering of an audit report."""


def _f(x, d=3):
    return "-" if x is None else f"{x:.{d}f}"


def render(rep, sha):
    c = rep["counts"]
    L = [f"odds-audit report (pre-registration sha256 {sha})", "",
         "Data handling",
         f"  rows read                         {c['rows_in']}",
         f"  LEAKAGE: forecasts at/after start {c['leakage_excluded']}  (excluded)",
         f"  after inclusion filter            {c['after_inclusion']}",
         f"  inside lead window (excluded)     {c['inside_lead_window_excluded']}",
         f"  snapshots scored                  {c['snapshots_scored']}"]
    if c["leakage_excluded"]:
        L.append(f"  first leaky CSV lines: {c['leakage_lines'][:10]}")
    if c["events_started_before_registration"]:
        L.append(f"  WARNING: {c['events_started_before_registration']} scored snapshots are for "
                 "events that started before the plan was registered (retrospective, not sealed).")
    for s, r in rep["sources"].items():
        L += ["", f"Source: {s}",
              f"  n={r['n']}  events={r['events']}  effective n={r['effective_n']}",
              f"  Brier {_f(r['brier'], 4)} (always-base-rate {_f(r['brier_climatology'], 4)})  "
              f"log loss {_f(r['log_loss'], 4)}  ECE {_f(r['ece'], 4)}",
              "  bin         n     forecast  observed  95% interval     flag"]
        for b in r["calibration"]:
            if b["n"]:
                L.append(f"  {b['bin']:10s} {b['n']:5d}   {_f(b['mean_forecast'])}     "
                         f"{_f(b['observed'])}     {_f(b['wilson_lo'])}-{_f(b['wilson_hi'])}"
                         f"      {'OUTSIDE' if b['forecast_outside_interval'] else ''}")
        fl = r["favourite_longshot"]
        if "slope" in fl:
            L.append(f"  calibration slope {_f(fl['slope'], 2)} "
                     f"[{_f(fl['slope_ci'][0], 2)}, {_f(fl['slope_ci'][1], 2)}]: {fl['verdict']}")
        liq = r["liquidity"]
        if "note" in liq:
            L.append(f"  liquidity: {liq['note']}")
        else:
            L.append("  liquidity terciles: " + "; ".join(
                f"{k} n={liq[k]['n']} Brier {_f(liq[k]['brier'], 4)} ECE {_f(liq[k]['ece'], 4)}"
                for k in ("low", "mid", "high") if k in liq))
    if "paired" in rep:
        p = rep["paired"]
        L += ["", f"Paired comparison {p['sources'][0]} vs {p['sources'][1]}: {p['pairs']} shared"]
        if p["pairs"]:
            L.append(f"  mean Brier difference (a-b) {_f(p['mean_brier_diff_a_minus_b'], 4)} "
                     f"[{_f(p['ci95'][0], 4)}, {_f(p['ci95'][1], 4)}]: {p['verdict']}")
    return "\n".join(L) + "\n"
