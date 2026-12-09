"""Write the synthetic example dataset used in the README (no real-world data)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from odds_audit.data import write_csv  # noqa: E402
from odds_audit.synth import make, make_two_way  # noqa: E402

market, _ = make(n_events=1500, seed=5, source="market:synthetic", slope=1.3, leaky_frac=0.1)
ev = {r.event_id: r.outcome for r in market}
outcomes = [ev[f"E{i:05d}"] for i in range(1500)]
model, _ = make(n_events=1500, seed=5, source="model:toy-forecaster", noise=0.12, outcomes=outcomes)
hedger, _ = make(n_events=1500, seed=6, source="agent:hedger", hedge=True, outcomes=outcomes)
book = make_two_way(n_events=1500, seed=8, source="book:synthetic", margin=0.03,
                    longshot_margin=0.06)
out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "synthetic.csv")
write_csv(out, market + model + hedger + book)
print(out)
