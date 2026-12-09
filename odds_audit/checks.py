"""The audit itself: apply a verified plan to the rows and run every check."""
from datetime import datetime, timedelta, timezone

from . import metrics as M


def _t(s):
    if s is None:
        return None
    s = s[:-1] + "+00:00" if s.endswith("Z") else s
    t = datetime.fromisoformat(s)
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def apply_plan(rows, plan):
    """Return (selected rows, counts). Leakage is flagged before anything else."""
    counts = {"rows_in": len(rows)}
    leaky = [r for r in rows if r.forecast_time >= r.event_start]
    counts["leakage_excluded"] = len(leaky)
    counts["leakage_lines"] = [r.line for r in leaky][:50]
    ok = [r for r in rows if r.forecast_time < r.event_start]

    inc = plan.get("inclusion", {})
    if inc.get("sources"):
        ok = [r for r in ok if r.source in inc["sources"]]
    if inc.get("min_volume") is not None:
        ok = [r for r in ok if r.volume is not None and r.volume >= inc["min_volume"]]
    lo, hi = _t(inc.get("event_start_from")), _t(inc.get("event_start_to"))
    if lo:
        ok = [r for r in ok if r.event_start >= lo]
    if hi:
        ok = [r for r in ok if r.event_start <= hi]
    counts["after_inclusion"] = len(ok)

    lead = timedelta(minutes=plan["snapshot_rule"]["min_lead_minutes"])
    early = [r for r in ok if r.forecast_time <= r.event_start - lead]
    counts["inside_lead_window_excluded"] = len(ok) - len(early)
    latest = {}
    for r in early:
        k = (r.event_id, r.source, r.contract_id)
        if k not in latest or r.forecast_time > latest[k].forecast_time:
            latest[k] = r
    sel = list(latest.values())
    counts["snapshots_scored"] = len(sel)

    reg = _t(plan.get("registered_at"))
    retro = sum(1 for r in sel if reg and r.event_start < reg)
    counts["events_started_before_registration"] = retro
    return sel, counts


def score_source(rows, edges):
    ps = [r.forecast_prob for r in rows]
    ys = [r.outcome for r in rows]
    table, ece = M.calibration_table(ps, ys, edges)
    bs = [(p - y) ** 2 for p, y in zip(ps, ys)]
    ess, n_events = M.clustered_ess(bs, [r.event_id for r in rows])
    fit = M.logistic_calibration(ps, ys)
    base = sum(ys) / len(ys)
    res = {
        "n": len(rows), "events": n_events, "effective_n": round(ess, 1),
        "brier": M.brier(ps, ys), "log_loss": M.log_loss(ps, ys), "ece": ece,
        "base_rate": base, "brier_climatology": base * (1 - base),
        "calibration": table,
        "bins_outside_interval": sum(1 for b in table if b["forecast_outside_interval"]),
    }
    res["favourite_longshot"] = longshot(ps, ys, fit)
    res["liquidity"] = liquidity_split(rows, edges)
    return res


def longshot(ps, ys, fit):
    out = {}
    if fit:
        a, b, sa, sb = fit
        out.update({"intercept": a, "slope": b, "slope_ci": [b - 1.96 * sb, b + 1.96 * sb]})
        if b - 1.96 * sb > 1:
            out["verdict"] = "favourite-longshot pattern: forecasts too close to 50% (slope > 1)"
        elif b + 1.96 * sb < 1:
            out["verdict"] = "overconfident: forecasts too extreme (slope < 1)"
        else:
            out["verdict"] = "no detectable slope distortion (interval covers 1)"
    for name, sel in (("longshots_p_lt_0.2", lambda p: p < 0.2),
                      ("favourites_p_gt_0.8", lambda p: p > 0.8)):
        pairs = [(p, y) for p, y in zip(ps, ys) if sel(p)]
        if pairs:
            k, n = sum(y for _, y in pairs), len(pairs)
            out[name] = {"n": n, "mean_forecast": sum(p for p, _ in pairs) / n,
                         "observed": k / n, "wilson": list(M.wilson(k, n))}
    return out


def liquidity_split(rows, edges):
    vols = sorted(r.volume for r in rows if r.volume is not None)
    if len(vols) < 30:
        return {"note": "fewer than 30 rows with volume; split skipped"}
    t1, t2 = vols[len(vols) // 3], vols[2 * len(vols) // 3]
    groups = {"low": [], "mid": [], "high": []}
    for r in rows:
        if r.volume is None:
            continue
        groups["low" if r.volume < t1 else "mid" if r.volume < t2 else "high"].append(r)
    out = {"cutoffs": [t1, t2]}
    for k, g in groups.items():
        if g:
            ps, ys = [r.forecast_prob for r in g], [r.outcome for r in g]
            out[k] = {"n": len(g), "brier": M.brier(ps, ys),
                      "ece": M.calibration_table(ps, ys, edges)[1]}
    return out


def paired(rows, a, b):
    """Same event, same contract, two sources: who forecast better? Positive = a worse."""
    ra = {(r.event_id, r.contract_id): r for r in rows if r.source == a}
    rb = {(r.event_id, r.contract_id): r for r in rows if r.source == b}
    keys = sorted(set(ra) & set(rb))
    if not keys:
        return {"sources": [a, b], "pairs": 0, "note": "no shared events"}
    mism = [k for k in keys if ra[k].outcome != rb[k].outcome]
    keys = [k for k in keys if k not in set(mism)]
    diffs = [(ra[k].forecast_prob - ra[k].outcome) ** 2 - (rb[k].forecast_prob - rb[k].outcome) ** 2
             for k in keys]
    lo, hi = M.cluster_bootstrap_mean(diffs, [k[0] for k in keys])
    mean = sum(diffs) / len(diffs)
    if hi < 0:
        v = f"{a} better on shared events"
    elif lo > 0:
        v = f"{b} better on shared events"
    else:
        v = "no detectable difference"
    return {"sources": [a, b], "pairs": len(keys), "outcome_mismatch_dropped": len(mism),
            "mean_brier_diff_a_minus_b": mean, "ci95": [lo, hi], "verdict": v}


def audit(rows, plan):
    sel, counts = apply_plan(rows, plan)
    report = {"counts": counts, "sources": {}}
    for s in sorted({r.source for r in sel}):
        g = [r for r in sel if r.source == s]
        if g:
            report["sources"][s] = score_source(g, plan["bins"])
    cmp = plan.get("compare")
    if cmp and len(cmp) == 2:
        report["paired"] = paired(sel, cmp[0], cmp[1])
    return report
