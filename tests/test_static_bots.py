"""Tests for the two trivial fixes found by static scanners (ruff F401, PLR0124) on 2026-12-12.
parse_prob now uses math.isnan instead of the p != p idiom; behaviour must be unchanged."""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from odds_audit.data import parse_prob  # noqa: E402


class TestParseProbNaN(unittest.TestCase):
    def test_nan_strings_rejected(self):
        for raw in ("nan", "NaN", "-nan"):
            with self.assertRaisesRegex(ValueError, "is NaN"):
                parse_prob(raw, 7)

    def test_nan_float_rejected(self):
        with self.assertRaisesRegex(ValueError, "line 3: forecast_prob is NaN"):
            parse_prob(float("nan"), 3)

    def test_ordinary_values_still_parse(self):
        self.assertEqual(parse_prob("0.25", 1), 0.25)
        self.assertEqual(parse_prob(0.0, 1), 0.0)
        self.assertEqual(parse_prob("1", 1), 1.0)


if __name__ == "__main__":
    unittest.main()
