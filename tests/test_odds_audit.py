import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from odds_audit import metrics as M
from datetime import datetime, timezone
from odds_audit.checks import RegistryRequired, RetrospectiveRefused, apply_plan, audit
from odds_audit.data import Row, load_csv, load_csv_full, load_registry, write_csv
from odds_audit.power import power_table
from odds_audit.report import render
from odds_audit.synth import make_two_way
from odds_audit.odds import (american_to_prob, decimal_to_prob, fractional_to_prob,
                             overround, remove_vig)
from odds_audit.prereg import PreregMismatch, load_verified, make_prereg, write_prereg
from odds_audit.synth import make

PLAN = make_prereg(registered_at="2025-12-01T00:00:00Z")
FUTURE = datetime(2030, 1, 1, tzinfo=timezone.utc)
SMALL = make_prereg(registered_at="2025-12-01T00:00:00Z", min_n=20)


def run_cli(*args):
    return subprocess.run([sys.executable, "-m", "odds_audit.cli", *args], cwd=ROOT,
                          capture_output=True, text=True)


class TestOdds(unittest.TestCase):
    def test_american(self):
        self.assertAlmostEqual(american_to_prob(150), 0.4)
        self.assertAlmostEqual(american_to_prob(-200), 2 / 3)
        with self.assertRaises(ValueError):
            american_to_prob(50)

    def test_decimal_fractional(self):
        self.assertAlmostEqual(decimal_to_prob(2.5), 0.4)
        self.assertAlmostEqual(fractional_to_prob("5/2"), 2 / 7)
        self.assertAlmostEqual(fractional_to_prob("evens"), 0.5)

    def test_vig(self):
        probs = [american_to_prob(-110), american_to_prob(-110)]
        self.assertAlmostEqual(overround(probs), 0.0476, places=3)
        for m in ("proportional", "power"):
            fair = remove_vig(probs, m)
            self.assertAlmostEqual(sum(fair), 1.0)
            self.assertAlmostEqual(fair[0], 0.5)
        fav, dog = remove_vig([american_to_prob(-300), american_to_prob(240)], "power")
        pfav, pdog = remove_vig([american_to_prob(-300), american_to_prob(240)], "proportional")
        self.assertLess(dog, pdog)  # power shrinks the longshot more


class TestMetrics(unittest.TestCase):
    def test_wilson(self):
        lo, hi = M.wilson(50, 100)
        self.assertAlmostEqual(lo, 0.4038, places=3)
        self.assertAlmostEqual(hi, 0.5962, places=3)

    def test_brier_logloss(self):
        self.assertAlmostEqual(M.brier([1, 0], [1, 0]), 0.0)
        self.assertAlmostEqual(M.brier([0.5, 0.5], [1, 0]), 0.25)
        self.assertLess(M.log_loss([0.9], [1]), M.log_loss([0.6], [1]))

    def test_ess_drops_with_duplicates(self):
        rows, _ = make(n_events=400, contracts_per_event=4, seed=3)
        sel, _ = apply_plan(rows, PLAN)
        r = audit(rows, PLAN)["sources"]["synth"]
        self.assertEqual(r["n"], 1600)
        self.assertLess(r["effective_n"], 600)  # four copies of one bet ~ one bet
        rows1, _ = make(n_events=400, contracts_per_event=1, seed=3)
        r1 = audit(rows1, PLAN)["sources"]["synth"]
        self.assertGreater(r1["effective_n"], 390)


class TestPrereg(unittest.TestCase):
    def test_hash_and_refusal(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "plan.json")
            sha = write_prereg(p, PLAN)
            plan, got = load_verified(p, sha)
            self.assertEqual(got, sha)
            with open(p, "a") as fh:
                fh.write(" ")
            with self.assertRaises(PreregMismatch):
                load_verified(p, sha)
            with self.assertRaises(PreregMismatch):
                load_verified(p, "")

    def test_cli_refuses_tampered_plan(self):
        with tempfile.TemporaryDirectory() as d:
            plan, data = os.path.join(d, "plan.json"), os.path.join(d, "data.csv")
            rows, _ = make(n_events=50, t0=FUTURE)
            write_csv(data, rows)
            r = run_cli("prereg", "--out", plan)
            self.assertEqual(r.returncode, 0, r.stderr)
            sha = r.stdout.strip()
            ok = run_cli("score", "--data", data, "--prereg", plan, "--sha", sha)
            self.assertEqual(ok.returncode, 0, ok.stderr)
            self.assertIn("snapshots scored", ok.stdout)
            with open(plan) as fh:
                j = json.load(fh)
            j["bins"] = [0, 0.5, 1]
            with open(plan, "w") as fh:
                json.dump(j, fh)
            bad = run_cli("score", "--data", data, "--prereg", plan, "--sha", sha)
            self.assertEqual(bad.returncode, 2)
            self.assertIn("REFUSED", bad.stderr)


class TestLeakage(unittest.TestCase):
    def test_leaky_dataset_caught(self):
        rows, _ = make(n_events=1000, leaky_frac=0.3, seed=11)
        n_leaky = sum(1 for r in rows if r.forecast_time >= r.event_start)
        self.assertGreater(n_leaky, 200)
        rep = audit(rows, PLAN)
        self.assertEqual(rep["counts"]["leakage_excluded"], n_leaky)
        # Naive scoring that keeps the latest row per contract looks far too good:
        latest = {}
        for r in rows:
            k = (r.event_id, r.contract_id)
            if k not in latest or r.forecast_time > latest[k].forecast_time:
                latest[k] = r
        naive = M.brier([r.forecast_prob for r in latest.values()],
                        [r.outcome for r in latest.values()])
        honest = rep["sources"]["synth"]["brier"]
        self.assertLess(naive, honest - 0.03)

    def test_lead_window_snapshot(self):
        rows, _ = make(n_events=10)
        sel, c = apply_plan(rows, PLAN)
        self.assertEqual(c["inside_lead_window_excluded"], 10)
        for r in sel:
            self.assertGreaterEqual(r.event_start - r.forecast_time, timedelta(minutes=60))

    def test_retrospective_refused_without_flag(self):
        rows, _ = make(n_events=10)
        plan = make_prereg(registered_at="2027-01-01T00:00:00Z")
        with self.assertRaises(RetrospectiveRefused):
            audit(rows, plan)
        rep = audit(rows, plan, allow_retrospective=True)
        self.assertEqual(rep["counts"]["events_started_before_registration"], 10)
        self.assertTrue(rep["counts"]["retrospective"])
        self.assertEqual(rep["counts"]["registered_at"], "2027-01-01T00:00:00Z")
        self.assertEqual(rep["counts"]["earliest_event_start"], "2026-01-01T00:00:00Z")


class TestCalibration(unittest.TestCase):
    def test_well_calibrated_passes(self):
        rows, _ = make(n_events=5000, seed=21)
        r = audit(rows, PLAN)["sources"]["synth"]
        self.assertLessEqual(r["bins_outside_interval"], 1)
        lo, hi = r["favourite_longshot"]["slope_ci"]
        self.assertTrue(lo <= 1 <= hi, (lo, hi))
        self.assertLess(r["ece"], 0.03)
        self.assertLess(r["brier"], r["brier_climatology"])

    def test_longshot_bias_detected(self):
        rows, _ = make(n_events=5000, seed=22, slope=1.6)
        fl = audit(rows, PLAN)["sources"]["synth"]["favourite_longshot"]
        self.assertGreater(fl["slope_ci"][0], 1)
        self.assertIn("favourite-longshot", fl["verdict"])
        self.assertGreater(fl["longshots_p_lt_0.2"]["mean_forecast"],
                           fl["longshots_p_lt_0.2"]["observed"])

    def test_overconfidence_detected(self):
        rows, _ = make(n_events=5000, seed=23, slope=0.6)
        fl = audit(rows, PLAN)["sources"]["synth"]["favourite_longshot"]
        self.assertLess(fl["slope_ci"][1], 1)

    def test_liquidity_split(self):
        rows, _ = make(n_events=600, seed=24)
        liq = audit(rows, PLAN)["sources"]["synth"]["liquidity"]
        self.assertEqual(sum(liq[k]["n"] for k in ("low", "mid", "high")), 600)


class TestPairedAndModels(unittest.TestCase):
    def test_paired_and_model_source(self):
        good, _ = make(n_events=3000, seed=31, source="market:A")
        outcomes = [good[2 * i].outcome for i in range(3000)]
        model, _ = make(n_events=3000, seed=31, source="model:toy-ai", noise=0.15,
                        outcomes=outcomes)
        plan = make_prereg(compare=["market:A", "model:toy-ai"], registered_at="2025-12-01T00:00:00Z")
        rep = audit(good + model, plan)
        self.assertIn("model:toy-ai", rep["sources"])
        p = rep["paired"]
        self.assertEqual(p["pairs"], 3000)
        self.assertEqual(p["verdict"], "market:A better on shared events")


class TestGeneralClaims(unittest.TestCase):
    def test_aliases_and_labels(self):
        csv_text = ("claim_id,who,confidence,label,stated_at,known_at,outcome\n"
                    "fix-1,model:x,0.85,,2026-12-01T10:00:00Z,2026-12-01T12:00:00Z,1\n"
                    "reply-1,agent:y,,inferred,2026-12-01T09:00:00Z,2026-12-01T13:00:00Z,0\n"
                    "late-1,agent:y,,verified,2026-12-01T14:00:00Z,2026-12-01T13:00:00Z,1\n"
                    "open-1,agent:y,0.6,,2026-12-01T09:00:00Z,2026-12-02T13:00:00Z,\n")
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "claims.csv")
            with open(path, "w") as fh:
                fh.write(csv_text)
            rows, w = load_csv(path, {"verified": 0.95, "inferred": 0.6})
            self.assertEqual(len(rows), 3)
            self.assertEqual(w["unresolved_dropped"], 1)
            self.assertEqual(w["confidence_from_label"], 2)
            self.assertAlmostEqual(rows[1].forecast_prob, 0.6)
            rep = audit(rows, PLAN)
            self.assertEqual(rep["counts"]["leakage_excluded"], 1)
            with self.assertRaises(ValueError):
                load_csv(path, {})


if __name__ == "__main__":
    unittest.main()
