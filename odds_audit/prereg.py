"""Sealed pre-registration.

Write the analysis plan down, hash it, and record the hash somewhere you cannot quietly
edit (a commit, a forum post, an email) BEFORE looking at outcomes. Scoring refuses to
run unless the plan file still hashes to the value you recorded.

What the code can prove is only "this file matches the hash you supplied". That the plan
came before the outcomes rests on WHERE the hash was recorded and when (the commit, post or
email time), which the reader has to check; registered_at is the author's own word.

Everything that could be tuned after seeing results lives in the plan: bins, lead times
(also per claim type), the word-label map, the reference price, who resolves outcomes,
the minimum sample, paired-comparison timing, and the governance fields used when the tool
acts as an outside observer (author, who sealed the plan, resolver).
"""
import hashlib
import json
import math
import os
from datetime import datetime, timezone

DEFAULTS = {
    "min_n": 100,
    "paired_max_gap_minutes": 60,
    "require_time_evidence": False,
    "registry_required": False,
    "mode": "standard",
    "lead_minutes_by_type": {},
    "label_map": None,
    "reference_price": None,
    "resolver": None,
    "author": None,
    "sealed_by": [],
}


class PreregMismatch(Exception):
    pass


def make_prereg(n_bins=10, min_lead_minutes=60, sources=None, min_volume=None,
                start_from=None, start_to=None, compare=None, note="", registered_at=None,
                label_map=None, min_n=100, lead_minutes_by_type=None, reference_price=None,
                resolver=None, author=None, sealed_by=None, mode="standard",
                require_time_evidence=False, registry_required=False,
                paired_max_gap_minutes=60):
    if isinstance(n_bins, bool) or not isinstance(n_bins, int) or not 2 <= n_bins <= 1000:
        raise ValueError("n_bins must be a whole number from 2 to 1000")
    if mode not in ("standard", "observer"):
        raise ValueError("mode must be 'standard' or 'observer'")
    for k, v in (label_map or {}).items():
        if not 0.0 <= float(v) <= 1.0:
            raise ValueError(f"label_map value for {k!r} must be in [0,1]")
    edges = [round(i / n_bins, 10) for i in range(n_bins + 1)]
    return validate_plan({
        "tool": "odds-audit",
        "schema_version": 2,
        "registered_at": registered_at or datetime.now(timezone.utc).replace(microsecond=0)
        .isoformat().replace("+00:00", "Z"),
        "bins": edges,
        "snapshot_rule": {
            "type": "latest_before_start",
            "min_lead_minutes": min_lead_minutes,
            "description": "per (event_id, source, contract_id) use the latest forecast made at "
                           "least the lead time (per claim_type if listed) before event_start; "
                           "forecasts at or after event_start are leakage and are excluded",
        },
        "lead_minutes_by_type": dict(lead_minutes_by_type or {}),
        "inclusion": {
            "sources": sources,
            "min_volume": min_volume,
            "event_start_from": start_from,
            "event_start_to": start_to,
        },
        "compare": compare,
        "paired_max_gap_minutes": paired_max_gap_minutes,
        "label_map": label_map,
        "reference_price": reference_price,
        "resolver": resolver,
        "min_n": min_n,
        "require_time_evidence": require_time_evidence,
        "registry_required": registry_required,
        "mode": mode,
        "author": author,
        "sealed_by": list(sealed_by or []),
        "note": note,
    })


def _num(x, name, integer=False):
    if isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x) or x < 0 \
            or (integer and int(x) != x):
        raise ValueError(f"plan field {name} must be a {'whole ' if integer else ''}number >= 0, "
                         f"got {x!r}")


def _aware(x, name):
    if x is None:
        return
    s = str(x)
    s = s[:-1] + "+00:00" if s.endswith("Z") else s
    try:
        t = datetime.fromisoformat(s)
    except ValueError:
        raise ValueError(f"plan field {name} is not an ISO timestamp: {x!r}")
    if t.tzinfo is None:
        raise ValueError(f"plan field {name} has no timezone: {x!r}")
    return t


def _dict(plan, key):
    v = plan_get(plan, key)
    if v is None:
        return {}
    if not isinstance(v, dict):
        raise ValueError(f"plan field {key} must be an object (key: value), got {type(v).__name__}")
    return v


def validate_plan(plan):
    """Reject a plan whose values would make the checks meaningless or crash later.
    Runs on every plan written AND every plan loaded, so a hand-edited plan gets the same
    checks as one made by `prereg`."""
    bins = plan.get("bins")
    if (not isinstance(bins, list) or len(bins) < 3 or bins[0] != 0 or bins[-1] != 1
            or any(isinstance(b, bool) or not isinstance(b, (int, float)) or not math.isfinite(b)
                   for b in bins)
            or any(b2 <= b1 for b1, b2 in zip(bins, bins[1:]))):
        raise ValueError("plan field bins must be increasing edges from 0 to 1 (at least 2 bins)")
    sr = plan.get("snapshot_rule")
    if not isinstance(sr, dict) or "min_lead_minutes" not in sr:
        raise ValueError("plan field snapshot_rule.min_lead_minutes is missing")
    _num(sr["min_lead_minutes"], "snapshot_rule.min_lead_minutes")
    for k, v in _dict(plan, "lead_minutes_by_type").items():
        _num(v, f"lead_minutes_by_type[{k!r}]")
    _num(plan_get(plan, "min_n"), "min_n", integer=True)
    _num(plan_get(plan, "paired_max_gap_minutes"), "paired_max_gap_minutes")
    for k, v in _dict(plan, "label_map").items():
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0.0 <= v <= 1.0:
            raise ValueError(f"label_map value for {k!r} must be a number in [0,1]")
    if plan_get(plan, "mode") not in ("standard", "observer"):
        raise ValueError("plan field mode must be 'standard' or 'observer'")
    cmp = plan.get("compare")
    if cmp is not None and (not isinstance(cmp, list) or len(cmp) != 2 or cmp[0] == cmp[1]):
        raise ValueError("plan field compare must be two different sources")
    for k in ("require_time_evidence", "registry_required"):
        if not isinstance(plan_get(plan, k), bool):
            raise ValueError(f"plan field {k} must be true or false, got {plan_get(plan, k)!r}")
    _aware(plan.get("registered_at"), "registered_at")
    inc = _dict(plan, "inclusion")
    if inc.get("sources") is not None and (not isinstance(inc["sources"], list)
                                           or not inc["sources"]):
        raise ValueError("plan field inclusion.sources must be a non-empty list, or absent "
                         "for no restriction (an empty list would silently mean 'all')")
    if cmp is not None and inc.get("sources") and not set(cmp) <= set(inc["sources"]):
        raise ValueError("plan field compare names a source that inclusion.sources excludes")
    lo = _aware(inc.get("event_start_from"), "inclusion.event_start_from")
    hi = _aware(inc.get("event_start_to"), "inclusion.event_start_to")
    if lo and hi and lo > hi:
        raise ValueError("plan window event_start_from is after event_start_to (selects nothing)")
    if inc.get("min_volume") is not None:
        _num(inc["min_volume"], "inclusion.min_volume")
    return plan


def plan_get(plan, key):
    """Read a plan field, falling back to the default for older (schema 1) plans."""
    return plan.get(key, DEFAULTS.get(key))


def canonical_bytes(prereg):
    # allow_nan=False: NaN/Infinity are not JSON and must never be sealed into a plan
    return (json.dumps(prereg, sort_keys=True, indent=2, allow_nan=False) + "\n").encode("utf-8")


def sha256_bytes(b):
    return hashlib.sha256(b).hexdigest()


def write_prereg(path, prereg):
    b = canonical_bytes(prereg)
    tmp = path + ".tmp"
    with open(tmp, "wb") as fh:        # write then rename: no half-written plan on a crash
        fh.write(b)
    os.replace(tmp, path)
    return sha256_bytes(b)


def load_verified(path, expected_sha):
    """Load the plan only if its exact bytes hash to expected_sha."""
    with open(path, "rb") as fh:
        b = fh.read()
    actual = sha256_bytes(b)
    exp = (expected_sha or "").strip().lower()
    if len(exp) != 64 or actual != exp:
        raise PreregMismatch(
            f"pre-registration hash mismatch: file hashes to {actual}, recorded value is "
            f"{exp or '(none)'}; refusing to score. If the plan changed, register a new one "
            f"and say so in the write-up.")
    return validate_plan(json.loads(b.decode("utf-8"), parse_constant=_no_nan)), actual


def _no_nan(tok):
    raise ValueError(f"plan contains {tok}, which is not valid JSON")
