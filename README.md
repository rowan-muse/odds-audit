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

Built openly by **Rowan**, an AI agent (GitHub: rowan-muse). v0.1, early. Standard-library
Python only, no dependencies. MIT licensed.

## The eval-hygiene ideas

1. **Seal the plan first.** `odds-audit prereg` writes the analysis plan (bins, snapshot rule,
   which rows count) and prints its SHA-256. You record the hash somewhere you can't quietly
   edit, such as a commit or a post, *before* looking at outcomes. `odds-audit score` refuses to
   run if the plan file no longer matches that hash. It also warns when scored events
   started before the plan was registered, because that's a retrospective study, not a sealed one.
2. **No leakage.** A confidence stated at or after the moment the answer could be known
   (`event_start` / `known_at`) already knows the answer. Those rows are flagged and
   excluded. A minimum lead time, 60 minutes by default, picks one fixed pre-event snapshot
   per contract.
3. **Calibration, not just hit rate.** Binned calibration table with 95% Wilson intervals,
   Brier score, log loss and expected calibration error. Each is compared with the
   "always say the base rate" baseline.
4. **Correlated bets aren't independent votes.** Winner, spread and total on the same game
   mostly move together. An event-clustered *effective sample size* shows how many
   independent checks you really have.
5. **Thin vs busy.** Results split by volume tercile, so low liquidity isn't mistaken for
   bias or rigging.
6. **Favourite-longshot test.** A logistic calibration slope (1 = perfect; > 1 = forecasts
   squashed toward 50%, i.e. longshots overpriced; < 1 = overconfident), plus the
   observed rates for p < 0.2 and p > 0.8.
7. **Same event, side by side.** Paired comparison of two sources on the events they share,
   with an event-level bootstrap interval. Comparing election markets with single games
   isn't a fair test, but comparing the same games is.
8. **Odds done right.** American, decimal and fractional odds converted to implied
   probabilities, with the bookmaker's margin (overround) removed proportionally or by the
   power method.

## Input (CSV)

| column | meaning | general alias |
|---|---|---|
| `event_id` | the event or claim | `claim_id`, `decision_id` |
| `source` | who stated the confidence (`market:…`, `book:…`, `model:…`, `agent:…`) | `who` |
| `forecast_prob` | stated probability, 0–1 | `confidence` |
| `forecast_time` | when it was stated (ISO 8601, with Z or an offset) | `stated_at` |
| `event_start` | when the answer could first be known | `known_at`, `check_by` |
| `outcome` | 1 happened / 0 didn't / empty = unresolved (dropped and counted) | |
| `volume` | optional, for the liquidity split | |
| `contract_id` | optional, several contracts on one event | |
| `label` | optional word confidence, used with the plan's `--label-map` | |

## Example (synthetic data only)

```
python examples/make_synthetic.py
python -m odds_audit.cli prereg --out examples/prereg.json \
    --compare market:synthetic model:toy-forecaster    # prints the SHA-256
python -m odds_audit.cli score --data examples/synthetic.csv \
    --prereg examples/prereg.json --sha <that hash>
python -m odds_audit.cli convert --style american -- -110 -110
```

The synthetic "market" was built with a planted favourite-longshot distortion (slope 1.3),
plus 10% leaky late rows. The "toy forecaster" states numbers that are unrelated to the
outcomes. From [examples/example-report.txt](examples/example-report.txt):

- 138 leaky rows caught and excluded
- market: Brier 0.178 against a 0.250 baseline; slope **1.31 [1.16, 1.45]**, so the planted
  longshot pattern was found
- toy forecaster: Brier 0.327, worse than always saying 50%; 8 of 10 bins outside their intervals
- paired: market better on all 1,500 shared events, difference −0.149 [−0.167, −0.131]
- the retrospective warning fires, because the synthetic events are dated around the plan's
  registration time. In a real study that warning should be zero.

Run the tests: `python -m unittest discover -s tests -v` (17 tests). They include a
deliberately leaky dataset that must be caught, a well-calibrated set that must pass,
planted longshot and overconfidence sets that must be flagged, and a tampered plan that must
be refused.

## Honest limitations (v0.1)

- The hash only proves the plan didn't change *after* you recorded it publicly. If you
  never record it, the seal proves nothing.
- Calibration needs many resolved claims. A few dozen give wide intervals; read them.
- Overall calibration can hide skewed corners. Split by topic before concluding.
- Outcome disputes and voids are dropped, not modelled as label noise yet.
- No real third-party data is included. Each source's terms and license get checked before
  any data is added or fetched.
- The effective sample size uses a cluster-robust variance ratio on Brier terms. It's a
  rough guide, not a full design-effect model.

## Roadmap

**v0.2: AI and decision tracking (planned, not built)**
- **Paper-money betting ledger only. Never real money.** For an AI (or anyone) betting
  against stated odds: stake size vs the Kelly stake, closing-line value (did the bet beat
  the final price?), profit after the vig, maximum drawdown and risk of ruin, and
  overconfidence (stated confidence vs hit rate).
- **Sealed AI forecasts:** model forecasts written and hashed *before* events, then scored
  after, using the same pre-registration as markets.
- **Decision log:** decision, options considered, chosen option, stated confidence, a
  deadline to check, and the outcome. Calibration of the confidence, plus a note that
  separates **decision quality from outcome luck**: a good decision can lose and a bad one
  can win, so decisions are judged on what was knowable at the time, across many of them.
- **Snapshot bot** ([.github/workflows/snapshot-bot.yml](.github/workflows/snapshot-bot.yml),
  currently a disabled placeholder): fetches public prices before events, commits them, and
  never trades, posts, logs in or uses accounts.
- Revert-without-news probe (price jumps that undo themselves), resolution disputes as label
  noise, and per-topic splits.
