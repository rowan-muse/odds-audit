"""Command line: odds-audit prereg | score | convert | power"""
import argparse
import json
import os
import sys
import tempfile

from . import __version__
from .checks import RegistryRequired, RetrospectiveRefused, audit
from .data import load_csv_full, load_registry
from .odds import overround, remove_vig, to_prob
from .prereg import PreregMismatch, load_verified, make_prereg, write_prereg
from .report import render


def _kv(s, cast=float, flag="option"):
    """Parse k=v,k=v. Malformed input raises ValueError with a readable message."""
    if not s:
        return None
    out = {}
    for x in s.split(","):
        x = x.strip()
        if not x:
            continue
        k, sep, v = x.partition("=")
        if not sep or not k.strip() or not v.strip():
            raise ValueError(f"{flag}: expected key=value pairs, got {x!r}")
        try:
            out[k.strip()] = cast(v.strip())
        except ValueError:
            raise ValueError(f"{flag}: bad value for {k.strip()!r}: {v.strip()!r}") from None
    return out


def _list(s):
    """Comma-separated list, spaces stripped, empties dropped ("a, b," -> ["a", "b"])."""
    if not s:
        return None
    out = [x.strip() for x in s.split(",") if x.strip()]
    return out or None


def _sizes(s):
    try:
        out = tuple(int(x) for x in _list(s) or [])
    except ValueError:
        raise ValueError(f"--sizes: expected positive whole numbers, got {s!r}") from None
    if not out or any(n <= 0 for n in out):
        raise ValueError(f"--sizes: expected positive whole numbers, got {s!r}")
    return out


def _write_json_atomic(path, obj):
    """Write to a temp file in the same folder, then rename: no half-written reports."""
    d = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(prefix=".odds-audit-", suffix=".json.tmp", dir=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, indent=2, default=str)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def main(argv=None):
    ap = argparse.ArgumentParser(prog="odds-audit", description="Eval hygiene for odds and forecasts.")
    ap.add_argument("--version", action="version", version=__version__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("prereg", help="write a sealed analysis plan and print its SHA-256")
    p.add_argument("--out", required=True)
    p.add_argument("--bins", type=int, default=10)
    p.add_argument("--min-lead-minutes", type=int, default=60)
    p.add_argument("--lead-by-type", help="per claim_type lead minutes, e.g. game=60,reply=0")
    p.add_argument("--sources", help="comma-separated list to include (default: all)")
    p.add_argument("--min-volume", type=float)
    p.add_argument("--start-from")
    p.add_argument("--start-to")
    p.add_argument("--compare", nargs=2, metavar=("SOURCE_A", "SOURCE_B"))
    p.add_argument("--paired-max-gap", type=int, default=60,
                   help="max minutes between the two sources' snapshots in a pair")
    p.add_argument("--note", default="")
    p.add_argument("--label-map", help="word confidences, e.g. verified=0.95,inferred=0.6")
    p.add_argument("--min-n", type=int, default=100,
                   help="below this effective n per source, no calibration verdict")
    p.add_argument("--reference-price", help="which price counts, e.g. 'last trade', 'mid'")
    p.add_argument("--resolver", help="who decides outcomes")
    p.add_argument("--author", help="who wrote this plan")
    p.add_argument("--sealed-by", help="comma-separated reviewers who sealed the plan")
    p.add_argument("--mode", default="standard", choices=["standard", "observer"])
    p.add_argument("--require-time-evidence", action="store_true")
    p.add_argument("--registry-required", action="store_true")

    s = sub.add_parser("score", help="score a CSV under a verified plan")
    s.add_argument("--data", required=True)
    s.add_argument("--prereg", required=True)
    s.add_argument("--sha", required=True, help="the SHA-256 you recorded when registering")
    s.add_argument("--registry", help="append-only claim registry CSV (selective-logging check)")
    s.add_argument("--retrospective", action="store_true",
                   help="allow scoring claims that could be known before the plan was registered")
    s.add_argument("--json", help="also write the full report as JSON here")

    c = sub.add_parser("convert", help="odds to implied probability, with margin removal")
    c.add_argument("--style", required=True, choices=["american", "decimal", "fractional", "prob"])
    c.add_argument("--method", default="proportional", choices=["proportional", "power"])
    c.add_argument("odds", nargs="+", help="one value per outcome of the same market")

    w = sub.add_parser("power", help="simulated false-alarm rate and power by sample size")
    w.add_argument("--sizes", default="30,100,300")
    w.add_argument("--reps", type=int, default=200)
    w.add_argument("--slope", type=float, default=1.3)

    a = ap.parse_args(argv)
    if a.cmd == "prereg":
        try:
            label_map = _kv(a.label_map, float, "--label-map")
            lead_by_type = _kv(a.lead_by_type, int, "--lead-by-type")
        except ValueError as e:
            ap.error(str(e))
        plan = make_prereg(a.bins, a.min_lead_minutes,
                           _list(a.sources), a.min_volume,
                           a.start_from, a.start_to, list(a.compare) if a.compare else None, a.note,
                           label_map=label_map, min_n=a.min_n,
                           lead_minutes_by_type=lead_by_type,
                           reference_price=a.reference_price, resolver=a.resolver,
                           author=a.author,
                           sealed_by=_list(a.sealed_by),
                           mode=a.mode, require_time_evidence=a.require_time_evidence,
                           registry_required=a.registry_required,
                           paired_max_gap_minutes=a.paired_max_gap)
        sha = write_prereg(a.out, plan)
        print(sha)
        print(f"Plan written to {a.out}. Record this hash somewhere you can't quietly edit "
              "(a commit, a post) before you look at any outcomes.", file=sys.stderr)
        return 0
    if a.cmd == "score":
        try:
            plan, sha = load_verified(a.prereg, a.sha)
        except (PreregMismatch, ValueError) as e:
            print(f"REFUSED: {e}", file=sys.stderr)
            return 2
        try:
            rows, aside, warns = load_csv_full(a.data, plan.get("label_map"))
            registry = load_registry(a.registry) if a.registry else None
            rep = audit(rows, plan, aside=aside, registry=registry,
                        allow_retrospective=a.retrospective)
        except (RetrospectiveRefused, RegistryRequired, ValueError) as e:
            print(f"REFUSED: {e}", file=sys.stderr)
            return 2
        rep["load_warnings"] = warns
        sys.stdout.write(render(rep, sha))
        if warns:
            # stderr, so a report redirected to a file stays clean
            print(f"load warnings: {warns}", file=sys.stderr)
        if a.json:
            _write_json_atomic(a.json, rep)
        return 0
    if a.cmd == "convert":
        probs = [to_prob(o, a.style) for o in a.odds]
        print("implied: " + " ".join(f"{p:.4f}" for p in probs))
        if len(probs) >= 2:
            print(f"overround: {overround(probs):+.4f}")
            print(f"fair ({a.method}): " + " ".join(f"{p:.4f}" for p in remove_vig(probs, a.method)))
        return 0
    if a.cmd == "power":
        from .power import power_table, render_power
        try:
            sizes = _sizes(a.sizes)
        except ValueError as e:
            ap.error(str(e))
        sys.stdout.write(render_power(power_table(sizes, a.reps, a.slope)))
        return 0


if __name__ == "__main__":
    sys.exit(main())
