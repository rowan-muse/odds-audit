"""Tests for fixes chosen after outside code audit round 4 (Claude Opus 5.5 on report.py,
GPT-5.4 Instant on cli.py). Triage: 20 adopted, 2 rejected as stated, 3 deferred."""
import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from odds_audit import cli  # noqa: E402
from odds_audit.checks import audit  # noqa: E402
from odds_audit.data import load_csv_full, load_registry, write_csv  # noqa: E402
from odds_audit.prereg import make_prereg, write_prereg  # noqa: E402
from odds_audit.report import _f, render  # noqa: E402
from odds_audit.synth import make, make_two_way, true_outcomes  # noqa: E402

REG = "2025-12-01T00:00:00Z"
SHA = "x" * 64
HDR = "claim_id,who,confidence,stated_at,known_at,outcome\n"


def tmp(d, name, text):
    p = os.path.join(d, name)
    with open(p, "w") as fh:
        fh.write(text)
    return p


def sealed_report(**kw):
    a, _ = make(n_events=60, seed=404, source="market:synthetic")
    b, _ = make(n_events=60, seed=404, source="model:toy-forecaster", noise=0.12,
                outcomes=[true_outcomes(a)[f"E{i:05d}"] for i in range(60)])
    book = make_two_way(n_events=60, seed=8, source="book:synthetic", margin=0.03)
    rows = a + b + book
    kw.setdefault("registered_at", REG)
    kw.setdefault("min_n", 10)
    return audit(rows, make_prereg(**kw))


def run(*a):
    return subprocess.run([sys.executable, "-m", "odds_audit.cli", *a],
                          cwd=ROOT, capture_output=True, text=True)


class TestRetrospectiveLabels(unittest.TestCase):          # A1, B2, B3
    def test_sealed_header_says_verified_and_not_retrospective(self):
        txt = render(sealed_report(), SHA)
        first = txt.splitlines()[0]
        self.assertIn("pre-registration sha256", first)
        self.assertIn("verified", first)
        self.assertNotIn("RETROSPECTIVE", txt)
        self.assertNotIn("CHECK: the earliest scored event", txt)

    def test_retrospective_header_and_every_verdict_marked(self):
        rows, _ = make(n_events=60, seed=405)
        rep = audit(rows, make_prereg(min_n=10, compare=None), allow_retrospective=True)
        txt = render(rep, SHA)
        self.assertIn("RETROSPECTIVE, NOT SEALED", txt.splitlines()[0])
        self.assertIn("CHECK: the earliest scored event", txt)
        verdicts = [ln for ln in txt.splitlines() if "VERDICT:" in ln]
        self.assertTrue(verdicts)
        self.assertTrue(all("(retrospective)" in ln for ln in verdicts))

    def test_paired_verdict_marked_retrospective(self):
        rep = sealed_report(compare=["market:synthetic", "model:toy-forecaster"])
        rep = copy.deepcopy(rep)
        rep["counts"]["retrospective"] = True
        rep["counts"]["events_started_before_registration"] = 1
        line = [ln for ln in render(rep, SHA).splitlines() if "mean Brier difference" in ln][0]
        self.assertTrue(line.endswith("(retrospective)"))


class TestMissingIsNotZero(unittest.TestCase):              # A2
    def test_source_without_registry_times_is_not_checked(self):
        d = tempfile.mkdtemp()
        data = tmp(d, "d.csv", HDR + "c1,a,0.8,2026-01-01T00:00:00Z,2026-01-03T00:00:00Z,1\n"
                                     "c2,b,0.7,2026-01-01T00:00:00Z,2026-01-03T00:00:00Z,1\n")
        reg = tmp(d, "r.csv", "claim_id,who,issued_at\nc1,a,2026-01-01T00:01:00Z\n")
        rows, aside, _ = load_csv_full(data)
        rep = audit(rows, make_prereg(registered_at=REG, min_n=0, min_lead_minutes=0),
                    aside=aside, registry=load_registry(reg))
        self.assertEqual(rep["registry"]["a"]["registered_after_stated_n"], 0)    # checked, clean
        self.assertIsNone(rep["registry"]["b"]["registered_after_stated_n"])      # never checked
        txt = render(rep, SHA)
        bline = [ln for ln in txt.splitlines() if ln.strip().startswith("b: registered")][0]
        self.assertIn("not checked (no registry times)", bline)
        aline = [ln for ln in txt.splitlines() if ln.strip().startswith("a: registered")][0]
        self.assertIn("registered after stated time 0", aline)

    def test_missing_keys_print_dash(self):
        rep = copy.deepcopy(sealed_report())
        rep["registry"] = {"_all": {"registered": 3, "missing_n": 0, "drop_rate": 0.0,
                                    "gaps": False}}
        rep["counts"]["time_evidence"] = {}
        txt = render(rep, SHA)
        self.assertIn("unregistered -", txt)
        self.assertIn("time evidence: - with, - without", txt)


class TestSectionsNeverVanish(unittest.TestCase):           # A3, B8
    def test_registry_and_set_aside_headings_always_shown(self):
        txt = render(sealed_report(), SHA)
        self.assertIn("Claim registry (selective-logging check)", txt)
        self.assertIn("not supplied: selective logging not checked", txt)
        self.assertIn("no set-aside rows", txt)

    def test_zero_pairs_says_no_comparison(self):
        rep = sealed_report(compare=["market:synthetic", "nobody"])
        self.assertEqual(rep["paired"]["pairs"], 0)
        self.assertIn("no comparison possible", render(rep, SHA))


class TestVerdictCaveats(unittest.TestCase):                # A4, A5
    def test_self_reported_times_tag_on_verdicts(self):
        rep = sealed_report()
        n = rep["counts"]["time_evidence"]["without"]
        self.assertGreater(n, 0)
        verdicts = [ln for ln in render(rep, SHA).splitlines() if "VERDICT:" in ln]
        self.assertTrue(all(f"relies on {n} self-reported times" in ln for ln in verdicts))

    def test_no_tag_when_all_times_have_evidence(self):
        rep = copy.deepcopy(sealed_report())
        rep["counts"]["time_evidence"] = {"with": 10, "without": 0}
        self.assertNotIn("self-reported times", render(rep, SHA))

    def test_multiplicity_note_on_calibration_table(self):
        self.assertIn("not adjusted for the", render(sealed_report(), SHA))


class TestRenderRobustness(unittest.TestCase):              # A8, A9, B5, B7, B9
    def test_sealed_by_string_not_split_into_letters(self):
        rep = copy.deepcopy(sealed_report())
        rep["governance"]["sealed_by"] = "alice"
        txt = render(rep, SHA)
        self.assertIn("sealed by alice;", txt)
        self.assertNotIn("a, l, i", txt)

    def test_nan_prints_explicitly(self):
        self.assertEqual(_f(float("nan")), "n/a (NaN)")
        self.assertEqual(_f(None), "-")
        self.assertEqual(_f(0.5, 2), "0.50")

    def test_effective_n_one_decimal(self):
        rep = copy.deepcopy(sealed_report())
        s = next(iter(rep["sources"]))
        rep["sources"][s]["effective_n"] = 12.3456
        self.assertIn("effective n=12.3", render(rep, SHA))

    def test_brier_difference_direction_and_raw_label(self):
        txt = render(sealed_report(compare=["market:synthetic", "model:toy-forecaster"]), SHA)
        self.assertIn("negative = market:synthetic better, lower Brier", txt)
        self.assertIn("raw (no de-vig) slope", txt)


class TestCliRound4(unittest.TestCase):
    def test_kv_and_list_parsing(self):                     # B1, B2
        self.assertEqual(cli._kv("a=1, b=2"), {"a": 1.0, "b": 2.0})
        self.assertEqual(cli._list(" a, b ,,"), ["a", "b"])
        self.assertIsNone(cli._list(" , "))
        for bad in ("foo", "a=", "=1", "a=x"):
            with self.assertRaises(ValueError):
                cli._kv(bad, float, "--label-map")

    def test_malformed_label_map_is_clean_usage_error(self):
        with tempfile.TemporaryDirectory() as d:
            r = run("prereg", "--out", os.path.join(d, "p.json"), "--label-map", "foo")
            self.assertEqual(r.returncode, 2)
            self.assertIn("--label-map", r.stderr)
            self.assertNotIn("Traceback", r.stderr)

    def test_sources_with_spaces_are_stripped(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "p.json")
            r = run("prereg", "--out", p, "--sources", "a, b", "--sealed-by", "x, y")
            self.assertEqual(r.returncode, 0, r.stderr)
            with open(p) as fh:
                txt = fh.read()
            self.assertIn('"b"', txt)
            self.assertNotIn('" b"', txt)
            self.assertNotIn('" y"', txt)

    def test_bad_sizes_rejected_cleanly(self):              # B5
        for bad in ("x", "-5", "0", "30,", ""):
            if bad == "30,":
                continue          # trailing comma is tolerated: same as "30"
            r = run("power", "--sizes", bad, "--reps", "2")
            self.assertEqual(r.returncode, 2, bad)
            self.assertIn("--sizes", r.stderr)
            self.assertNotIn("Traceback", r.stderr)
        self.assertEqual(cli._sizes("30, 100,"), (30, 100))

    def test_warnings_to_stderr_and_atomic_utf8_json(self):  # A1, A2, B4
        with tempfile.TemporaryDirectory() as d:
            data = tmp(d, "d.csv", HDR
                       + "c1,a,0.8,2026-01-01T00:00:00Z,2026-01-03T00:00:00Z,1\n"
                       + "c2,a,0.6,2026-01-01T00:00:00Z,2026-01-03T00:00:00Z,\n")   # unresolved
            pl, js = os.path.join(d, "p.json"), os.path.join(d, "out.json")
            sha = write_prereg(pl, make_prereg(registered_at=REG, min_n=0, min_lead_minutes=0,
                                               note="café"))
            r = run("score", "--data", data, "--prereg", pl, "--sha", sha, "--json", js)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertNotIn("load warnings", r.stdout)
            with open(js, encoding="utf-8") as fh:
                json.load(fh)
            self.assertEqual([f for f in os.listdir(d) if f.endswith(".tmp")], [])

    def test_atomic_write_leaves_old_file_on_failure(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "r.json")
            cli._write_json_atomic(p, {"ok": 1})
            with self.assertRaises(TypeError):
                cli._write_json_atomic(p, {1j: 1})    # non-string key: json raises
            with open(p, encoding="utf-8") as fh:
                self.assertEqual(json.load(fh), {"ok": 1})
            self.assertEqual(sorted(os.listdir(d)), ["r.json"])


if __name__ == "__main__":
    unittest.main()
