"""Tests for the fixes chosen after outside audit round 1 (R1-R13)."""
import os
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from datetime import timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from odds_audit import metrics as M  # noqa: E402
from odds_audit.checks import RegistryRequired, audit  # noqa: E402
from odds_audit.data import load_csv_full, load_registry, write_csv  # noqa: E402
from odds_audit.power import power_table  # noqa: E402
from odds_audit.prereg import make_prereg, write_prereg  # noqa: E402
from odds_audit.report import render  # noqa: E402
from odds_audit.synth import make, make_two_way  # noqa: E402

REG = "2025-12-01T00:00:00Z"


def plan(**kw):
    kw.setdefault("registered_at", REG)
    return make_prereg(**kw)


def tmpcsv(d, name, text):
    p = os.path.join(d, name)
    with open(p, "w") as fh:
        fh.write(text)
    return p


HDR = "claim_id,who,confidence,stated_at,known_at,outcome\n"


class TestSchemaR10(unittest.TestCase):
    def test_percent_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            p = tmpcsv(d, "a.csv", HDR + "c1,agent:a,70,2026-12-01T10:00:00Z,2026-12-02T10:00:00Z,1\n")
            with self.assertRaisesRegex(ValueError, "percentage"):
                load_csv_full(p)
            p = tmpcsv(d, "b.csv", HDR + "c1,agent:a,0.70,2026-12-01T10:00:00Z,2026-12-02T10:00:00Z,1\n")
            rows, _, _ = load_csv_full(p)
            self.assertAlmostEqual(rows[0].forecast_prob, 0.70)

    def test_timezone_required(self):
        with tempfile.TemporaryDirectory() as d:
            p = tmpcsv(d, "a.csv", HDR + "c1,agent:a,0.7,2026-12-01T10:00:00,2026-12-02T10:00:00Z,1\n")
            with self.assertRaisesRegex(ValueError, "timezone"):
                load_csv_full(p)
            p = tmpcsv(d, "b.csv", HDR + "c1,agent:a,0.7,2026-12-01T10:00:00-05:00,2026-12-02T10:00:00Z,1\n")
            self.assertEqual(len(load_csv_full(p)[0]), 1)

    def test_duplicates_and_conflicts_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            line = "c1,agent:a,0.7,2026-12-01T10:00:00Z,2026-12-02T10:00:00Z,1\n"
            with self.assertRaisesRegex(ValueError, "duplicate"):
                load_csv_full(tmpcsv(d, "a.csv", HDR + line + line))
            conflict = HDR + line + "c1,agent:b,0.6,2026-12-01T10:00:00Z,2026-12-02T10:00:00Z,0\n"
            with self.assertRaisesRegex(ValueError, "conflicts"):
                load_csv_full(tmpcsv(d, "b.csv", conflict))
            with self.assertRaisesRegex(ValueError, "duplicate"):
                load_registry(tmpcsv(d, "r.csv", "claim_id,who\nc1,agent:a\nc1,agent:a\n"))


class TestRegistryR1(unittest.TestCase):
    def _claims(self):
        rows, _ = make(n_events=400, seed=41, source="agent:a", with_volume=False)
        return [r for r in rows if r.forecast_time == r.event_start - timedelta(hours=3)]

    def test_selective_logger_caught(self):
        rows = self._claims()
        registry = [{"event_id": r.event_id, "source": r.source, "issued_at": "", "evidence": ""}
                    for r in rows]
        # the logger quietly leaves out 40% of the claims it got wrong
        kept = [r for i, r in enumerate(rows)
                if not ((r.forecast_prob >= 0.5) != bool(r.outcome) and i % 5 < 2)]
        self.assertLess(len(kept), len(rows))
        naive = audit(kept, plan(min_n=50))["sources"]["agent:a"]
        honest = audit(rows, plan(min_n=50))["sources"]["agent:a"]
        self.assertLess(naive["brier"], honest["brier"])        # selective logging flatters
        rep = audit(kept, plan(min_n=50), registry=registry)
        reg = rep["registry"]["agent:a"]
        self.assertEqual(reg["missing_n"], len(rows) - len(kept))
        self.assertTrue(reg["gaps"])
        self.assertIn("registry gaps", rep["sources"]["agent:a"]["verdict"])
        full = audit(rows, plan(min_n=50), registry=registry)
        self.assertFalse(full["registry"]["agent:a"]["gaps"])
        self.assertNotIn("registry gaps", full["sources"]["agent:a"]["verdict"])

    def test_unregistered_claim_is_a_gap(self):
        rows = self._claims()
        registry = [{"event_id": r.event_id, "source": r.source, "issued_at": "", "evidence": ""}
                    for r in rows[1:]]
        rep = audit(rows, plan(min_n=50), registry=registry)
        self.assertEqual(rep["registry"]["agent:a"]["unregistered_n"], 1)
        self.assertTrue(rep["registry"]["agent:a"]["gaps"])

    def test_registry_required_by_plan(self):
        with self.assertRaises(RegistryRequired):
            audit(self._claims(), plan(registry_required=True))


class TestTimeEvidenceR2(unittest.TestCase):
    def test_counts_and_required(self):
        a, _ = make(n_events=100, seed=51, source="agent:a", time_evidence="commit:abc123")
        b, _ = make(n_events=100, seed=52, source="agent:b", time_evidence="none")
        rep = audit(a + b, plan(min_n=20))
        self.assertEqual(rep["counts"]["time_evidence"], {"with": 100, "without": 100})
        rep2 = audit(a + b, plan(min_n=20, require_time_evidence=True))
        self.assertEqual(rep2["counts"]["unverified_time_excluded"], 100)
        self.assertNotIn("agent:b", rep2["sources"])

    def test_backdating_not_catchable_without_evidence(self):
        # A claim written AFTER the answer was known but stamped earlier looks legal.
        # The tool cannot see this; it can only mark the row as lacking outside evidence.
        rows, _ = make(n_events=30, seed=53, source="agent:x", time_evidence="none")
        backdated = [replace(r, forecast_prob=0.99 if r.outcome else 0.01) for r in rows]
        rep = audit(backdated, plan(min_n=10))
        self.assertEqual(rep["counts"]["leakage_excluded"], 0)
        self.assertEqual(rep["counts"]["time_evidence"]["with"], 0)


class TestHedgingR4(unittest.TestCase):
    def test_known_answer_murphy(self):
        edges = plan()["bins"]
        m = M.murphy([0.2, 0.8, 0.8, 0.2], [0, 1, 0, 0], edges)
        self.assertAlmostEqual(M.brier([0.2, 0.8, 0.8, 0.2], [0, 1, 0, 0]), 0.19)
        self.assertAlmostEqual(m["reliability"], 0.065)
        self.assertAlmostEqual(m["resolution"], 0.0625)
        self.assertAlmostEqual(m["uncertainty"], 0.1875)
        self.assertAlmostEqual(m["within_bin"], 0.0, places=12)

    def test_hedger_flagged_low_resolution(self):
        rows, _ = make(n_events=3000, seed=61, hedge=True, with_volume=False)
        r = audit(rows, plan())["sources"]["synth"]
        self.assertIn("LOW RESOLUTION", r["verdict"])
        self.assertLess(r["murphy"]["resolution_share"], 0.05)
        self.assertGreater(r["spread"]["share_0.4_to_0.6"], 0.95)
        for seed in (6, 63, 64):      # the slope of near-constant forecasts is noise, not a verdict
            h, _ = make(n_events=1500, seed=seed, hedge=True, with_volume=False)
            self.assertIn("LOW RESOLUTION", audit(h, plan())["sources"]["synth"]["verdict"])
        good, _ = make(n_events=3000, seed=62, with_volume=False)
        g = audit(good, plan())["sources"]["synth"]
        self.assertEqual(g["verdict"], "no detectable miscalibration")
        self.assertGreater(g["murphy"]["brier_skill_score"], 0.2)


class TestSmallSampleR5(unittest.TestCase):
    def test_min_n_gate(self):
        rows, _ = make(n_events=50, seed=71, slope=2.0)
        r = audit(rows, plan())["sources"]["synth"]
        self.assertTrue(r["gated"])
        self.assertNotIn("calibration", r)
        self.assertNotIn("favourite_longshot", r)
        self.assertIn("insufficient sample", r["verdict"])
        self.assertIn("brier", r)
        self.assertIn("insufficient sample", render(audit(rows, plan()), "x" * 64))

    def test_false_alarm_rate_and_power(self):
        cal = power_table(sizes=(300,), reps=60, slope=1.0, seed=5)[0]
        self.assertLessEqual(cal["false_alarm_rate"], 0.15)
        dist = power_table(sizes=(300,), reps=30, slope=1.8, seed=6)[0]
        self.assertGreaterEqual(dist["power_at_slope_1.8"], 0.6)


class TestPlanFieldsR6(unittest.TestCase):
    def test_per_type_lead_time(self):
        rows, _ = make(n_events=40, seed=81, with_volume=False)
        typed = [replace(r, claim_type="reply") for r in rows]
        base = audit(typed, plan(min_n=10))
        self.assertEqual(base["counts"]["inside_lead_window_excluded"], 40)
        p = plan(min_n=10, lead_minutes_by_type={"reply": 10})
        self.assertEqual(audit(typed, p)["counts"]["inside_lead_window_excluded"], 0)

    def test_plan_records_resolver_and_reference(self):
        p = plan(resolver="agent:judge", reference_price="last trade",
                 label_map={"verified": 0.95})
        self.assertEqual(p["resolver"], "agent:judge")
        with self.assertRaises(ValueError):
            plan(label_map={"verified": 95})


class TestDevigR7(unittest.TestCase):
    def test_devig_sensitivity_reported(self):
        rows = make_two_way(n_events=2000, seed=91, margin=0.03, longshot_margin=0.06)
        r = audit(rows, plan())["sources"]["book:synthetic"]
        dv = r["devig_sensitivity"]
        self.assertEqual(dv["markets"], 2000)
        for k in ("raw", "proportional", "power"):
            self.assertIn("slope", dv[k])
        self.assertNotAlmostEqual(dv["proportional"]["slope"], dv["power"]["slope"], places=2)
        self.assertIn("de-vig sensitivity", render(audit(rows, plan()), "x" * 64))


class TestVoidsR8(unittest.TestCase):
    def test_push_and_unresolved_set_aside(self):
        text = HDR + "".join(
            f"c{i},agent:a,0.8,2026-12-01T10:00:00Z,2026-12-02T10:00:00Z,{o}\n"
            for i, o in enumerate(["1", "0", "push", "", "void", "1"]))
        with tempfile.TemporaryDirectory() as d:
            rows, aside, w = load_csv_full(tmpcsv(d, "a.csv", text))
        self.assertEqual(len(rows), 3)
        self.assertEqual(w["void_set_aside"], 2)
        self.assertEqual(w["unresolved_set_aside"], 1)
        ds = audit(rows, plan(min_n=1), aside=aside)["drop_sensitivity"]["agent:a"]
        self.assertEqual((ds["void"], ds["unresolved"]), (2, 1))
        self.assertGreater(ds["brier_if_all_0"], ds["brier_if_all_1"])


class TestPairedGapR9(unittest.TestCase):
    def test_time_gap_excluded(self):
        a, _ = make(n_events=200, seed=101, source="market:A", with_volume=False)
        outs = [r.outcome for r in a[0::2]]
        b, _ = make(n_events=200, seed=101, source="model:B", noise=0.1, outcomes=outs,
                    with_volume=False)
        b = [replace(r, forecast_time=r.event_start - timedelta(minutes=65)) for r in b[0::2]]
        p = plan(min_n=10, compare=["market:A", "model:B"])
        pr = audit(a + b, p)["paired"]
        self.assertEqual(pr["pairs"], 0)
        self.assertEqual(pr["time_gap_excluded"], 200)
        p2 = plan(min_n=10, compare=["market:A", "model:B"], paired_max_gap_minutes=180)
        pr2 = audit(a + b, p2)["paired"]
        self.assertEqual(pr2["pairs"], 200)
        self.assertEqual(round(pr2["time_gap_minutes"]["max"]), 115)


class TestCrossSourceR11(unittest.TestCase):
    def test_shared_mistakes_visible(self):
        base, _ = make(n_events=500, seed=111, source="agent:a", noise=0.15, with_volume=False)
        base = base[0::2]
        outs = [r.outcome for r in base]
        twin = [replace(r, source="agent:b") for r in base]              # same mistakes
        other, _ = make(n_events=500, seed=999, source="agent:c", noise=0.15, outcomes=outs,
                        with_volume=False)
        cs = {tuple(x["sources"]): x for x in audit(base + twin + other[0::2],
                                                       plan(min_n=10))["cross_source"]}
        self.assertGreater(cs[("agent:a", "agent:b")]["error_correlation"], 0.99)
        self.assertEqual(cs[("agent:a", "agent:b")]["both_wrong_share_of_misses"], 1.0)
        self.assertLess(cs[("agent:a", "agent:c")]["both_wrong_share_of_misses"], 0.9)
        # unrelated forecasters must not look correlated just because they share outcomes
        self.assertLess(abs(cs[("agent:a", "agent:c")]["error_correlation"]), 0.2)


class TestGovernanceR13(unittest.TestCase):
    def test_observer_warnings(self):
        rows, _ = make(n_events=30, seed=121, source="agent:rowan", with_volume=False)
        bad = plan(min_n=10, mode="observer", author="agent:rowan", sealed_by=["agent:rowan"],
                   resolver="agent:rowan")
        w = audit(rows, bad)["governance"]["warnings"]
        txt = " | ".join(w)
        self.assertIn("also scored", txt)
        self.assertIn("not sealed by anyone other than its author", txt)
        self.assertIn("resolver", txt)
        self.assertIn("registry", txt)
        good = plan(min_n=10, mode="observer", author="agent:rowan",
                    sealed_by=["agent:machine", "agent:wren"], resolver="human:referee",
                    require_time_evidence=False, registry_required=True)
        reg = [{"event_id": r.event_id, "source": r.source, "issued_at": "", "evidence": ""}
               for r in rows]
        w2 = audit(rows, good, registry=reg)["governance"]["warnings"]
        self.assertFalse(any("sealed" in x or "resolver" in x or "registry" in x for x in w2))
        self.assertTrue(any("also scored" in x for x in w2))      # still recorded


class TestCliRound1(unittest.TestCase):
    def test_cli_retrospective_and_registry(self):
        with tempfile.TemporaryDirectory() as d:
            data, pl = os.path.join(d, "d.csv"), os.path.join(d, "p.json")
            rows, _ = make(n_events=30, seed=131)
            write_csv(data, rows)
            sha = write_prereg(pl, make_prereg(min_n=10))      # registered now, events in 2026-01
            run = lambda *a: subprocess.run([sys.executable, "-m", "odds_audit.cli", *a],
                                            cwd=ROOT, capture_output=True, text=True)
            r = run("score", "--data", data, "--prereg", pl, "--sha", sha)
            self.assertEqual(r.returncode, 2)
            self.assertIn("retrospective", r.stderr)
            r = run("score", "--data", data, "--prereg", pl, "--sha", sha, "--retrospective")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("RETROSPECTIVE", r.stdout)
            r = run("power", "--sizes", "30", "--reps", "5")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("false alarms", r.stdout)


if __name__ == "__main__":
    unittest.main()
