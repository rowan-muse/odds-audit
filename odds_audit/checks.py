"""The audit itself: apply a verified plan to the rows and run every check."""
from datetime import datetime, timedelta, timezone
import statistics
from itertools import combinations

from . import metrics as M
from .odds import remove_vig
from .prereg import plan_get

MIN_PAIRED_EVENTS = 10     # shared events needed before the paired comparison names a winner
MISCAL_BINS = 3            # bins outside their 95% interval needed to call miscalibration
HEDGE_RESOLUTION_SHARE = 0.05
MIN_SLOPE_SD = 0.05         # below this spread of stated probabilities the slope is noise
REGISTRY_TOLERANCE = timedelta(minutes=5)   # clock slack between a claim and its registry line


class RetrospectiveRefused(Exception):
    pass


class RegistryRequired(Exception):
    pass


def _t(s):
    if s is None:
        return None
    s = s[:-1] + "+00:00" if s.endswith("Z") else s
    t = datetime.fromisoformat(s)
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def _iso(t):
    return None if t is None else t.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _lead(plan, row):
    by = plan_get(plan, "lead_minutes_by_type") or {}
    m = by.get(row.claim_type, plan.get("snapshot_rule", {}).get("min_lead_minutes", 60))
    return timedelta(minutes=m)


def _select(rows, plan, counts=None, prefix=""):
    """Leakage, inclusion, lead window, one snapshot per contract. Returns selected rows."""
    c = counts if counts is not None else {}
    leaky = [r for r in rows if r.forecast_time >= r.event_start]
    c[prefix + "leakage_excluded"] = len(leaky)
    c[prefix + "leakage_lines"] = [r.line for r in leaky][:50]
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
    c[prefix + "after_inclusion"] = len(ok)
    early = [r for r in ok if r.forecast_time <= r.event_start - _lead(plan, r)]
    c[prefix + "inside_lead_window_excluded"] = len(ok) - len(early)
    latest = {}
    for r in early:
        k = (r.event_id, r.source, r.contract_id)
        if k not in latest or r.forecast_time > latest[k].forecast_time:
            latest[k] = r
    # sorted so every later step sees the same order whatever order the CSV rows came in
    return [latest[k] for k in sorted(latest, key=lambda k: (k[0], k[1], k[2]))]


def apply_plan(rows, plan):
    """Return (selected rows, counts). Leakage is flagged before anything else."""
    counts = {"rows_in": len(rows)}
    sel = _select(rows, plan, counts)
    with_ev = sum(1 for r in sel if r.has_time_evidence)
    counts["time_evidence"] = {"with": with_ev, "without": len(sel) - with_ev}
    if plan_get(plan, "require_time_evidence"):
        counts["unverified_time_excluded"] = len(sel) - with_ev
        sel = [r for r in sel if r.has_time_evidence]
    counts["snapshots_scored"] = len(sel)
    reg = _t(plan.get("registered_at"))
    counts["registered_at"] = _iso(reg)
    counts["earliest_event_start"] = _iso(min((r.event_start for r in sel), default=None))
    counts["earliest_stated"] = _iso(min((r.forecast_time for r in sel), default=None))
    counts["events_started_before_registration"] = sum(
        1 for r in sel if reg and r.event_start < reg)
    return sel, counts


def score_source(rows, edges, min_n=0, boot_reps=1000):
    ps = [r.forecast_prob for r in rows]
    ys = [r.outcome for r in rows]
    bs = [(p - y) ** 2 for p, y in zip(ps, ys)]
    ess, n_events = M.clustered_ess(bs, [r.event_id for r in rows])
    base = sum(ys) / len(ys)
    lo, hi = (M.cluster_bootstrap_mean(bs, [r.event_id for r in rows], reps=boot_reps)
              if boot_reps else (None, None))
    res = {
        "n": len(rows), "events": n_events, "effective_n": round(ess, 1),
        "brier": M.brier(ps, ys), "brier_ci95": [lo, hi], "log_loss": M.log_loss(ps, ys),
        "base_rate": base, "brier_climatology": base * (1 - base),
        "murphy": M.murphy(ps, ys, edges), "spread": M.spread(ps, edges),
        "gated": ess < min_n,
    }
    if res["gated"]:
        res["note"] = (f"effective n {ess:.0f} is below the plan's min_n {min_n}: calibration "
                       "table, ECE, slope and liquidity split are not reported")
        return res
    table, ece = M.calibration_table(ps, ys, edges)
    res["ece"] = ece
    res["calibration"] = table
    res["bins_outside_interval"] = sum(1 for b in table if b["forecast_outside_interval"])
    res["favourite_longshot"] = longshot(ps, ys, M.logistic_calibration(ps, ys))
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
    else:
        out["verdict"] = "slope not estimable: the logistic fit failed or did not converge"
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
    if t1 == t2:
        return {"note": f"volumes too tied to split into terciles (cutoffs both {t1}); split skipped"}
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


def devig_sensitivity(rows):
    """Refit the calibration slope with the margin left in, removed proportionally, and
    removed by the power method. Needs market_id + raw_prob for every outcome of a market."""
    groups = {}
    for r in rows:
        if r.market_id and r.raw_prob is not None:
            groups.setdefault((r.market_id, r.forecast_time), []).append(r)
    # a usable market has 2+ logged outcomes, a positive overround base and exactly one
    # winner; anything else is incomplete or mis-resolved and is counted, not de-vigged
    full = {k: g for k, g in groups.items() if len(g) >= 2 and 0 < sum(x.raw_prob for x in g)
            and sum(x.outcome for x in g) == 1}
    if not full:
        return None
    out = {"markets": len(full), "markets_skipped": len(groups) - len(full)}
    for method in ("raw", "proportional", "power"):
        ps, ys = [], []
        for g in full.values():
            raw = [min(max(x.raw_prob, 1e-6), 1 - 1e-6) for x in g]
            fair = raw if method == "raw" else remove_vig(raw, method)
            ps += fair
            ys += [x.outcome for x in g]
        fit = M.logistic_calibration(ps, ys)
        if fit:
            a, b, sa, sb = fit
            out[method] = {"slope": b, "slope_ci": [b - 1.96 * sb, b + 1.96 * sb],
                           "brier": M.brier(ps, ys)}
    verdicts = {m: ("above 1" if v["slope_ci"][0] > 1 else "below 1" if v["slope_ci"][1] < 1
                    else "covers 1") for m, v in out.items() if isinstance(v, dict)}
    out["slope_verdicts"] = verdicts
    # robust only if all three methods produced a fit and they agree
    out["robust"] = len(verdicts) == 3 and len(set(verdicts.values())) == 1
    return out


def drop_sensitivity(sel, aside_sel):
    """How much could the set-aside rows (unresolved, void) move each source's Brier?
    best/worst case give each set-aside row its kindest / harshest outcome, so they bound
    the score; 'all 0' and 'all 1' are two simple scenarios inside those bounds."""
    out = {}
    for s in sorted({r.source for r in sel} | {r.source for r in aside_sel}):
        g = [r for r in sel if r.source == s]
        a = [r for r in aside_sel if r.source == s]
        if not a:
            continue
        ps = [r.forecast_prob for r in g] + [r.forecast_prob for r in a]
        ys0 = [r.outcome for r in g] + [0] * len(a)
        ys1 = [r.outcome for r in g] + [1] * len(a)
        out[s] = {"set_aside": len(a),
                  "unresolved": sum(1 for r in a if r.status == "unresolved"),
                  "void": sum(1 for r in a if r.status == "void"),
                  "brier_scored": M.brier([r.forecast_prob for r in g],
                                          [r.outcome for r in g]) if g else None,
                  "brier_if_all_0": M.brier(ps, ys0), "brier_if_all_1": M.brier(ps, ys1),
                  "brier_best_case": M.brier(ps, [r.outcome for r in g] +
                                             [1 if r.forecast_prob >= 0.5 else 0 for r in a]),
                  "brier_worst_case": M.brier(ps, [r.outcome for r in g] +
                                              [0 if r.forecast_prob >= 0.5 else 1 for r in a])}
    return out


def paired(rows, a, b, max_gap_minutes=60):
    """Same event, same contract, two sources: who forecast better? Positive = a worse.
    Pairs whose snapshot times differ by more than max_gap_minutes are excluded, which
    limits (does not remove) the credit one source gets for forecasting later; the signed
    mean gap is reported so a consistent lead shows. Fewer than MIN_PAIRED_EVENTS shared
    events gives no verdict."""
    ra = {(r.event_id, r.contract_id): r for r in rows if r.source == a}
    rb = {(r.event_id, r.contract_id): r for r in rows if r.source == b}
    keys = sorted(set(ra) & set(rb))
    if not keys:
        return {"sources": [a, b], "pairs": 0, "note": "no shared events"}
    gap = {k: abs((ra[k].forecast_time - rb[k].forecast_time).total_seconds()) / 60 for k in keys}
    far = [k for k in keys if gap[k] > max_gap_minutes]
    mism = [k for k in keys if ra[k].outcome != rb[k].outcome]
    drop = set(far) | set(mism)
    keys = [k for k in keys if k not in drop]
    out = {"sources": [a, b], "pairs": len(keys), "outcome_mismatch_dropped": len(mism),
           "time_gap_excluded": len(far), "max_gap_minutes_allowed": max_gap_minutes}
    if not keys:
        out["note"] = "no pairs left after timing/outcome checks"
        return out
    gaps = sorted(gap[k] for k in keys)
    signed = [(ra[k].forecast_time - rb[k].forecast_time).total_seconds() / 60 for k in keys]
    out["time_gap_minutes"] = {"median": statistics.median(gaps), "max": gaps[-1],
                               "mean_signed_a_minus_b": sum(signed) / len(signed)}
    diffs = [(ra[k].forecast_prob - ra[k].outcome) ** 2 - (rb[k].forecast_prob - rb[k].outcome) ** 2
             for k in keys]
    lo, hi = M.cluster_bootstrap_mean(diffs, [k[0] for k in keys])
    out["mean_brier_diff_a_minus_b"] = sum(diffs) / len(diffs)
    out["ci95"] = [lo, hi]
    n_ev = len({k[0] for k in keys})
    out["events"] = n_ev
    if n_ev < MIN_PAIRED_EVENTS or lo is None:
        out["verdict"] = f"too few shared events ({n_ev} < {MIN_PAIRED_EVENTS}) for a verdict"
    else:
        out["verdict"] = (f"{a} better on shared events" if hi < 0 else
                          f"{b} better on shared events" if lo > 0 else "no detectable difference")
    return out


def cross_source(rows, min_shared=10):
    """Do sources make the same mistakes? High error correlation means their agreement is
    not independent confirmation."""
    by = {}
    for r in rows:
        by.setdefault(r.source, {})[(r.event_id, r.contract_id)] = r
    out = []
    for a, b in combinations(sorted(by), 2):
        keys = [k for k in sorted(set(by[a]) & set(by[b]))
                if by[a][k].outcome == by[b][k].outcome]   # disagreeing outcomes: data error
        if len(keys) < min_shared:
            continue
        pa = [by[a][k].forecast_prob for k in keys]
        pb = [by[b][k].forecast_prob for k in keys]
        y = [by[a][k].outcome for k in keys]
        # a forecast of exactly 0.5 makes no call, so it is never counted as a miss
        wa = [p != 0.5 and (p > 0.5) != bool(o) for p, o in zip(pa, y)]
        wb = [p != 0.5 and (p > 0.5) != bool(o) for p, o in zip(pb, y)]
        either = sum(1 for x, z in zip(wa, wb) if x or z)
        out.append({"sources": [a, b], "shared": len(keys),
                    "forecast_correlation": M.pearson(pa, pb),
                    "error_correlation": M.within_outcome_correlation(pa, pb, y),
                    "both_wrong_share_of_misses":
                        (sum(1 for x, z in zip(wa, wb) if x and z) / either) if either else None})
    return out


def registry_check(registry, rows, aside):
    """Compare the append-only claim registry with what reached the scored data.
    Missing claims are the signature of selective logging."""
    keyed = any(e["source"] for e in registry)
    data = {}
    for r in list(rows) + list(aside):
        data.setdefault(r.source, set()).add(r.event_id)
    out = {}
    if keyed:
        reg = {}
        for e in registry:
            reg.setdefault(e["source"], set()).add(e["event_id"])
        for s in sorted(set(reg) | set(data)):
            R, D = reg.get(s, set()), data.get(s, set())
            out[s] = {"registered": len(R), "logged": len(D & R),
                      "missing": sorted(R - D)[:50], "missing_n": len(R - D),
                      "unregistered": sorted(D - R)[:50], "unregistered_n": len(D - R),
                      "drop_rate": (len(R - D) / len(R)) if R else None}
    else:
        R = {e["event_id"] for e in registry}
        for s in sorted(data):
            D = data[s]
            out[s] = {"registered": None, "logged": len(D & R), "missing": [], "missing_n": 0,
                      "unregistered": sorted(D - R)[:50], "unregistered_n": len(D - R),
                      "drop_rate": None}
        allD = set().union(*data.values()) if data else set()
        out["_all"] = {"registered": len(R), "missing": sorted(R - allD)[:50],
                       "missing_n": len(R - allD),
                       "drop_rate": (len(R - allD) / len(R)) if R else None}
    # A registry line issued later than the claim says it was made means the stated time
    # is not supported: the claim may have been backdated.
    issued = {(e["event_id"], e["source"]): e["issued_at"] for e in registry if e.get("issued_at")}
    late = {}
    for r in list(rows) + list(aside):
        t = issued.get((r.event_id, r.source if keyed else ""))
        if t is not None and t > r.forecast_time + REGISTRY_TOLERANCE:
            late.setdefault(r.source if keyed else "_all", set()).add(r.event_id)
    for s, ids in late.items():
        out.setdefault(s, {"registered": None, "missing_n": 0, "drop_rate": None})
        out[s]["registered_after_stated"] = sorted(ids)[:50]
        out[s]["registered_after_stated_n"] = len(ids)
    # Sources with no registry times could not be checked for late registration: say so
    # (None) instead of reporting a clean 0. (round-4 audit)
    timed = {(e["source"] if keyed else "_all") for e in registry if e.get("issued_at")}
    for s, v in out.items():
        if "registered_after_stated_n" not in v:
            v["registered_after_stated_n"] = 0 if s in timed else None
    for v in out.values():
        v["gaps"] = bool(v.get("missing_n") or v.get("unregistered_n")
                         or v.get("registered_after_stated_n"))
    return out


def _same(who, source):
    if not who:
        return False
    return who == source or who.split(":", 1)[-1] == source.split(":", 1)[-1]


def governance(plan, sources):
    """Record who wrote, sealed and resolves the plan, and warn about conflicts. The tool
    cannot enforce governance; these fields are self-declared and only as good as the
    process around them."""
    author, sealed = plan_get(plan, "author"), plan_get(plan, "sealed_by") or []
    resolver = plan_get(plan, "resolver")
    w = []
    scored_author = [s for s in sources if _same(author, s)]
    if scored_author:
        w.append(f"the plan's author ({author}) is also scored ({', '.join(scored_author)})")
    if plan_get(plan, "mode") == "observer":
        if not [s for s in sealed if not _same(author, s)]:
            w.append("observer mode: plan not sealed by anyone other than its author")
        if not resolver:
            w.append("observer mode: no resolver named in the plan")
        elif any(_same(resolver, s) for s in sources):
            w.append(f"observer mode: resolver ({resolver}) is one of the scored parties")
        if not plan_get(plan, "registry_required"):
            w.append("observer mode: plan does not require a claim registry")
        if not plan_get(plan, "require_time_evidence"):
            w.append("observer mode: plan does not require external time evidence")
    return {"author": author, "sealed_by": sealed, "resolver": resolver,
            "mode": plan_get(plan, "mode"), "warnings": w}


def _verdict(r, reg_gap):
    if r["gated"]:
        return "insufficient sample: no calibration verdict"
    if reg_gap:
        return "registry gaps (claims missing or unregistered): no calibration verdict"
    fl = r["favourite_longshot"]
    bad = []
    if r["spread"]["sd"] < MIN_SLOPE_SD:
        fl["verdict"] = "slope not estimable: stated probabilities barely vary"
    elif "slope_ci" in fl and not fl["slope_ci"][0] <= 1 <= fl["slope_ci"][1]:
        bad.append(fl["verdict"])
    if r["bins_outside_interval"] >= MISCAL_BINS:
        bad.append(f"{r['bins_outside_interval']} bins outside their 95% interval")
    if bad:
        return "miscalibrated: " + "; ".join(bad)
    share = r["murphy"]["resolution_share"]
    if share is not None and share < HEDGE_RESOLUTION_SHARE:
        return ("no detectable miscalibration, but LOW RESOLUTION: forecasts barely separate "
                "outcomes (hedging toward the base rate?)")
    return "no detectable miscalibration"


def audit(rows, plan, aside=None, registry=None, allow_retrospective=False):
    sel, counts = apply_plan(rows, plan)
    if counts["events_started_before_registration"] and not allow_retrospective:
        raise RetrospectiveRefused(
            f"{counts['events_started_before_registration']} scored claims could be known "
            f"before the plan was registered ({counts['registered_at']}; earliest "
            f"{counts['earliest_event_start']}). That is a retrospective study, not a sealed "
            "one. Re-run with --retrospective to score it anyway; the report will say so.")
    if plan_get(plan, "registry_required") and registry is None:
        raise RegistryRequired("the sealed plan requires a claim registry (--registry)")
    counts["retrospective"] = bool(counts["events_started_before_registration"])
    report = {"counts": counts, "sources": {}}
    aside_sel = _select(aside or [], plan, prefix="aside_") if aside else []
    reg = registry_check(registry, rows, aside or []) if registry is not None else None
    if reg is not None:
        report["registry"] = reg
    min_n = plan_get(plan, "min_n") or 0
    for s in sorted({r.source for r in sel}):
        g = [r for r in sel if r.source == s]
        r = score_source(g, plan["bins"], min_n)
        gap = bool(reg and (reg.get(s, {}).get("gaps") or reg.get("_all", {}).get("gaps")))
        r["verdict"] = _verdict(r, gap)
        dv = devig_sensitivity(g)
        if dv:
            r["devig_sensitivity"] = dv
            if not dv["robust"] and not r["gated"]:
                r["verdict"] += " (CAUTION: the slope conclusion changes with the de-vig method)"
        report["sources"][s] = r
    ds = drop_sensitivity(sel, aside_sel)
    if ds:
        report["drop_sensitivity"] = ds
    cmp = plan.get("compare")
    if cmp and len(cmp) == 2:
        report["paired"] = paired(sel, cmp[0], cmp[1], plan_get(plan, "paired_max_gap_minutes"))
    cs = cross_source(sel)
    if cs:
        report["cross_source"] = cs
    report["governance"] = governance(plan, sorted({r.source for r in rows}))
    report["plan_fields"] = {k: plan_get(plan, k) for k in
                             ("reference_price", "resolver", "label_map",
                              "lead_minutes_by_type", "min_n")}
    return report
