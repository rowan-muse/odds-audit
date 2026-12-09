"""CSV input schema and loading.

Required columns: event_id, source, forecast_prob, forecast_time, event_start, outcome
Optional columns: volume, contract_id
- forecast_prob: probability in [0,1] (convert odds first; see odds.py)
- forecast_time, event_start: ISO 8601 timestamps; a trailing Z or offset is expected.
  Naive timestamps are read as UTC and counted in the warnings.
- outcome: 1 if the forecast event happened, 0 if not. Rows with an empty outcome
  (unresolved, voided, disputed) are dropped and counted.
- contract_id: distinguishes several contracts on the same event (winner, spread, total).
- label: optional word confidence (e.g. verified / inferred); used when forecast_prob is
  empty and the plan has a label_map turning words into numbers.

General aliases (any claim or decision, not just markets):
  claim_id|decision_id -> event_id, who -> source, confidence -> forecast_prob,
  stated_at -> forecast_time, known_at|check_by -> event_start.
"known_at" is the moment the answer could first be known; a confidence stated at or after
it is leakage. An AI forecaster is just another source, e.g. source="model:<name>".
"""
import csv
from dataclasses import dataclass
from datetime import datetime, timezone

REQUIRED = ["event_id", "source", "forecast_prob", "forecast_time", "event_start", "outcome"]

# General names for any claim or decision with a stated confidence. Either set works.
ALIASES = {
    "claim_id": "event_id", "decision_id": "event_id",
    "who": "source",
    "confidence": "forecast_prob",
    "stated_at": "forecast_time",
    "known_at": "event_start", "check_by": "event_start",
}


@dataclass(frozen=True)
class Row:
    event_id: str
    source: str
    forecast_prob: float
    forecast_time: datetime
    event_start: datetime
    outcome: int
    volume: float | None = None
    contract_id: str = ""
    line: int = 0


def parse_time(s, warnings):
    s = s.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    t = datetime.fromisoformat(s)
    if t.tzinfo is None:
        warnings["naive_timestamps"] = warnings.get("naive_timestamps", 0) + 1
        t = t.replace(tzinfo=timezone.utc)
    return t


def _canon(rec):
    out = {}
    for k, v in rec.items():
        if k is None:
            continue
        k = k.strip()
        out[ALIASES.get(k, k)] = v
    return out


def load_csv(path, label_map=None):
    """Return (rows, warnings). Raises ValueError on a missing column or a bad value."""
    rows, warnings = [], {}
    label_map = {k.lower(): float(v) for k, v in (label_map or {}).items()}
    with open(path, newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        names = [ALIASES.get(f.strip(), f.strip()) for f in (reader.fieldnames or [])]
        req = [c for c in REQUIRED if not (c == "forecast_prob" and "label" in names)]
        missing = [c for c in req if c not in names]
        if missing:
            raise ValueError(f"missing required columns: {', '.join(missing)}")
        for i, rec in enumerate(reader, start=2):
            rec = _canon(rec)
            out = (rec.get("outcome") or "").strip()
            if out == "":
                warnings["unresolved_dropped"] = warnings.get("unresolved_dropped", 0) + 1
                continue
            if out not in ("0", "1"):
                raise ValueError(f"line {i}: outcome must be 0 or 1, got {out!r}")
            raw = (rec.get("forecast_prob") or "").strip()
            if raw == "":
                lab = (rec.get("label") or "").strip().lower()
                if lab not in label_map:
                    raise ValueError(f"line {i}: no confidence and label {lab!r} is not in the "
                                     "plan's label_map")
                p = label_map[lab]
                warnings["confidence_from_label"] = warnings.get("confidence_from_label", 0) + 1
            else:
                p = float(raw)
            if not 0.0 <= p <= 1.0:
                raise ValueError(f"line {i}: forecast_prob must be in [0,1], got {p}")
            vol = (rec.get("volume") or "").strip()
            rows.append(Row(
                event_id=rec["event_id"].strip(),
                source=rec["source"].strip(),
                forecast_prob=p,
                forecast_time=parse_time(rec["forecast_time"], warnings),
                event_start=parse_time(rec["event_start"], warnings),
                outcome=int(out),
                volume=float(vol) if vol else None,
                contract_id=(rec.get("contract_id") or "").strip(),
                line=i,
            ))
    return rows, warnings


def write_csv(path, rows):
    cols = REQUIRED + ["volume", "contract_id"]
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(cols)
        for r in rows:
            w.writerow([r.event_id, r.source, f"{r.forecast_prob:.6f}",
                        r.forecast_time.isoformat().replace("+00:00", "Z"),
                        r.event_start.isoformat().replace("+00:00", "Z"),
                        r.outcome, "" if r.volume is None else r.volume, r.contract_id])
