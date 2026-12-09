"""Plain-text rendering of an audit report."""


def _f(x, d=3):
    return "-" if x is None else f"{x:.{d}f}"


def render(rep, sha):
    c = rep["counts"]
    L = [f"odds-audit report (pre-registration sha256 {sha})",
         f"  plan registered {c.get('registered_at')}; earliest scored event "
         f"{c.get('earliest_event_start')}; earliest stated {c.get('earliest_stated')}"]
    if c.get("retrospective"):
        L.append(f"  RETROSPECTIVE: {c['events_started_before_registration']} scored claims could "
                 "be known before the plan was registered. Scored only because --retrospective "
                 "was given; this is not a sealed test.")
    g = rep.get("governance", {})
    L.append(f"  author {g.get('author') or '-'}; sealed by {', '.join(g.get('sealed_by') or []) or '-'}; "
             f"resolver {g.get('resolver') or '-'}; mode {g.get('mode')}")
    for w in g.get("warnings", []):
        L.append(f"  GOVERNANCE WARNING: {w}")
    L += ["", "Data handling",
          f"  rows read                         {c['rows_in']}",
          f"  LEAKAGE: forecasts at/after start {c['leakage_excluded']}  (excluded)",
          f"  after inclusion filter            {c['after_inclusion']}",
          f"  inside lead window (excluded)     {c['inside_lead_window_excluded']}"]
    if "unverified_time_excluded" in c:
        L.append(f"  no external time evidence (excl.) {c['unverified_time_excluded']}")
    L.append(f"  snapshots scored                  {c['snapshots_scored']}")
    te = c.get("time_evidence", {})
    L.append(f"  time evidence: {te.get('with', 0)} with, {te.get('without', 0)} without "
             "(stated times without outside evidence are the forecaster's own word)")
    if c["leakage_excluded"]:
        L.append(f"  first leaky CSV lines: {c['leakage_lines'][:10]}")
    if "registry" in rep:
        L += ["", "Claim registry (selective-logging check)"]
        for s, v in rep["registry"].items():
            L.append(f"  {s}: registered {v['registered'] if v['registered'] is not None else '-'}"
                     f"  missing {v['missing_n']}  unregistered {v.get('unregistered_n', 0)}"
                     f"  drop rate {_f(v['drop_rate'])}"
                     f"  registered after stated time {v.get('registered_after_stated_n', 0)}"
                     f"{'  GAPS' if v['gaps'] else ''}")
    for s, r in rep["sources"].items():
        m = r["murphy"]
        L += ["", f"Source: {s}",
              f"  VERDICT: {r['verdict']}",
              f"  n={r['n']}  events={r['events']}  effective n={r['effective_n']}",
              f"  Brier {_f(r['brier'], 4)} [{_f(r['brier_ci95'][0], 4)}, {_f(r['brier_ci95'][1], 4)}]"
              f" (always-base-rate {_f(r['brier_climatology'], 4)})  log loss {_f(r['log_loss'], 4)}",
              f"  Murphy: reliability {_f(m['reliability'], 4)}  resolution {_f(m['resolution'], 4)}"
              f"  uncertainty {_f(m['uncertainty'], 4)}  within-bin {_f(m['within_bin'], 4)}"
              f"  skill score {_f(m['brier_skill_score'], 3)}  (Brier = rel - res + unc + within-bin)",
              f"  stated-probability spread: SD {_f(r['spread']['sd'])}, "
              f"{100 * r['spread']['share_0.4_to_0.6']:.0f}% between 0.4 and 0.6"]
        if r["gated"]:
            L.append(f"  {r['note']}")
            continue
        L += [f"  ECE {_f(r['ece'], 4)}",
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
        elif fl.get("verdict"):
            L.append(f"  calibration slope: {fl['verdict']}")
        dv = r.get("devig_sensitivity")
        if dv:
            L.append(f"  de-vig sensitivity ({dv['markets']} markets): " + "; ".join(
                f"{k} slope {_f(dv[k]['slope'], 2)} [{_f(dv[k]['slope_ci'][0], 2)}, "
                f"{_f(dv[k]['slope_ci'][1], 2)}]" for k in ("raw", "proportional", "power") if k in dv)
                + ("" if dv["robust"] else "  -> CONCLUSION DEPENDS ON THE DE-VIG METHOD")
                + (f"  ({dv['markets_skipped']} market groups skipped: incomplete or not exactly "
                   "one winner)" if dv.get("markets_skipped") else ""))
        liq = r["liquidity"]
        if "note" in liq:
            L.append(f"  liquidity: {liq['note']}")
        else:
            L.append("  liquidity terciles: " + "; ".join(
                f"{k} n={liq[k]['n']} Brier {_f(liq[k]['brier'], 4)} ECE {_f(liq[k]['ece'], 4)}"
                for k in ("low", "mid", "high") if k in liq))
    if "drop_sensitivity" in rep:
        L += ["", "Set-aside rows (unresolved / void) and how much they could move Brier"]
        for s, v in rep["drop_sensitivity"].items():
            L.append(f"  {s}: {v['set_aside']} set aside ({v['unresolved']} unresolved, "
                     f"{v['void']} void); Brier {_f(v['brier_scored'], 4)} scored, "
                     f"{_f(v['brier_if_all_0'], 4)} if all 0, {_f(v['brier_if_all_1'], 4)} if all 1; "
                     f"bounds {_f(v['brier_best_case'], 4)} best to {_f(v['brier_worst_case'], 4)} worst")
    if "paired" in rep:
        p = rep["paired"]
        L += ["", f"Paired comparison {p['sources'][0]} vs {p['sources'][1]}: {p['pairs']} shared"
              f" (excluded: {p.get('time_gap_excluded', 0)} by time gap > "
              f"{p.get('max_gap_minutes_allowed', '-')} min, {p.get('outcome_mismatch_dropped', 0)} "
              "outcome mismatch)"]
        if p["pairs"]:
            L.append(f"  snapshot time gap median {_f(p['time_gap_minutes']['median'], 0)} min, "
                     f"max {_f(p['time_gap_minutes']['max'], 0)} min, mean signed (a-b) "
                     f"{_f(p['time_gap_minutes']['mean_signed_a_minus_b'], 0)} min")
            L.append(f"  mean Brier difference (a-b) {_f(p['mean_brier_diff_a_minus_b'], 4)} "
                     f"[{_f(p['ci95'][0], 4)}, {_f(p['ci95'][1], 4)}]: {p['verdict']}")
    if rep.get("cross_source"):
        L += ["", "Cross-source: do they make the same mistakes?"]
        for x in rep["cross_source"]:
            L.append(f"  {x['sources'][0]} ~ {x['sources'][1]}: {x['shared']} shared; forecast "
                     f"corr {_f(x['forecast_correlation'], 2)}; error corr (within outcome) "
                     f"{_f(x['error_correlation'], 2)}; both wrong in "
                     f"{_f(x['both_wrong_share_of_misses'], 2)} of misses")
    return "\n".join(L) + "\n"
