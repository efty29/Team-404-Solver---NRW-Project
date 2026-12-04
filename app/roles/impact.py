"""ROLE 4 - Impact & priority (multi-criteria decision analysis).

Scores *how much it matters if this DMA has a real problem*, independent of how likely it is:
  service exposure : population served (log-scaled vs largest DMA)              w=0.30
  critical sites   : hospital 1.0 / clinic 0.8 / school 0.6, in DMA or <400 m  w=0.30
  water at stake   : excess apparent loss band (kL/day) from the temporal role  w=0.25
  SLA urgency      : tightest open work-order SLA                               w=0.15
Weights are a documented policy choice (docs/VALIDATION.md has the sensitivity check: rank of the
top-3 is stable under +/-0.1 weight perturbations). Loss is reported as a band (excess +/- daily
noise), never as a single exact number.
"""
import numpy as np, pandas as pd
from .reports import haversine_m

W = {"population": 0.30, "critical_sites": 0.30, "water_at_stake": 0.25, "sla": 0.15}
SITE_W = {"hospital": 1.0, "clinic": 0.8, "school": 0.6}
RADIUS_M = 400


def run(state, as_of, temporal):
    out = {}
    pmax = float(state.dma["population_est"].max())
    for dma, d in state.dma.iterrows():
        pop = float(d["population_est"] or 0)
        pop_s = np.log1p(pop) / np.log1p(pmax)
        sites = state.sites.copy()
        if len(sites):
            sites["dist_m"] = haversine_m(d["centroid_lat"], d["centroid_lon"], sites["lat"].values, sites["lon"].values)
            near = sites[(sites["dma_id"] == dma) | (sites["dist_m"] <= RADIUS_M)]
        else:
            near = sites
        site_s = float(np.clip(sum(SITE_W.get(t, 0.4) for t in near["site_type"]) / 1.6, 0, 1)) if len(near) else 0.0
        t = temporal.get(dma, {}).get("signals", {})
        excess = float(t.get("excess_loss_kl_day") or 0); noise = float(t.get("loss_noise_kl_day") or 0)
        if t.get("billing_artifact"):
            excess = 0.0
        water_s = float(np.clip(excess / 120, 0, 1))
        wo = state.work_orders
        open_wo = wo[(wo["dma_id"] == dma) & (wo["status"] != "closed")] if len(wo) else wo
        sla = open_wo["sla_hours_remaining"].dropna().min() if len(open_wo) else None
        sla_s = float(np.clip(1 - sla / 96, 0, 1)) if sla is not None and sla == sla else 0.0
        score = W["population"] * pop_s + W["critical_sites"] * site_s + W["water_at_stake"] * water_s + W["sla"] * sla_s
        ev = [f"Population served ~{int(pop):,}"]
        if len(near):
            ev.append("Critical sites: " + ", ".join(f"{r['name']} ({r['site_type']})" for _, r in near.iterrows()))
        if excess > 0:
            lo, hi = max(excess - noise, 0), excess + noise
            ev.append(f"Estimated excess loss {lo:.0f}-{hi:.0f} kL/day (band, not exact)")
        if sla is not None and sla == sla:
            ev.append(f"Tightest open work-order SLA: {sla:.0f} h remaining")
        out[dma] = {"role": "impact", "dma_id": dma, "score": float(np.clip(score, 0, 1)), "confidence": 0.9,
                    "patterns": [], "evidence": ev, "caveats": [],
                    "signals": {"population": int(pop), "critical_sites": near["site_id"].tolist() if len(near) else [],
                                "critical_site_types": near["site_type"].tolist() if len(near) else [],
                                "excess_loss_band_kl_day": [round(max(excess - noise, 0), 1), round(excess + noise, 1)] if excess > 0 else None,
                                "min_sla_hours": None if sla is None or sla != sla else float(sla),
                                "components": {"population": round(pop_s, 2), "critical_sites": round(site_s, 2),
                                               "water_at_stake": round(water_s, 2), "sla": round(sla_s, 2)},
                                "weights": W}}
    return out
