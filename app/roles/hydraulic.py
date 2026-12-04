"""ROLE 2 - Hydraulic / network stress (hybrid rules + calibrated weights).

Inputs: pressure_events, pressure sensor feed status (live / stale / offline + last_live_at),
open work orders (age, SLA remaining, type, priority hint).
Score = weighted sum of
  pressure stress   : severity (low .3 / medium .6 / high 1.0), ongoing event bonus, low kPa bonus,
                      decayed by event age (half-life 12 h)
  work-order stress : open suspected_leak / pressure_survey age (saturates at 14 d), SLA pressure,
                      priority hint
Weights (0.55 pressure / 0.45 work orders) were chosen on the synthetic validation set
(docs/VALIDATION.md) and are exposed in the API so operators can inspect them.
Confidence follows the pressure feed: live 0.85, stale 0.45, offline 0.3 (+ staleness minutes shown).
"""
import numpy as np, pandas as pd
from ..core import parse_ts

W_PRESSURE, W_WO = 0.55, 0.45
SEV = {"low": 0.3, "medium": 0.6, "high": 1.0}
PRIO = {"low": 0.3, "medium": 0.6, "high": 1.0}
WO_TYPE = {"suspected_leak": 1.0, "pressure_survey": 0.7, "meter_audit": 0.3, "illegal_connection_review": 0.2}
FEED_CONF = {"live": 0.85, "stale": 0.45, "offline": 0.3}


def run(state, as_of):
    now = pd.Timestamp(as_of)
    out = {}
    pe = state.pressure.copy()
    if len(pe):
        pe["t0"] = pd.to_datetime(pe["ts_start"], utc=True)
        pe["t1"] = pd.to_datetime(pe["ts_end"], utc=True, errors="coerce")
    wo = state.work_orders.copy()
    if len(wo):
        wo["t_open"] = pd.to_datetime(wo["opened_at"], utc=True)
    for dma in state.dma.index:
        ev, caveats, wo_items = [], [], []
        # ---- pressure
        p_score = 0.0; pe_items = []
        sub = pe[(pe["dma_id"] == dma) & (pe["t0"] <= now)] if len(pe) else pe
        for _, e in sub.iterrows():
            ongoing = pd.isna(e["t1"])
            age_h = (now - (e["t0"] if ongoing else e["t1"])).total_seconds() / 3600
            decay = 1.0 if ongoing else 0.5 ** (max(age_h, 0) / 12)
            s = SEV.get(e["severity"], 0.3) * decay * (1.15 if ongoing else 1.0)
            s *= 1.0 + float(np.clip((160 - e["pressure_kpa"]) / 100, 0, 0.3))
            p_score = max(p_score, min(s, 1.0)); pe_items.append(f"{e['event_id']} ({e['severity']}, {e['pressure_kpa']:.0f} kPa)")
            ev.append(f"Pressure event {e['event_id']}: {e['severity']} severity, {e['pressure_kpa']:.0f} kPa, "
                      + ("ongoing since " + e["ts_start"] if ongoing else f"ended {e['ts_end']} ({age_h:.0f} h ago)"))
        # ---- work orders
        w_score = 0.0
        sub = wo[(wo["dma_id"] == dma) & (wo["status"] != "closed")] if len(wo) else wo
        for _, w in sub.iterrows():
            age_d = (now - w["t_open"]).total_seconds() / 86400
            sla = w.get("sla_hours_remaining")
            sla_p = float(np.clip(1 - (sla if sla == sla and sla is not None else 120) / 120, 0, 1))
            s = WO_TYPE.get(w["type"], 0.3) * (0.45 * min(age_d / 14, 1) + 0.3 * sla_p + 0.25 * PRIO.get(w.get("priority_hint"), 0.3))
            w_score = max(w_score, s)
            ev.append(f"{w['wo_id']} {w['type']} {w['status']} {age_d:.0f} d (SLA {sla:.0f} h left, "
                      f"{w.get('priority_hint') or 'n/a'} priority, owner role: {w.get('assignee_role') if isinstance(w.get('assignee_role'), str) else 'UNASSIGNED'})")
            wo_items.append(w["wo_id"])
        closed = wo[(wo["dma_id"] == dma) & (wo["status"] == "closed")] if len(wo) else wo
        for _, w in closed.iterrows():
            ev.append(f"{w['wo_id']} closed {w.get('closed_at')} ({w.get('resolution_code')})")
        # ---- feed status
        sensor = state.sensors.get(dma, {})
        fs = sensor.get("feed_status", "live")
        conf = FEED_CONF.get(fs, 0.5)
        stale_min = None
        if sensor.get("last_live_at"):
            stale_min = (now - pd.Timestamp(parse_ts(sensor["last_live_at"]))).total_seconds() / 60
        if fs != "live":
            caveats.append(f"Pressure feed {sensor.get('sensor_id')} {fs.upper()} - last live {sensor.get('last_live_at')} "
                           f"({stale_min:.0f} min ago); pressure evidence frozen at last reading")
        if sensor.get("sensor_id") is None:
            conf = min(conf, 0.6)  # no pressure sensor in this DMA -> hydraulic evidence is work-order only
            caveats.append("No pressure sensor feed for this DMA; hydraulic view uses work orders only")
        score = W_PRESSURE * p_score + W_WO * w_score
        out[dma] = {"role": "hydraulic", "dma_id": dma, "score": float(np.clip(score, 0, 1)), "confidence": conf,
                    "patterns": (["pressure_stress"] if p_score >= 0.4 else []) + (["aging_work_order"] if w_score >= 0.4 else []),
                    "evidence": ev, "caveats": caveats,
                    "signals": {"pressure_component": round(p_score, 2), "work_order_component": round(w_score, 2),
                                "feed_status": fs, "feed_stale_minutes": None if stale_min is None else round(stale_min),
                                "last_live_at": sensor.get("last_live_at"), "open_work_orders": wo_items, "pressure_events": pe_items,
                                "weights": {"pressure": W_PRESSURE, "work_orders": W_WO}}}
    return out
