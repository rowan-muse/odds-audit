"""CSV input schema and loading.

Required columns: event_id, source, forecast_prob, forecast_time, event_start, outcome
Optional columns: volume, contract_id, label, time_evidence, claim_type, market_id, raw_prob

- forecast_prob: probability in [0,1] (convert odds first; see odds.py). A value such as
  70 is rejected: write 0.70. Percent-style input is never guessed.
- forecast_time, event_start: ISO 8601 timestamps WITH a timezone (a trailing Z or an
  offset such as -05:00). Timestamps without a timezone are rejected.
- outcome: 1 if the forecast event happened, 0 if not. Empty = unresolved (still open).
  push / void / refund / cancelled = settled without a winner. Both kinds are set aside,
  counted separately and used in the drop-sensitivity check; they are never scored as 0/1.
- contract_id: distinguishes several contracts on the same event (winner, spread, total).
- label: optional word confidence (e.g. verified / inferred); used when forecast_prob is
  empty and the SEALED plan has a label_map turning words into numbers.
- time_evidence: where the stated time can be checked independently of the forecaster,
  e.g. a commit SHA or a URL to a timestamped post, or "none". A time the forecaster wrote
  down itself is not evidence.
- claim_type: optional category (e.g. fix, reply, game) for per-type lead times in the plan.
- market_id + raw_prob: rows of one source with the same market_id and forecast_time are the
  full set of outcomes of one market; raw_prob is the implied probability before the
  bookmaker margin is removed. Used for the de-vig sensitivity check.

General aliases (any claim or decision, not just markets):
  claim_id|decision_id -> event_id, who -> source, confidence -> forecast_prob,
  stated_at -> forecast_time, known_at|check_by -> event_start.
"known_at" is the moment the answer could first be known; a confidence stated at or after
it is leakage. An AI forecaster is just another source, e.g. source="model:<name>".
"""
import csv
from dataclasses import dataclass
import math
from datetime import datetime, timedelta, timezone

REQUIRED = ["event_id", "source", "forecast_prob", "forecast_time", "event_start", "outcome"]

ALIASES = {
    "claim_id": "event_id", "decision_id": "event_id",
    "who": "source",
    "confidence": "forecast_prob",
    "stated_at": "forecast_time",
    "known_at": "event_start", "check_by": "event_start",
}

VOID_WORDS = {"push", "void", "voided", "refund", "refunded", "cancelled", "canceled"}


@dataclass(frozen=True)
class Row:
    event_id: str
    source: str
    forecast_prob: float
    forecast_time: datetime
    event_start: datetime
    outcome: int | None
    volume: float | None = None
    contract_id: str = ""
    line: int = 0
    time_evidence: str = ""
    claim_type: str = ""
    market_id: str = ""
    raw_prob: float | None = None
    status: str = "resolved"      # resolved | unresolved | void

    @property
    def has_time_evidence(self):
        return self.time_evidence.strip().lower() not in ("", "none", "n/a", "na", "-")


def parse_time(s, line=None):
    s = (s or "").strip()
    if not s:
        raise ValueError(f"line {line}: empty timestamp")
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    t = datetime.fromisoformat(s)
    if t.tzinfo is None:
        raise ValueError(f"line {line}: timestamp {s!r} has no timezone; add Z or an offset "
                         "such as -05:00 (a guessed timezone can hide leakage)")
    return t.astimezone(timezone.utc)   # one zone everywhere: mixed offsets compare and print alike


def _float(raw, line, what):
    try:
        return float(raw)
    except (TypeError, ValueError):
        raise ValueError(f"line {line}: {what} must be a number, got {raw!r}") from None


def parse_prob(raw, line, what="forecast_prob"):
    p = _float(raw, line, what)
    if p != p:
        raise ValueError(f"line {line}: {what} is NaN")
    if 1.0 < p <= 100.0:
        raise ValueError(f"line {line}: {what} {raw!r} looks like a percentage; write it as a "
                         f"probability between 0 and 1 (e.g. {p / 100:.2f})")
    if not 0.0 <= p <= 1.0:
        raise ValueError(f"line {line}: {what} must be in [0,1], got {raw!r}")
    return p


def _canon(rec):
    out = {}
    for k, v in rec.items():
        if k is None:
            continue
        k = k.strip()
        out[ALIASES.get(k, k)] = v
    return out


def _bump(w, k, n=1):
    w[k] = w.get(k, 0) + n


def load_csv_full(path, label_map=None):
    """Return (resolved rows, set-aside rows, warnings).

    Set-aside rows are unresolved (status 'unresolved') or settled without a winner
    (status 'void'); their outcome is None. Raises ValueError on any schema problem.
    """
    rows, aside, warnings, seen = [], [], {}, {}
    label_map = {k.lower(): float(v) for k, v in (label_map or {}).items()}
    with open(path, newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        names = [ALIASES.get(f.strip(), f.strip()) for f in (reader.fieldnames or [])]
        dup_cols = sorted({n for n in names if names.count(n) > 1})
        if dup_cols:
            raise ValueError(f"columns given twice (check aliases): {', '.join(dup_cols)}")
        req = [c for c in REQUIRED if not (c == "forecast_prob" and "label" in names)]
        missing = [c for c in req if c not in names]
        if missing:
            raise ValueError(f"missing required columns: {', '.join(missing)}")
        for rec in reader:
            i = reader.line_num          # physical line, right even after quoted newlines
            rec = _canon(rec)
            out = (rec.get("outcome") or "").strip().lower()
            if out == "":
                status, y = "unresolved", None
            elif out in VOID_WORDS:
                status, y = "void", None
            elif out in ("0", "1"):
                status, y = "resolved", int(out)
            else:
                raise ValueError(f"line {i}: outcome must be 0, 1, empty (unresolved) or "
                                 f"push/void, got {out!r}")
            raw = (rec.get("forecast_prob") or "").strip()
            if raw == "":
                lab = (rec.get("label") or "").strip().lower()
                if lab not in label_map:
                    raise ValueError(f"line {i}: no confidence and label {lab!r} is not in the "
                                     "sealed plan's label_map")
                p = label_map[lab]
                _bump(warnings, "confidence_from_label")
            else:
                p = parse_prob(raw, i)
            rp = (rec.get("raw_prob") or "").strip()
            vol = (rec.get("volume") or "").strip()
            if vol:
                v = _float(vol, i, "volume")
                if not math.isfinite(v) or v < 0:
                    raise ValueError(f"line {i}: volume must be a finite number >= 0, got {vol!r}")
            row = Row(
                event_id=(rec.get("event_id") or "").strip(),
                source=(rec.get("source") or "").strip(),
                forecast_prob=p,
                forecast_time=parse_time(rec.get("forecast_time"), i),
                event_start=parse_time(rec.get("event_start"), i),
                outcome=y,
                volume=v if vol else None,
                contract_id=(rec.get("contract_id") or "").strip(),
                line=i,
                time_evidence=(rec.get("time_evidence") or "").strip(),
                claim_type=(rec.get("claim_type") or "").strip(),
                market_id=(rec.get("market_id") or "").strip(),
                raw_prob=parse_prob(rp, i, "raw_prob") if rp else None,
                status=status,
            )
            if not row.event_id or not row.source:
                raise ValueError(f"line {i}: event_id and source must not be empty")
            key = (row.event_id, row.source, row.contract_id, row.forecast_time)
            if key in seen:
                raise ValueError(f"line {i}: duplicate of line {seen[key]} (same claim id, "
                                 "source, contract and stated time). Several snapshots of one "
                                 "claim at different times are fine; the plan's snapshot rule "
                                 "picks one")
            seen[key] = i
            if status == "resolved":
                rows.append(row)
            else:
                aside.append(row)
                _bump(warnings, "unresolved_set_aside" if status == "unresolved"
                      else "void_set_aside")
    outc = {}
    for r in rows:
        k = (r.event_id, r.contract_id)
        if k in outc and outc[k][0] != r.outcome:
            raise ValueError(f"line {r.line}: outcome {r.outcome} conflicts with line "
                             f"{outc[k][1]} for the same event/contract")
        outc.setdefault(k, (r.outcome, r.line))
    # one source voiding a claim another scores is allowed (books differ on void rules),
    # but it is counted so the reader can see it
    voided = {(r.event_id, r.contract_id) for r in aside if r.status == "void"}
    clash = len(voided & set(outc))
    if clash:
        warnings["void_and_resolved_same_claim"] = clash
    return rows, aside, warnings


def load_csv(path, label_map=None):
    """Return (resolved rows, warnings). Kept for backward compatibility."""
    rows, aside, warnings = load_csv_full(path, label_map)
    if aside:
        warnings["unresolved_dropped"] = len(aside)
    return rows, warnings


def load_registry(path):
    """Append-only claim registry: one line per claim, written when the claim was made.

    Columns: claim_id (or event_id), optional who/source, optional issued_at, optional
    evidence (commit SHA / URL). A claim id may appear once per source (once in all, when no
    line names a source); repeats are rejected.
    """
    out, seen, keyed = [], set(), set()
    with open(path, newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        for rec in reader:
            i = reader.line_num
            rec = _canon(rec)
            cid = (rec.get("event_id") or "").strip()
            if not cid:
                raise ValueError(f"registry line {i}: empty claim id")
            src = (rec.get("source") or "").strip()
            if (cid, src) in seen:
                raise ValueError(f"registry line {i}: duplicate claim id {cid!r}")
            seen.add((cid, src))
            keyed.add(bool(src))
            if len(keyed) > 1:
                raise ValueError(f"registry line {i}: some lines name a source and some don't; "
                                 "fill the source on every line or on none")
            iss = (rec.get("issued_at") or "").strip()
            out.append({"event_id": cid, "source": src,
                        "issued_at": parse_time(iss, f"registry {i}") if iss else None,
                        "evidence": (rec.get("evidence") or "").strip()})
    return out


def write_csv(path, rows):
    cols = REQUIRED + ["volume", "contract_id", "time_evidence", "claim_type", "market_id",
                       "raw_prob"]
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(cols)
        for r in rows:
            out = r.outcome if r.status == "resolved" else ("void" if r.status == "void" else "")
            w.writerow([r.event_id, r.source, f"{r.forecast_prob:.6f}",
                        r.forecast_time.isoformat().replace("+00:00", "Z"),
                        r.event_start.isoformat().replace("+00:00", "Z"),
                        out, "" if r.volume is None else r.volume, r.contract_id,
                        r.time_evidence, r.claim_type, r.market_id,
                        "" if r.raw_prob is None else f"{r.raw_prob:.6f}"])
