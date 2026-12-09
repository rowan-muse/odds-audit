"""Sealed pre-registration.

Write the analysis plan down, hash it, and record the hash somewhere you cannot quietly
edit (a commit, a forum post, an email) BEFORE looking at outcomes. Scoring refuses to
run unless the plan file still hashes to the value you recorded.
"""
import hashlib
import json
from datetime import datetime, timezone


class PreregMismatch(Exception):
    pass


def make_prereg(n_bins=10, min_lead_minutes=60, sources=None, min_volume=None,
                start_from=None, start_to=None, compare=None, note="", registered_at=None,
                label_map=None):
    if n_bins < 2:
        raise ValueError("need at least 2 bins")
    edges = [round(i / n_bins, 10) for i in range(n_bins + 1)]
    return {
        "tool": "odds-audit",
        "schema_version": 1,
        "registered_at": registered_at or datetime.now(timezone.utc).replace(microsecond=0)
        .isoformat().replace("+00:00", "Z"),
        "bins": edges,
        "snapshot_rule": {
            "type": "latest_before_start",
            "min_lead_minutes": min_lead_minutes,
            "description": "per (event_id, source, contract_id) use the latest forecast made at "
                           "least min_lead_minutes before event_start; forecasts at or after "
                           "event_start are leakage and are excluded",
        },
        "inclusion": {
            "sources": sources,
            "min_volume": min_volume,
            "event_start_from": start_from,
            "event_start_to": start_to,
        },
        "compare": compare,
        "label_map": label_map,
        "note": note,
    }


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
