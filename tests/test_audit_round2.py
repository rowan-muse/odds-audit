"""Tests for fixes chosen after outside code audit round 2, plus the twin-run check."""
import contextlib
import io
import json
import os
import random
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from odds_audit import metrics as M  # noqa: E402
from odds_audit.checks import audit  # noqa: E402
from odds_audit.cli import main  # noqa: E402
from odds_audit.data import load_csv_full, load_registry, parse_time, write_csv  # noqa: E402
from odds_audit.prereg import (load_verified, make_prereg, sha256_bytes,  # noqa: E402
                               validate_plan, write_prereg)
from odds_audit.synth import make  # noqa: E402

REG = "2025-12-01T00:00:00Z"
HDR = "claim_id,who,confidence,stated_at,known_at,outcome\n"


def tmp(d, name, text):
    p = os.path.join(d, name)
    with open(p, "w") as fh:
        fh.write(text)
    return p


def run_cli(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(argv)
    return code, out.getvalue(), err.getvalue()


class TestTwinRun(unittest.TestCase):
    """Two identical runs, and a run on the same rows in another order, must give the
    same report. Any difference means hidden randomness or order dependence."""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        rows, _ = make(n_events=300, seed=3, slope=1.2, leaky_frac=0.05)
        ys = {}
        for r in rows:
            ys.setdefault(int(r.event_id[1:]), r.outcome)
        rows2, _ = make(n_events=300, seed=4, source="model:toy", slope=0.8,
                        outcomes=[ys[i] for i in range(300)])
        self.csv = os.path.join(self.d, "a.csv")
        write_csv(self.csv, rows + rows2)
        plan = make_prereg(registered_at=REG, compare=["synth", "model:toy"], min_n=50)
        self.pp = os.path.join(self.d, "p.json")
        self.sha = write_prereg(self.pp, plan)

    def _score(self, data):
        code, out, err = run_cli(["score", "--data", data, "--prereg", self.pp, "--sha",
                                  self.sha, "--retrospective"])
        self.assertEqual(code, 0, err)
        return out

    def test_twin_identical(self):
        self.assertEqual(self._score(self.csv), self._score(self.csv))

    def test_shuffled_rows_identical(self):
        lines = open(self.csv).read().splitlines()
        body = lines[1:]
        random.Random(11).shuffle(body)
        shuf = tmp(self.d, "s.csv", "\n".join([lines[0]] + body) + "\n")
        a, b = self._score(self.csv), self._score(shuf)
        # CSV line numbers of leaky rows naturally differ after a shuffle; all else must match
        strip = lambda t: [x for x in t.splitlines() if "first leaky CSV lines" not in x]
        self.assertEqual(strip(a), strip(b))


class TestPlanValidation(unittest.TestCase):
    def base(self):
        return json.loads(json.dumps(make_prereg(registered_at=REG)))

    def bad(self, **edit):
        p = self.base()
        for k, v in edit.items():
            if k == "lead":
                p["snapshot_rule"]["min_lead_minutes"] = v
            else:
                p[k] = v
        with self.assertRaises(ValueError):
            validate_plan(p)

    def test_negative_lead(self):
        self.bad(lead=-30)

    def test_negative_or_fractional_min_n(self):
        self.bad(min_n=-1)
        self.bad(min_n=2.5)

    def test_bad_gap_and_types(self):
        self.bad(paired_max_gap_minutes=None)
        self.bad(lead_minutes_by_type={"fix": -5})
        self.bad(label_map={"verified": 1.5})
        self.bad(mode="lenient")
        self.bad(compare=["a", "a"])

    def test_bins(self):
        self.bad(bins=[0, 0.6, 0.5, 1])
        self.bad(bins=[0.1, 0.5, 1])
        self.bad(bins=[0, 1])

    def test_naive_registered_at(self):
        self.bad(registered_at="2025-12-01T00:00:00")

    def test_hand_edited_plan_refused_at_load(self):
        d = tempfile.mkdtemp()
        p = self.base()
        p["min_n"] = -5
        b = (json.dumps(p, sort_keys=True, indent=2) + "\n").encode()
        path = os.path.join(d, "p.json")
        open(path, "wb").write(b)
        with self.assertRaises(ValueError):
            load_verified(path, sha256_bytes(b))

    def test_missing_snapshot_rule(self):
        p = self.base()
        del p["snapshot_rule"]
        with self.assertRaises(ValueError):
            validate_plan(p)


class TestData(unittest.TestCase):
    def test_mixed_offsets_normalised(self):
        a = parse_time("2026-01-01T00:00:00-05:00")
        b = parse_time("2026-01-01T05:00:00Z")
        self.assertEqual(a, b)
        self.assertEqual(a.isoformat(), b.isoformat())

    def test_bad_volume(self):
        d = tempfile.mkdtemp()
        for v in ("-3", "nan", "inf"):
            p = tmp(d, "v.csv", "event_id,source,forecast_prob,forecast_time,event_start,outcome,"
                    f"volume\ne1,s,0.5,2026-01-01T00:00:00Z,2026-01-02T00:00:00Z,1,{v}\n")
            with self.assertRaises(ValueError):
                load_csv_full(p)


class TestRegistry(unittest.TestCase):
    def test_mixed_keyed_unkeyed_rejected(self):
        d = tempfile.mkdtemp()
        p = tmp(d, "r.csv", "claim_id,who\nc1,a\nc2,\n")
        with self.assertRaises(ValueError):
            load_registry(p)

    def test_naive_issued_at_rejected(self):
        d = tempfile.mkdtemp()
        p = tmp(d, "r.csv", "claim_id,who,issued_at\nc1,a,2026-01-01T00:00:00\n")
        with self.assertRaises(ValueError):
            load_registry(p)

    def test_backdated_claim_caught_by_registry_time(self):
        d = tempfile.mkdtemp()
        data = tmp(d, "d.csv", HDR + "c1,a,0.8,2026-01-01T00:00:00Z,2026-01-03T00:00:00Z,1\n"
                                     "c2,a,0.7,2026-01-01T00:00:00Z,2026-01-03T00:00:00Z,1\n")
        # c2's registry line was written a day after the time the claim states
        reg = tmp(d, "r.csv", "claim_id,who,issued_at\nc1,a,2026-01-01T00:01:00Z\n"
                                "c2,a,2026-01-02T00:00:00Z\n")
        rows, aside, _ = load_csv_full(data)
        rep = audit(rows, make_prereg(registered_at=REG, min_n=0, min_lead_minutes=0),
                    aside=aside, registry=load_registry(reg))
        v = rep["registry"]["a"]
        self.assertEqual(v["registered_after_stated_n"], 1)
        self.assertEqual(v["registered_after_stated"], ["c2"])
        self.assertTrue(v["gaps"])
        self.assertIn("registry gaps", rep["sources"]["a"]["verdict"])

    def test_on_time_registry_no_gap(self):
        d = tempfile.mkdtemp()
        data = tmp(d, "d.csv", HDR + "c1,a,0.8,2026-01-01T00:00:00Z,2026-01-03T00:00:00Z,1\n")
        reg = tmp(d, "r.csv", "claim_id,who,issued_at\nc1,a,2026-01-01T00:03:00Z\n")
        rows, aside, _ = load_csv_full(data)
        rep = audit(rows, make_prereg(registered_at=REG, min_n=0, min_lead_minutes=0),
                    aside=aside, registry=load_registry(reg))
        self.assertFalse(rep["registry"]["a"]["gaps"])


class TestMetrics(unittest.TestCase):
    def test_bootstrap_order_free(self):
        vals = [random.Random(i).random() for i in range(60)]
        cl = [f"e{i % 20}" for i in range(60)]
        idx = list(range(60))
        random.Random(5).shuffle(idx)
        a = M.cluster_bootstrap_mean(vals, cl, reps=500)
        b = M.cluster_bootstrap_mean([vals[i] for i in idx], [cl[i] for i in idx], reps=500)
        self.assertAlmostEqual(a[0], b[0], places=12)
        self.assertAlmostEqual(a[1], b[1], places=12)

    def test_bootstrap_symmetric_tails_and_empty(self):
        self.assertEqual(M.cluster_bootstrap_mean([], []), (None, None))
        lo, hi = M.cluster_bootstrap_mean(list(range(40)), list(range(40)), reps=40)
        self.assertLessEqual(lo, hi)

    def test_separation_gives_no_slope(self):
        ps = [0.1] * 15 + [0.9] * 15
        ys = [0] * 15 + [1] * 15
        self.assertIsNone(M.logistic_calibration(ps, ys))

    def test_murphy_components_sum(self):
        rng = random.Random(2)
        ps = [rng.random() for _ in range(400)]
        ys = [int(rng.random() < p) for p in ps]
        m = M.murphy(ps, ys, [i / 10 for i in range(11)])
        total = m["reliability"] - m["resolution"] + m["uncertainty"] + m["within_bin"]
        self.assertAlmostEqual(total, M.brier(ps, ys), places=12)

    def test_pearson_constant_undefined(self):
        self.assertIsNone(M.pearson([0.5] * 10, [0.1 * i for i in range(10)]))


if __name__ == "__main__":
    unittest.main()
