"""Tests for fixes chosen after outside code audit round 3 (Claude Opus 5.5, Kimi K3)."""
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from odds_audit import metrics as M  # noqa: E402
from odds_audit import checks as C  # noqa: E402
from odds_audit.data import Row  # noqa: E402

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)


def row(ev, src, p, y, *, mins=0, contract="", vol=None, market="", raw=None, status="resolved"):
    kw = dict(event_id=ev, source=src, forecast_prob=p, forecast_time=T0 + timedelta(minutes=mins),
              event_start=T0 + timedelta(days=1), outcome=y, volume=vol, contract_id=contract)
    if "market_id" in Row.__dataclass_fields__:
        kw["market_id"] = market
    if "raw_prob" in Row.__dataclass_fields__:
        kw["raw_prob"] = raw
    if "status" in Row.__dataclass_fields__:
        kw["status"] = status
    return Row(**kw)


class TestMetricsInputs(unittest.TestCase):
    def test_length_mismatch_and_empty_rejected(self):
        for f in (M.brier, M.log_loss):
            with self.assertRaises(ValueError):
                f([0.9, 0.9], [1])
            with self.assertRaises(ValueError):
                f([], [])
        with self.assertRaises(ValueError):
            M.calibration_table([], [], [0, 0.5, 1])
        with self.assertRaises(ValueError):
            M.murphy([0.2], [], [0, 0.5, 1])

    def test_constant_series_correlation_is_none_not_rounding_noise(self):
        # before: -6.45e-17 from float rounding
        self.assertIsNone(M.pearson([0.1] * 3, [0.2, 0.5, 0.9]))
        self.assertIsNone(M.within_outcome_correlation(
            [0.1] * 6, [0.2, 0.3, 0.4, 0.5, 0.6, 0.7], [0, 0, 0, 1, 1, 1]))
        self.assertAlmostEqual(M.pearson([1, 2, 3], [2, 4, 6]), 1.0)


class TestSingleCluster(unittest.TestCase):
    def test_one_cluster_gives_no_interval_and_ess_one(self):
        vals = [0.1, 0.2, 0.3] * 50
        self.assertEqual(M.cluster_bootstrap_mean(vals, ["A"] * 150, reps=200), (None, None))
        ess, k = M.clustered_ess(vals, ["A"] * 150)   # before: 150.0
        self.assertEqual((ess, k), (1.0, 1))

    def test_one_event_source_is_gated(self):
        rows = [row("E1", "s", 0.1 + 0.8 * (i % 2), i % 2, contract=f"c{i}") for i in range(60)]
        r = C.score_source(rows, [0, 0.2, 0.4, 0.6, 0.8, 1.0], min_n=30)
        self.assertTrue(r["gated"])
        self.assertEqual(r["brier_ci95"], [None, None])


class TestPaired(unittest.TestCase):
    def _rows(self, n_events, lead_b=0):
        out = []
        for i in range(n_events):
            y = i % 2
            out.append(row(f"E{i}", "a", 0.9 if y else 0.1, y))
            out.append(row(f"E{i}", "b", 0.6 if y else 0.4, y, mins=lead_b))
        return out

    def test_too_few_events_no_verdict(self):
        p = C.paired(self._rows(3), "a", "b")
        self.assertIn("too few shared events", p["verdict"])
        p = C.paired(self._rows(12), "a", "b")
        self.assertEqual(p["verdict"], "a better on shared events")

    def test_signed_gap_and_true_median(self):
        rows = self._rows(12, lead_b=30)
        p = C.paired(rows, "a", "b")
        self.assertAlmostEqual(p["time_gap_minutes"]["mean_signed_a_minus_b"], -30)
        rows = [row("E1", "a", .6, 1), row("E1", "b", .6, 1, mins=10),
                row("E2", "a", .6, 1), row("E2", "b", .6, 1, mins=20)]
        self.assertEqual(C.paired(rows, "a", "b")["time_gap_minutes"]["median"], 15)


class TestCrossSource(unittest.TestCase):
    def test_half_is_no_call_and_mismatches_dropped(self):
        rows = []
        for i in range(12):
            rows.append(row(f"E{i}", "a", 0.5, 0))
            rows.append(row(f"E{i}", "b", 0.9, 0))
        x = C.cross_source(rows)[0]
        self.assertEqual(x["both_wrong_share_of_misses"], 0.0)   # a never 'misses' at 0.5
        rows.append(row("E99", "a", 0.7, 1))
        rows.append(row("E99", "b", 0.7, 0))                    # outcomes disagree
        self.assertEqual(C.cross_source(rows)[0]["shared"], 12)


class TestLiquidityAndDropBounds(unittest.TestCase):
    def test_tied_volumes_skip_split(self):
        rows = [row(f"E{i}", "s", 0.3, i % 2, vol=100.0) for i in range(40)]
        liq = C.liquidity_split(rows, [0, 0.5, 1])
        self.assertIn("too tied", liq["note"])

    def test_drop_bounds_contain_scenarios(self):
        if "status" not in Row.__dataclass_fields__:
            self.skipTest("Row has no status field")
        sel = [row("E1", "s", 0.7, 1)]
        aside = [row("E2", "s", 0.9, None, status="unresolved"),
                 row("E3", "s", 0.1, None, status="unresolved")]
        v = C.drop_sensitivity(sel, aside)["s"]
        for k in ("brier_if_all_0", "brier_if_all_1"):
            self.assertLessEqual(v["brier_best_case"], v[k])
            self.assertGreaterEqual(v["brier_worst_case"], v[k])
        # the worst case is worse than both simple scenarios here
        self.assertGreater(v["brier_worst_case"], max(v["brier_if_all_0"], v["brier_if_all_1"]))


class TestDevig(unittest.TestCase):
    def test_groups_without_exactly_one_winner_skipped_and_robust_needs_all(self):
        if "market_id" not in Row.__dataclass_fields__:
            self.skipTest("Row has no market_id")
        rows = []
        for i in range(40):
            fav = 0.55 + 0.4 * ((i * 7) % 10) / 10
            y = 1 if (i * 3) % 4 else 0
            rows.append(row(f"E{i}", "s", fav, y, contract="h", market=f"M{i}", raw=fav + 0.03))
            rows.append(row(f"E{i}", "s", 1 - fav, 1 - y, contract="a", market=f"M{i}",
                            raw=1 - fav + 0.03))
        rows.append(row("EX", "s", 0.6, 1, contract="h", market="MX", raw=0.63))
        rows.append(row("EX", "s", 0.4, 1, contract="a", market="MX", raw=0.43))  # two winners
        dv = C.devig_sensitivity(rows)
        self.assertEqual(dv["markets"], 40)
        self.assertEqual(dv["markets_skipped"], 1)
        if len(dv["slope_verdicts"]) < 3:
            self.assertFalse(dv["robust"])


class TestKimiItems(unittest.TestCase):
    def test_failed_fit_says_not_estimable(self):
        out = C.longshot([0.7] * 50, [1, 0] * 25, None)
        self.assertIn("not estimable", out["verdict"])

    def test_empty_source_list_rejected(self):
        from odds_audit.prereg import make_prereg
        with self.assertRaises(ValueError):
            make_prereg(sources=[])


class TestPreregHardening(unittest.TestCase):
    def setUp(self):
        from odds_audit.prereg import make_prereg, validate_plan
        self.mk, self.val = make_prereg, validate_plan

    def bad(self, **edit):
        import copy
        plan = copy.deepcopy(self.mk())
        for k, v in edit.items():
            if "." in k:
                a, b = k.split(".")
                plan[a][b] = v
            else:
                plan[k] = v
        with self.assertRaises(ValueError):
            self.val(plan)

    def test_non_finite_and_bool_values_rejected(self):
        self.bad(bins=[0, float("nan"), 1])
        self.bad(bins=[False, 0.5, True])
        self.bad(min_n=float("inf"))
        self.bad(**{"snapshot_rule.min_lead_minutes": float("inf")})

    def test_flags_must_be_bool_and_maps_must_be_dicts(self):
        self.bad(registry_required="false")
        self.bad(label_map=[0.5])
        self.bad(inclusion="all")
        self.bad(lead_minutes_by_type=["x"])

    def test_window_order_and_compare_within_sources(self):
        with self.assertRaises(ValueError):
            self.mk(start_from="2025-06-01T00:00:00Z", start_to="2025-01-01T00:00:00Z")
        with self.assertRaises(ValueError):
            self.mk(sources=["A"], compare=["A", "B"])
        self.mk(sources=["A", "B"], compare=["A", "B"])        # fine

    def test_n_bins_must_be_whole(self):
        for n in (2.5, 1, 10 ** 11, True):
            with self.assertRaises(ValueError):
                self.mk(n_bins=n)

    def test_nan_never_sealed_or_loaded(self):
        import json
        import tempfile
        from odds_audit.prereg import canonical_bytes, load_verified, sha256_bytes
        plan = self.mk()
        plan["note"] = float("nan")
        with self.assertRaises(ValueError):
            canonical_bytes(plan)
        plan["note"] = ""
        b = json.dumps(plan).replace('"note": ""', '"note": NaN').encode()
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "p.json")
            with open(path, "wb") as fh:
                fh.write(b)
            with self.assertRaises(ValueError):
                load_verified(path, sha256_bytes(b))

    def test_write_is_atomic_and_leaves_no_temp(self):
        import tempfile
        from odds_audit.prereg import write_prereg
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "p.json")
            write_prereg(path, self.mk())
            self.assertEqual(os.listdir(d), ["p.json"])


class TestDataMessages(unittest.TestCase):
    def test_bad_number_names_the_line(self):
        from odds_audit.data import parse_prob
        with self.assertRaisesRegex(ValueError, "line 7: forecast_prob must be a number"):
            parse_prob("abc", 7)


class TestDataLines(unittest.TestCase):
    H = "event_id,source,forecast_prob,forecast_time,event_start,outcome,contract_id\n"

    def _load(self, body):
        import tempfile
        from odds_audit.data import load_csv_full
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "a.csv")
            with open(p, "w") as fh:
                fh.write(self.H + body)
            return load_csv_full(p)

    def test_line_numbers_survive_quoted_newline(self):
        body = ('"E\n1",s,0.5,2026-01-01T00:00:00Z,2026-01-02T00:00:00Z,1,c\n'
                'E2,s,0.5,2026-01-01T00:00:00Z,2026-01-02T00:00:00Z,1,c\n')
        rows, _, _ = self._load(body)
        self.assertEqual([r.line for r in rows], [3, 4])

    def test_void_vs_resolved_is_counted(self):
        body = ('E1,a,0.5,2026-01-01T00:00:00Z,2026-01-02T00:00:00Z,void,c\n'
                'E1,b,0.5,2026-01-01T00:00:00Z,2026-01-02T00:00:00Z,1,c\n')
        _, aside, w = self._load(body)
        self.assertEqual(w.get("void_and_resolved_same_claim"), 1)


class TestOdds(unittest.TestCase):
    def test_non_finite_rejected(self):
        from odds_audit import odds as O
        for f, x in ((O.american_to_prob, float("inf")), (O.american_to_prob, "nan"),
                     (O.decimal_to_prob, "inf"), (O.fractional_to_prob, "5/0"),
                     (O.fractional_to_prob, "1e400")):
            with self.assertRaises(ValueError):
                f(x)
        with self.assertRaises(ValueError):
            O.remove_vig([float("nan"), 0.5])
        with self.assertRaises(ValueError):
            O.overround([])

    def test_power_solves_beyond_old_bracket(self):
        from odds_audit.odds import remove_vig
        fair = remove_vig([0.999, 0.998], "power")    # needs k ~ 480; old code clamped at 100
        self.assertAlmostEqual(fair[0], 0.618, places=3)
        k_fair = remove_vig([0.55, 0.3, 0.25], "power")
        self.assertAlmostEqual(sum(k_fair), 1.0)
        self.assertGreater(k_fair[0] / 0.55, k_fair[2] / 0.25)   # longshot shrunk more


class TestLogisticDamping(unittest.TestCase):
    def test_flat_slope_fits_instead_of_diverging(self):
        import random
        rng = random.Random(3)
        ps = [rng.uniform(0.02, 0.98) for _ in range(2000)]
        ys = [1 if rng.random() < 0.5 else 0 for _ in ps]    # outcomes ignore the forecasts
        fit = M.logistic_calibration(ps, ys)                 # before: Newton blew up -> None
        self.assertIsNotNone(fit)
        self.assertLess(abs(fit[1]), 0.2)

    def test_known_slope_recovered(self):
        import math
        import random
        rng = random.Random(4)
        ps, ys = [], []
        for _ in range(4000):
            p = rng.uniform(0.05, 0.95)
            q = 1 / (1 + math.exp(-1.5 * math.log(p / (1 - p))))
            ps.append(p)
            ys.append(1 if rng.random() < q else 0)
        self.assertAlmostEqual(M.logistic_calibration(ps, ys)[1], 1.5, delta=0.2)


if __name__ == "__main__":
    unittest.main()
