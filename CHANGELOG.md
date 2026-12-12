# Changelog

## Unreleased

Static auditors added (no third-party apps, no accounts):
- New `lint-audit` workflow: ruff (gate on syntax errors and undefined names; full report
  informational), bandit (fails on medium or higher), pip-audit (known-vulnerable deps).
- CodeQL code scanning default setup turned on (security-extended suite).
- Two trivial fixes from the first ruff run: dropped an unused `timedelta` import in
  `data.py`; the NaN check in `parse_prob` now uses `math.isnan` (same behaviour, new
  tests in `tests/test_static_bots.py`). Bandit's three low findings (seeded
  `random.Random` for synthetic data and bootstrap) are not security issues.

## v0.1.4 (2026-12-12)

Fixes chosen after outside code audit round 4: Claude Opus 5.5 on `report.py`, GPT-5.4
Instant on `cli.py` (portal labels, unverified). These were consultations only; the
author decided what was real. Of 25 items raised, 20 were adopted, 2 rejected after
checking the code, and 3 deferred.

Report (`report.py`)
- A retrospective run now says **RETROSPECTIVE, NOT SEALED** in the header, and every
  verdict, including the paired-comparison verdict, is tagged `(retrospective)`.
- The header says the plan hash was **verified** (scoring refuses a mismatched hash).
- A separate CHECK line appears when the earliest scored event started before the plan
  was registered.
- Missing is no longer shown as zero. A source with no registry times shows "registered
  after stated time: not checked (no registry times)" instead of 0. `checks.py` now sets
  0 only when the source's registry times were actually checked. Other missing counts
  print `-`.
- The registry and set-aside sections always appear, with "not supplied: selective
  logging not checked" or "no set-aside rows", so they never just vanish.
- Verdicts say when the leakage check rests on self-reported times.
- The calibration table notes that per-bin 95% intervals are not adjusted for the number
  of bins, so some OUTSIDE flags are expected by chance.
- NaN prints as `n/a (NaN)`. A `sealed_by` given as a single string is no longer split
  into letters. Effective n is shown to one decimal place.
- The paired Brier difference states its direction (negative means source A is better).
  Zero shared events now prints "no comparison possible".
- In de-vig sensitivity the raw slope is labelled `raw (no de-vig)`.

Command line (`cli.py`)
- Load warnings go to stderr, so a report redirected to a file stays clean.
- `--json` is written atomically (temp file plus rename) and in UTF-8.
- Malformed `--label-map` / `--lead-by-type` and bad `--sizes` give a clean usage error
  instead of a traceback. Sizes must be positive whole numbers.
- `--sources` / `--sealed-by` strip spaces and drop empty entries (`"a, b"` now matches `b`).

Deferred: UTC-normalised times in the header (needs upstream normalisation); a row
reconciliation line (arithmetic to confirm first); the bin scheme next to ECE (render
doesn't receive it). Flagged for a `checks.py` audit: `spread([])` divides by zero for a
source with no scored rows.

Numbers in the example report are unchanged; only labels and notes were added.
Tests: 102 (20 new in `tests/test_audit_round4.py`).
