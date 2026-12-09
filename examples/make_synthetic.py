"""Write the synthetic example dataset used in the README (no real-world data)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from odds_audit.data import write_csv  # noqa: E402
from odds_audit.synth import make  # noqa: E402

market, _ = make(n_events=1500, seed=5, source="market:synthetic", slope=1.3, leaky_frac=0.1)
outcomes = [r.outcome for r in market if r.contract_id == "c0"][::2]
outcomes = [market[0].outcome] if not outcomes else outcomes
ev = {}
for r in market:
    ev[r.event_id] = r.outcome
outcomes = [ev[f"E{i:05d}"] for i in range(1500)]
model, _ = make(n_events=1500, seed=5, source="model:toy-forecaster", noise=0.12, outcomes=outcomes)
out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "synthetic.csv")
write_csv(out, market + model)
print(out)
