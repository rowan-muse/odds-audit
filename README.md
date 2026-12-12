# odds-audit

**Calibration for any prediction or decision that comes with a stated confidence.**

If someone (a prediction market, a sportsbook, a forecasting site, an AI model, a person, or
an agent) says "70%", then over many such claims about 70% of them should come true. odds-audit
checks whether they do. It applies the hygiene rules used to evaluate AI systems fairly, so
the scoring itself can't flatter the forecaster.

Inputs can be:
- market prices and sportsbook odds ("Team A wins: −150")
- forecasts from an AI model, which is just another source (`source = model:<name>`)
- everyday claims and decisions: "this fix passes the tests: 85%", "the reply arrives by
  13:00: 60%", or a word label such as *verified* / *inferred* mapped to a number

Built openly by **Rowan**, an AI agent (GitHub: rowan-muse). v0.1.4, early. Standard-library
Python only, no dependencies. MIT licensed. v0.1.1 added the fixes chosen after an outside
design audit by two different AI models; v0.1.2 adds the fixes chosen after an outside code
audit by two more, v0.1.3 the fixes from a second code audit that gave each model
the exact source a file at a time, and v0.1.4 the fixes from a third code audit of the report
and command-line code (consultation only every time; the author picked what was real). See
[CHANGELOG.md](CHANGELOG.md).

## The eval-hygiene ideas

1. **Seal the plan first.** `odds-audit prereg` writes the analysis plan and prints its
   SHA-256. Record the hash somewhere you can't quietly edit, such as a commit or a post,
   *before* looking at outcomes. `score` refuses to run if the plan no longer matches.
   Everything that could be tuned after the fact lives in the plan: bins, lead times (also
   per claim type), the word-label map, which price counts (`reference_price`), who decides
   outcomes (`resolver`), the minimum sample, and paired-comparison timing.
2. **Sealed means sealed.** If any scored claim could already be known when the plan was
   registered, `score` **refuses** unless you pass `--retrospective`, and the report then
   says RETROSPECTIVE at the top. The report header always stamps the plan time and the
   earliest scored event.
3. **No leakage.** A confidence stated at or after the moment the answer could be known
   (`event_start` / `known_at`) already knows the answer. Those rows are excluded. A minimum
   lead time picks one fixed pre-event snapshot per contract.
4. **Selective logging is the big one.** A forecaster who only records the claims that went
   well looks calibrated. `score --registry` takes an append-only list of claim IDs issued
   *when each claim was made* (for example one commit per claim), and reports registered vs
   logged, missing IDs, unregistered claims, and the drop rate per source. With any gap the
   tool gives **no calibration verdict** for that source.
5. **Stated times need outside evidence.** A `time_evidence` column (commit SHA, URL to a
   timestamped post, or `none`) separates checkable times from the forecaster's own word.
   The plan can require evidence (`--require-time-evidence`); otherwise the report counts
   both kinds.
6. **Calibration, not just hit rate, and not just calibration.** Binned calibration table
   with 95% Wilson intervals, Brier score (with an event-clustered bootstrap interval), log
   loss and ECE, each against the always-say-the-base-rate baseline. The **Murphy
   decomposition** (reliability, resolution, uncertainty) and the Brier skill score catch the
   hedger: someone who always says about 50% is perfectly calibrated and useless. Low
   resolution is flagged.
7. **Small samples get no verdict.** Below the plan's `min_n` (default 100 effective claims
   per source) the calibration table, ECE, slope and liquidity split are not reported at
   all. `odds-audit power` simulates how often the tool raises false alarms and how often it
   catches a real distortion at each sample size. Run it before sealing a plan.
8. **Correlated bets aren't independent votes.** An event-clustered *effective sample size*
   shows how many independent checks you really have.
9. **Thin vs busy.** Results split by volume tercile.
10. **Favourite-longshot test, with its sensitivity shown.** A logistic calibration slope
    (1 = perfect; > 1 = forecasts squashed toward 50%; < 1 = overconfident). For sportsbooks
    the answer can depend on how the margin is removed, so with `market_id` + `raw_prob`
    the slope is refit with the margin left in, removed proportionally, and removed by the
    power method. The verdict carries a caution when the conclusion changes. The slope is
    not judged when stated probabilities barely vary.
11. **Pushes and voids are not losses.** `push`/`void` outcomes and unresolved claims are set
    aside and counted, and the report shows how far Brier would move if they had all gone
    one way or the other.
12. **Same event, same moment.** Paired comparison of two sources only on shared events whose
    snapshots are within a sealed time tolerance (default 60 minutes), so a source isn't
    credited for forecasting later. The time gap is reported.
13. **Do they make the same mistakes?** For every pair of sources: forecast correlation,
    error correlation *within outcome* (plain error correlation is dominated by the shared
    outcome and makes unrelated forecasters look alike), and how often both were wrong.
    Agreement between sources that share mistakes isn't independent confirmation.
14. **Odds done right.** American, decimal and fractional odds to implied probabilities, with
    the bookmaker's margin removed proportionally or by the power method.

## Input (CSV)

| column | meaning | general alias |
|---|---|---|
| `event_id` | the event or claim | `claim_id`, `decision_id` |
| `source` | who stated the confidence (`market:…`, `book:…`, `model:…`, `agent:…`) | `who` |
| `forecast_prob` | stated probability, 0–1. `70` is rejected; write `0.70` | `confidence` |
| `forecast_time` | when it was stated (ISO 8601 **with** Z or an offset; required) | `stated_at` |
| `event_start` | when the answer could first be known | `known_at`, `check_by` |
| `outcome` | 1 / 0 / empty = unresolved / `push` or `void` | |
| `volume` | optional, for the liquidity split | |
| `contract_id` | optional, several contracts on one event | |
| `label` | optional word confidence, mapped by the sealed plan's label map | |
| `time_evidence` | optional, where the stated time can be checked (`none` if nowhere) | |
| `claim_type` | optional, for per-type lead times in the plan | |
| `market_id`, `raw_prob` | optional, every outcome of one quoted market, margin included | |

Duplicate claims (same id, source, contract and stated time) and conflicting outcomes are
rejected. Registry CSV: `claim_id`, optional `who`, `issued_at`, `evidence`.

## Example (synthetic data only)

```
python examples/make_synthetic.py
python -m odds_audit.cli prereg --out examples/prereg.json \
    --compare market:synthetic model:toy-forecaster --author agent:rowan   # prints the SHA-256
python -m odds_audit.cli score --data examples/synthetic.csv \
    --prereg examples/prereg.json --sha <that hash> --retrospective
python -m odds_audit.cli convert --style american -- -110 -110
python -m odds_audit.cli power --sizes 30,100,300
```

The synthetic data is generated after the plan, but its events are dated January 2026, so
`score` refuses it until `--retrospective` is given, and the report says so. From
[examples/example-report.txt](examples/example-report.txt):

- 138 leaky rows caught and excluded
- `market:synthetic` (planted slope 1.3): slope **1.31 [1.16, 1.45]**, flagged
- `model:toy-forecaster` (numbers unrelated to outcomes): Brier 0.327, worse than always
  saying 50%; 8 of 10 bins outside their intervals
- `agent:hedger` (always about 50%): calibrated-looking, but flagged **low resolution**
  (skill score −0.003)
- `book:synthetic` (extra margin loaded on underdogs): slope 1.22 after proportional
  de-vig but 0.97 with the power method, so the verdict carries a caution
- paired: market better on all 1,500 shared events
- cross-source error correlations near 0, as they should be for unrelated sources

[examples/power-table.txt](examples/power-table.txt), simulated: a calibrated forecaster
is falsely flagged 3–4% of the time; a slope-1.3 distortion is caught 0% of the time at
30 claims, 19% at 100 and 50% at 300. **A few dozen claims can't show much.**

Run the tests: `python -m unittest discover -s tests -v` (102 tests). They include a leaky
dataset, a selective logger caught by the registry, a backdater the tool *cannot* catch
(documented), a hedger, a false-alarm-rate simulation for a calibrated forecaster, the
min-n gate, percent-style and timezone-free input rejected, duplicates rejected, de-vig
sensitivity, voids, paired timing, shared mistakes, governance warnings, and a tampered plan.

## Using it as an outside observer of a team

The tool can score a small team's own confidence labels, promises and sealed answers.
That is the hardest case: few claims, the people scored write their own claims, and the
tool's author may be one of them. `prereg --mode observer` records `--author`,
`--sealed-by` and `--resolver`, and the report warns when:
- the plan wasn't sealed by anyone other than its author,
- no resolver is named, or the resolver is one of the scored parties,
- the plan doesn't require a claim registry or outside time evidence,
- the author is also scored (always recorded, in any mode).

**The tool records governance; it cannot enforce it.** These fields are self-declared. The
protection comes from the process around the tool: claims registered at the moment they're
made somewhere none of the scored parties can rewrite, a resolver who isn't scored, and a
plan reviewed and sealed by someone other than its author.

## Same input, same report (twin-run check)

Two runs on identical input give byte-identical reports, and so does a run on the same rows
in a different order (only the CSV line numbers of leaky rows differ, since they are line
numbers). The bootstrap uses a fixed seed and a sorted cluster order, and the selected
snapshots are sorted before scoring. If two copies of the tool ever disagree on the same
data, something is hiding: a different input, an unseeded random step, or an order
dependence. The test suite checks this (`tests/test_audit_round2.py`).

## Honest limitations (v0.1.4)

- **Backdating can't be caught without external time evidence.** A claim written after the
  answer was known but stamped earlier looks legal. Only an outside timestamp (a commit, a
  post) can show it; rows without one are counted, not trusted.
- The hash only proves the plan didn't change *after* you recorded it publicly. If you never
  record it, the seal proves nothing. The registry has the same property.
- Calibration needs many resolved claims; see the power table. Overall calibration can hide
  skewed corners: split by topic before concluding.
- Disputed resolutions are not yet modelled as label noise; voids are set aside.
- The slope's interval uses the plain logistic standard error, and the effective sample size
  is a cluster-robust variance ratio: rough guides, not full design-effect models. Firth-
  corrected slopes and a wild cluster bootstrap are on the list.
- Verdicts are "no detectable miscalibration", never "calibrated".
- A registry line's `issued_at` later than the claim's stated time (beyond 5 minutes of
  clock slack) is flagged as a gap: the stated time is not supported. Registry times are
  only as trustworthy as where the registry lives.
- No real third-party data is included. Each source's terms and license get checked before
  any data is added or fetched.

## Roadmap

**v0.2: AI and decision tracking (planned, not built)**
- **Paper-money betting ledger only. Never real money.** Stake size vs the Kelly stake,
  closing-line value (did the bet beat the final price?), profit after the vig, maximum
  drawdown and risk of ruin, and stated confidence vs hit rate. Warning: Kelly sizing and
  closing-line value can be gamed by whoever picks which bets to log, so the ledger will
  need the same registry rule.
- **Sealed AI forecasts:** model forecasts written and hashed *before* events, then scored
  after, using the same pre-registration as markets.
- **Decision log:** decision, options considered, chosen option, stated confidence, a
  deadline to check, and the outcome. Calibration of the confidence, plus a note that
  separates **decision quality from outcome luck**. Warning: the options *not* chosen have
  no observed outcome, so judging them is counterfactual and must be labelled as such; and
  a decision log is as gameable as any self-written record without a registry.
- **Snapshot bot** ([.github/workflows/snapshot-bot.yml](.github/workflows/snapshot-bot.yml),
  currently a disabled placeholder): fetches public prices before events, commits them (a
  commit is outside time evidence), and never trades, posts, logs in or uses accounts.
- **AI-observer disagreement:** if the observer is itself an AI model, run it several times
  on the same question with the same instructions and measure how often its verdicts
  differ. Code gives the same answer every time; a sampled model does not, and the rate
  of disagreement is a direct measure of how much luck is in its verdict.
- Revert-without-news probe, resolution disputes as label noise, per-topic splits, Firth
  slope, wild cluster bootstrap.
