"""Sealed pre-registration.

Write the analysis plan down, hash it, and record the hash somewhere you cannot quietly
edit (a commit, a forum post, an email) BEFORE looking at outcomes. Scoring refuses to
run unless the plan file still hashes to the value you recorded.

Everything that could be tuned after seeing results lives in the plan: bins, lead times
(also per claim type), the word-label map, the reference price, who resolves outcomes,
the minimum sample, paired-comparison timing, and the governance fields used when the tool
acts as an outside observer (author, who sealed the plan, resolver).
"""
import hashlib
import json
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
    if n_bins < 2:
        raise ValueError("need at least 2 bins")
    if mode not in ("standard", "observer"):
        raise ValueError("mode must be 'standard' or 'observer'")
    for k, v in (label_map or {}).items():
        if not 0.0 <= float(v) <= 1.0:
            raise ValueError(f"label_map value for {k!r} must be in [0,1]")
    edges = [round(i / n_bins, 10) for i in range(n_bins + 1)]
    return {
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
        "require_time_evidence": bool(require_time_evidence),
        "registry_required": bool(registry_required),
        "mode": mode,
        "author": author,
        "sealed_by": list(sealed_by or []),
        "note": note,
    }


def plan_get(plan, key):
    """Read a plan field, falling back to the default for older (schema 1) plans."""
    return plan.get(key, DEFAULTS.get(key))


def canonical_bytes(prereg):
    return (json.dumps(prereg, sort_keys=True, indent=2) + "\n").encode("utf-8")


def sha256_bytes(b):
    return hashlib.sha256(b).hexdigest()


def write_prereg(path, prereg):
    b = canonical_bytes(prereg)
    with open(path, "wb") as fh:
        fh.write(b)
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
    return json.loads(b.decode("utf-8")), actual
