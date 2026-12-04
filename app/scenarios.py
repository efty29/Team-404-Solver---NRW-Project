"""Scenario replay (A-E) through the same validated ingest path a live feed would use, plus the
holdout self-test. Every replay is idempotent (keys: dma_id+ts, report_id, wo_id) and returns a
before/after diff of the queue so the operator sees exactly what changed and why."""
import json
import pandas as pd
from .core import DATA_PACK, parse_ts, METRICS
from . import ingest, cases
from .fusion import compute_queue

SC = DATA_PACK / "scenarios"
DESCR = {
    "A": "Billing spike - JTR-002 billing batch (consumption up, inflow flat). Expect: meter/billing review, NOT a leak.",
    "B": "Report flood - 10 Dhanmondi 27 posts in 18 min (duplicates, mixed language, missing hints) with flat SCADA. Expect: de-duplicated, verification-first, review required.",
    "C": "Stale pressure - GUL-14A stale, MDP-07B offline, DHN-03 live; GUL/MDP metric flags stale. Expect: per-DMA lowered confidence, last values kept, global degraded banner.",
    "D": "Combined stress - MDP-007 leak onset (night flow up) then heat surge. Expect: leak not hidden by demand; multi-cause explanation.",
    "E": "Case closure - WO-8831 closed (leak repaired) + GUL-014 normalising. Expect: WO merged by id, owner kept, audit, case resolved, rank refreshed.",
    "H": "Holdout self-test - BRD-005 night-flow rise (should flag) and UTT-011 (negative control).",
}


def _rows(path):
    return ingest.read_csv(path)


def _summ(q):
    return {i["dma_id"]: {k: i[k] for k in ("rank", "priority_score", "confidence", "category", "review_required")} for i in q["items"]}


def replay(state, sid):
    sid = sid.upper()
    if sid not in DESCR:
        raise ValueError(f"unknown scenario {sid}")
    before = _summ(compute_queue(state))
    log = []
    if sid == "A":
        a, r = state.ingest_metrics(_rows(SC / "scenario_a_billing_spike/dma_metrics_overlay.csv"), "scenario_a")
        log.append(f"metrics overlay: {len(a)} accepted, {len(r)} rejected")
    elif sid == "B":
        a, r = state.ingest_reports(_rows(SC / "scenario_b_report_flood/citizen_reports_burst.csv"), "scenario_b")
        log.append(f"report burst: {len(a)} accepted, {len(r)} rejected")
        a, r = state.ingest_metrics(_rows(SC / "scenario_b_report_flood/dma_metrics_overlay.csv"), "scenario_b")
        log.append(f"flat SCADA overlay: {len(a)} accepted")
    elif sid == "C":
        doc = json.loads((SC / "scenario_c_stale_pressure/pressure_feed_status.json").read_text(encoding="utf-8"))
        with state.lock:
            state.global_ingest_status = doc.get("global_ingest_status", "degraded")
            for s in doc["sensors"]:
                if s["dma_id"] not in state.known or s["feed_status"] not in ("live", "stale", "offline"):
                    log.append(f"rejected sensor row {s}"); continue
                parse_ts(s["last_live_at"])
                state.sensors[s["dma_id"]] = {"sensor_id": s["sensor_id"], "dma_id": s["dma_id"],
                                              "feed_status": s["feed_status"], "last_live_at": s["last_live_at"]}
                log.append(f"sensor {s['sensor_id']} ({s['dma_id']}) -> {s['feed_status']}, last live {s['last_live_at']}")
            for o in doc.get("dma_metric_overlay", []):
                bad = set(o["data_quality_flags"]) - ingest.FLAG_ENUM
                if o["dma_id"] not in state.known or bad:
                    log.append(f"rejected overlay {o}"); continue
                # flags-only overlay: keep last known values with their ORIGINAL timestamp, only add flags
                state.metric_flag_overrides[o["dma_id"]] = {"flags": o["data_quality_flags"], "applies_at": o["ts"]}
                log.append(f"{o['dma_id']}: flags {o['data_quality_flags']} applied (values kept from last observation)")
            state.version += 1
        state.event("feed_status_changed", global_status=state.global_ingest_status)
    elif sid == "D":
        rows = _rows(SC / "scenario_d_combined_stress/dma_metrics_overlay.csv")
        for row in rows:  # replay in time order, one day at a time
            a, r = state.ingest_metrics([row], "scenario_d")
            q = compute_queue(state)
            it = next(i for i in q["items"] if i["dma_id"] == "DMA-MDP-007")
            log.append(f"{row['ts']}: MDP-007 rank {it['rank']} {it['category']} (priority {it['priority_score']}, conf {it['confidence']})")
    elif sid == "E":
        upd = json.loads((SC / "scenario_e_case_closure/work_order_update.json").read_text(encoding="utf-8"))
        state.advance_clock(pd.Timestamp(upd["closed_at"]))
        res = cases.sync_work_order(state, upd)
        log.append(f"work order merge: {res}")
        a, r = state.ingest_metrics(_rows(SC / "scenario_e_case_closure/dma_metrics_normalize.csv"), "scenario_e")
        log.append(f"normalising metrics: {len(a)} accepted")
    elif sid == "H":
        rows = []
        for h in _rows(DATA_PACK / "samples/holdout_injection.csv"):
            prev = state.metrics[state.metrics["dma_id"] == h["dma_id"]].iloc[-1]
            rows.append({"dma_id": h["dma_id"], "ts": h["ts"], "metered_consumption_kl": str(prev["metered_consumption_kl"]),
                         "night_flow_kl_h": h["night_flow_kl_h"], "inflow_kl": str(prev["inflow_kl"]),
                         "data_quality_flags": "ok", "ground_truth_tag": ""})  # tag withheld from the platform
        a, r = state.ingest_metrics(rows, "holdout_injection")
        log.append(f"holdout rows injected: {len(a)} (ground-truth tags withheld from ranking)")
    if sid not in state.applied_scenarios:
        state.applied_scenarios.append(sid)
    after_q = compute_queue(state)
    after = _summ(after_q)
    diff = []
    for d, a in after.items():
        b = before.get(d, {})
        if any(a[k] != b.get(k) for k in a):
            diff.append({"dma_id": d, "before": b, "after": a})
    METRICS.inc("nrw_scenario_replays_total", {"scenario": sid})
    state.event("scenario_replayed", scenario=sid, changed=len(diff))
    return {"scenario": sid, "description": DESCR[sid], "log": log, "as_of": after_q["as_of"], "changes": diff,
            "banner": after_q.get("banner")}
