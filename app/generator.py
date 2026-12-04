"""History extension (problem statement section 12.3).

The starter metrics cover only 1-4 days per DMA. Temporal baselines need weeks, so we generate
a labelled synthetic history of HISTORY_DAYS days *before* each DMA's first real row.

Method (documented in docs/DATA_NOTE.md):
  * anchor = the DMA's first real row (all first rows are flagged `ok`)
  * metered consumption: anchor * (1 + weekly profile + N(0, 1.5%))  (Friday/Saturday lower)
  * apparent loss ratio: anchor loss ratio * (1 + N(0, 6%))  -> inflow = consumption + loss
  * night flow: anchor * (1 + N(0, 2.5%))   (kept below inflow/24, as in the README convention)
  * every generated row has data_quality_flags=["ok"], source="generated", ground_truth_tag=None
Original rows are never modified. Seeded -> fully reproducible.
"""
import random
from datetime import timedelta
from .core import parse_ts, iso

HISTORY_DAYS = 28
SEED = 2026
WEEKLY = {4: -0.04, 5: -0.025}  # Python weekday: Fri=4, Sat=5 (Bangladesh weekend)


def extend_history(metric_rows, days=HISTORY_DAYS, seed=SEED):
    rng = random.Random(seed)
    by_dma = {}
    for r in metric_rows:
        by_dma.setdefault(r["dma_id"], []).append(r)
    generated = []
    for dma in sorted(by_dma):
        rows = sorted(by_dma[dma], key=lambda r: r["ts"])
        anchor = next((r for r in rows if r.get("data_quality_flags") == ["ok"] and r.get("inflow_kl")), rows[0])
        first_ts = parse_ts(rows[0]["ts"])
        cons0 = anchor["metered_consumption_kl"]; nf0 = anchor["night_flow_kl_h"]
        inflow0 = anchor.get("inflow_kl") or cons0 * 1.04
        loss_ratio0 = max((inflow0 - cons0) / inflow0, 0.01)
        for d in range(days, 0, -1):
            t = first_ts - timedelta(days=d)
            cons = cons0 * (1 + WEEKLY.get(t.weekday(), 0.0) + rng.gauss(0, 0.015))
            lr = loss_ratio0 * (1 + rng.gauss(0, 0.06))
            inflow = cons / (1 - lr)
            nf = min(nf0 * (1 + rng.gauss(0, 0.025)), inflow / 24 * 0.95)
            generated.append({"dma_id": dma, "ts": iso(t), "metered_consumption_kl": round(cons, 1),
                              "night_flow_kl_h": round(nf, 2), "inflow_kl": round(inflow, 1),
                              "data_quality_flags": ["ok"], "ground_truth_tag": None, "source": "generated"})
    return generated
