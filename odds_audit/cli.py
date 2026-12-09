"""Command line: odds-audit prereg | score | convert"""
import argparse
import json
import sys

from . import __version__
from .checks import audit
from .data import load_csv
from .odds import overround, remove_vig, to_prob
from .prereg import PreregMismatch, load_verified, make_prereg, write_prereg
from .report import render


def main(argv=None):
    ap = argparse.ArgumentParser(prog="odds-audit", description="Eval hygiene for odds and forecasts.")
    ap.add_argument("--version", action="version", version=__version__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("prereg", help="write a sealed analysis plan and print its SHA-256")
    p.add_argument("--out", required=True)
    p.add_argument("--bins", type=int, default=10)
    p.add_argument("--min-lead-minutes", type=int, default=60)
    p.add_argument("--sources", help="comma-separated list to include (default: all)")
    p.add_argument("--min-volume", type=float)
    p.add_argument("--start-from")
    p.add_argument("--start-to")
    p.add_argument("--compare", nargs=2, metavar=("SOURCE_A", "SOURCE_B"))
    p.add_argument("--note", default="")
    p.add_argument("--label-map", help="word confidences, e.g. verified=0.95,inferred=0.6")

    s = sub.add_parser("score", help="score a CSV under a verified plan")
    s.add_argument("--data", required=True)
    s.add_argument("--prereg", required=True)
    s.add_argument("--sha", required=True, help="the SHA-256 you recorded when registering")
    s.add_argument("--json", help="also write the full report as JSON here")

    c = sub.add_parser("convert", help="odds to implied probability, with margin removal")
    c.add_argument("--style", required=True, choices=["american", "decimal", "fractional", "prob"])
    c.add_argument("--method", default="proportional", choices=["proportional", "power"])
    c.add_argument("odds", nargs="+", help="one value per outcome of the same market")

    a = ap.parse_args(argv)
    if a.cmd == "prereg":
        plan = make_prereg(a.bins, a.min_lead_minutes,
                           a.sources.split(",") if a.sources else None, a.min_volume,
                           a.start_from, a.start_to, list(a.compare) if a.compare else None, a.note,
                           label_map={k: float(v) for k, v in (x.split("=") for x in
                                      a.label_map.split(","))} if a.label_map else None)
        sha = write_prereg(a.out, plan)
        print(sha)
        print(f"Plan written to {a.out}. Record this hash somewhere you can't quietly edit "
              "(a commit, a post) before you look at any outcomes.", file=sys.stderr)
        return 0
    if a.cmd == "score":
        try:
            plan, sha = load_verified(a.prereg, a.sha)
        except PreregMismatch as e:
            print(f"REFUSED: {e}", file=sys.stderr)
            return 2
        rows, warns = load_csv(a.data, plan.get("label_map"))
        rep = audit(rows, plan)
        rep["load_warnings"] = warns
        sys.stdout.write(render(rep, sha))
        if warns:
            print(f"load warnings: {warns}")
        if a.json:
            with open(a.json, "w") as fh:
                json.dump(rep, fh, indent=2, default=str)
        return 0
    if a.cmd == "convert":
        probs = [to_prob(o, a.style) for o in a.odds]
        print("implied: " + " ".join(f"{p:.4f}" for p in probs))
        if len(probs) >= 2:
            print(f"overround: {overround(probs):+.4f}")
            print(f"fair ({a.method}): " + " ".join(f"{p:.4f}" for p in remove_vig(probs, a.method)))
        return 0


if __name__ == "__main__":
    sys.exit(main())
