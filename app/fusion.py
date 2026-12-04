"""Fusion & policy layer: combines the four roles into one ranked, explained queue.

likelihood  = reliability-weighted mean of role scores, where reliability = prior weight x role confidence
              (temporal .45, hydraulic .30, reports .25) + corroboration bonus when >=2 independent roles agree
priority    = likelihood x (0.6 + 0.4 x impact)        (impact can raise but never create urgency)
confidence  = reliability-weighted role confidence, minus penalties for disagreement / missing roles,
              then hard caps for stale (0.60) and offline (0.50) feeds and report-only evidence (0.55)
Policies (conflict handling) are explicit rules in POLICY_RULES and every fired rule is shown to the operator.
Nothing is ever auto-dispatched: the queue *recommends*; a human assigns. review_required forces a
human check before any field action.
"""
import numpy as np, pandas as pd
from .core import POLICY_VERSION, MODEL_VERSION, iso, METRICS
from .roles import temporal, hydraulic, reports, impact

PRIOR = {"temporal": 0.45, "hydraulic": 0.30, "reports": 0.25}
CAP = {"stale": 0.60, "offline": 0.50, "report_only": 0.55}
BAND = [(0.75, "high"), (0.5, "medium"), (0.0, "low")]
POLICY_RULES = {
    "P1_report_only": "Report spike without SCADA/pressure corroboration -> verification-first, review required, confidence cap 0.55",
    "P2_billing_artifact": "Billing/meter batch signature -> route to meter/billing review; physical-loss score suppressed",
    "P3_demand_surge": "Consumption and inflow up together with flat night flow -> demand surge, not loss; priority lowered",
    "P4_multi_cause": "Demand surge AND night-flow uplift -> both causes shown; leak not hidden by the surge",
    "P5_corroboration": ">=2 independent roles agree -> likelihood boost",
    "P6_stale_feed": "Stale/estimated data -> confidence cap 0.60, rank based on last known values, review required",
    "P7_offline_feed": "Offline sensor -> confidence cap 0.50, review required",
    "P8_role_gap": "A role is unavailable -> fuse remaining roles, show the gap, review required",
    "P9_fallback": "Model layer down -> transparent rule-based fallback ranker, every item review required",
    "P10_no_auto_dispatch": "Recommendations only; dispatch needs a named human owner",
}
NEXT_STEP = {
    "physical_loss_suspected": "Night acoustic survey / step test to localise suspected loss; verify before excavation",
    "verification_needed": "Verify first: call back reporters, check live pressure/SCADA, send field check if confirmed",
    "billing_metering_review": "Meter/billing data review (meter audit team, next day shift); no field leak crew",
    "demand_surge": "Monitor demand; check supply schedule; no leak dispatch unless night flow rises",
    "multi_cause": "Acoustic survey for the night-flow rise AND supply review for the demand surge",
    "monitor": "Monitor; no action needed now",
}
ALERT_BN = {
    "physical_loss_suspected": "{name} এলাকায় সম্ভাব্য পানির অপচয় (যাচাই প্রয়োজন)। রাতের প্রবাহ স্বাভাবিকের চেয়ে বেশি। নাইট টিমকে যাচাইয়ের অনুরোধ।",
    "verification_needed": "{name} এলাকায় নাগরিকদের অনেক অভিযোগ এসেছে, কিন্তু সেন্সরে নিশ্চিত হয়নি। আগে যাচাই করুন।",
    "billing_metering_review": "{name}: বিলিং/মিটার ডেটায় অস্বাভাবিকতা। এটি পাইপ লিক নয় বলে মনে হচ্ছে, মিটার অডিট প্রয়োজন।",
    "demand_surge": "{name}: চাহিদা বৃদ্ধি (যেমন গরম আবহাওয়া)। লিকের প্রমাণ নেই, নজরদারি চলছে।",
    "multi_cause": "{name}: চাহিদা বৃদ্ধি এবং রাতের প্রবাহ বৃদ্ধি দুটোই দেখা যাচ্ছে। সম্ভাব্য লিক যাচাই প্রয়োজন।",
    "monitor": "{name}: অস্বাভাবিক কিছু পাওয়া যায়নি।",
}


def band(c):
    return next(b for t, b in BAND if c >= t)


def _fallback(state, as_of):
    """Rule-based ranker used when the model layer is down (no ML, no fusion weights)."""
    now = pd.Timestamp(as_of); m = state.metrics[state.metrics["t"] <= now]
    items = []
    for dma, d in state.dma.iterrows():
        g = m[m["dma_id"] == dma].dropna(subset=["night_flow_kl_h"]).sort_values("t")
        nf_ratio = 0.0
        if len(g) >= 4:
            nf_ratio = g["night_flow_kl_h"].iloc[-1] / g["night_flow_kl_h"].iloc[-8:-1].median() - 1
        wo = state.work_orders; n_wo = int(((wo["dma_id"] == dma) & (wo["status"] != "closed")).sum())
        rp = state.reports; n_rp = int(((rp["dma_id_hint"] == dma) & (rp["t"] > now - pd.Timedelta(hours=6))).sum()) if len(rp) else 0
        s = 0.5 * float(np.clip(nf_ratio / 0.2, 0, 1)) + 0.3 * min(n_wo, 2) / 2 + 0.2 * min(n_rp, 5) / 5
        items.append({"dma_id": dma, "dma_name": d["name"], "priority_score": round(s, 3), "likelihood": None,
                      "impact": None, "confidence": 0.3, "confidence_band": "low", "review_required": True,
                      "category": "verification_needed", "headline": "Fallback rule ranking - needs manual review",
                      "factors": [{"factor": "night_flow_vs_7d_median", "value": round(nf_ratio * 100, 1), "unit": "%", "weight": 0.5},
                                  {"factor": "open_work_orders", "value": n_wo, "weight": 0.3},
                                  {"factor": "reports_6h_raw", "value": n_rp, "weight": 0.2}],
                      "evidence": [f"Night flow {nf_ratio:+.0%} vs 7-day median", f"{n_wo} open work order(s)", f"{n_rp} raw reports (6 h, not de-duplicated)"],
                      "caveats": ["MODEL LAYER DOWN - transparent fallback ranker in use; all items need manual review"],
                      "policies_fired": ["P9_fallback", "P10_no_auto_dispatch"], "next_step": "Manual review by duty engineer",
                      "roles": {}, "role_gaps": ["temporal", "hydraulic", "reports", "impact"], "alternatives": [],
                      "crew_recommendation": None, "alert_bn": None})
    items.sort(key=lambda x: -x["priority_score"])
    for i, it in enumerate(items):
        it["rank"] = i + 1
    return items


_TCACHE = {}


def _cached_temporal(state, as_of):
    """Temporal role only depends on metrics, clock and flag overrides - cache it so report/case traffic
    does not re-run the IsolationForest."""
    key = (len(state.metrics), str(state.metrics["t"].max()), str(as_of), repr(sorted(state.metric_flag_overrides.items())))
    if key not in _TCACHE:
        _TCACHE.clear(); _TCACHE[key] = temporal.run(state, as_of)
    return _TCACHE[key]


def compute_queue(state):
    with state.lock:
        as_of = state.as_of
        if state.faults.get("model_down"):
            METRICS.inc("nrw_fallback_rankings_total")
            return {"as_of": iso(as_of), "mode": "fallback", "policy_version": POLICY_VERSION, "model_version": "fallback-rules-1.0",
                    "items": _fallback(state, as_of), "review_reports": [], "report_details": [],
                    "global_ingest_status": state.global_ingest_status, "banner": "Model layer unavailable - fallback rule ranker; manual review required"}
        down = state.faults.get("role_down")
        roles, gaps = {}, []
        runners = {"temporal": lambda: _cached_temporal(state, as_of), "hydraulic": lambda: hydraulic.run(state, as_of)}
        for name, fn in runners.items():
            if down == name:
                gaps.append(name); continue
            try:
                roles[name] = fn()
            except Exception as e:  # a crashing role never takes the queue down
                gaps.append(name); state.event("role_error", role=name, error=str(e)[:200])
        review, details = [], []
        if down == "reports":
            gaps.append("reports")
        else:
            try:
                roles["reports"], review, details = reports.run(state, as_of)
            except Exception as e:
                gaps.append("reports"); state.event("role_error", role="reports", error=str(e)[:200])
        if down == "impact":
            gaps.append("impact")
        else:
            roles["impact"] = impact.run(state, as_of, roles.get("temporal", {}))
        items = [_fuse_one(state, dma, roles, gaps) for dma in state.dma.index]
    items.sort(key=lambda x: (-x["priority_score"], -x["confidence"]))
    for i, it in enumerate(items):
        it["rank"] = i + 1
    _allocate_crews(state, items)
    for it in items:
        METRICS.gauge("nrw_dma_priority_score", it["priority_score"], {"dma": it["dma_id"]})
        METRICS.gauge("nrw_dma_confidence", it["confidence"], {"dma": it["dma_id"]})
    return {"as_of": iso(as_of), "mode": "fused" if not gaps else "degraded_roles", "policy_version": POLICY_VERSION,
            "model_version": MODEL_VERSION, "role_gaps": gaps, "items": items, "review_reports": review,
            "report_details": details, "global_ingest_status": state.global_ingest_status, "policy_rules": POLICY_RULES,
            "banner": (f"Role(s) unavailable: {', '.join(gaps)} - ranking fused from remaining roles" if gaps else
                       ("Ingest degraded - some feeds stale/offline; affected DMAs show capped confidence"
                        if state.global_ingest_status != "ok" else None))}


def _fuse_one(state, dma, roles, gaps):
    name = state.dma.loc[dma, "name"]
    R = {k: v[dma] for k, v in roles.items() if dma in v}
    t, h, r, im = R.get("temporal"), R.get("hydraulic"), R.get("reports"), R.get("impact")
    fired, caveats, alternatives = [], [], []
    tpat = set(t["patterns"]) if t else set()
    # ---- likelihood
    num = den = 0.0
    for k in PRIOR:
        if k in R:
            rel = PRIOR[k] * R[k]["confidence"]
            num += rel * R[k]["score"]; den += rel
    likelihood = num / den if den else 0.0
    agreeing = [k for k in PRIOR if k in R and R[k]["score"] >= 0.35]
    if len(agreeing) >= 2:
        likelihood = min(1.0, likelihood + 0.1 * (len(agreeing) - 1)); fired.append("P5_corroboration")
    # strongest single physical signal should not be diluted to nothing by quiet roles
    if t and t["score"] >= 0.6:
        likelihood = max(likelihood, 0.75 * t["score"])
    # ---- category & conflict policies
    category = "monitor"
    r_score = r["score"] if r else 0.0
    t_score = t["score"] if t else 0.0
    h_press = h["signals"]["pressure_component"] if h else 0.0
    if t and "billing_artifact" in tpat:
        category = "billing_metering_review"; fired.append("P2_billing_artifact")
        likelihood = min(likelihood, 0.25)
        alternatives.append("Physical leak considered and de-prioritised: inflow flat while billed consumption jumped")
    elif t and "demand_surge" in tpat and "night_flow_uplift" in tpat:
        category = "multi_cause"; fired.append("P4_multi_cause")
        alternatives.append("Demand surge alone considered: does not explain the night-flow rise (night use is low-demand)")
    elif t and "demand_surge" in tpat:
        category = "demand_surge"; fired.append("P3_demand_surge"); likelihood *= 0.6
        alternatives.append("Physical leak considered: night flow flat, so surge is the more likely cause")
    elif t_score >= 0.4 or (t_score >= 0.25 and h and h["score"] >= 0.4):
        category = "physical_loss_suspected"
        alternatives.append("Billing artifact ruled out: inflow moved with the loss, not only metered consumption")
        if t and "demand_surge" not in tpat:
            alternatives.append("Demand surge ruled out: night flow rose without a matching daytime demand rise")
    if r_score >= 0.35 and t_score < 0.25 and h_press < 0.4 and category in ("monitor", "demand_surge"):
        category = "verification_needed"; fired.append("P1_report_only")
        alternatives.append("Real outage vs viral repetition: reports de-duplicated; SCADA/pressure flat -> verify before dispatch")
    # ---- confidence
    cnum = cden = 0.0
    for k in PRIOR:
        if k in R:
            cnum += PRIOR[k] * R[k]["confidence"]; cden += PRIOR[k]
    conf = cnum / cden if cden else 0.2
    if t and r and r_score >= 0.35 and t_score < 0.2:
        conf -= 0.1; caveats.append("Signals conflict: citizen reports high while metrics flat")
    for g in gaps:
        conf -= 0.12
    if gaps:
        fired.append("P8_role_gap"); caveats.append(f"Role(s) unavailable: {', '.join(gaps)} - fused from remaining evidence")
    flags = set(t["signals"].get("flags", [])) if t else set()
    feed = h["signals"]["feed_status"] if h else "live"
    if "P1_report_only" in fired:
        conf = min(conf, CAP["report_only"])
    if flags & {"stale", "estimated", "interpolated"} or feed == "stale":
        conf = min(conf, CAP["stale"]); fired.append("P6_stale_feed")
        caveats.append("Data stale/estimated: rank uses last known values; do not treat as current")
    if feed == "offline":
        conf = min(conf, CAP["offline"]); fired.append("P7_offline_feed")
    conf = float(np.clip(conf, 0.05, 0.95))
    imp = im["score"] if im else 0.5
    priority = likelihood * (0.6 + 0.4 * imp)
    if category == "billing_metering_review":
        priority = min(priority, 0.3)
    review_required = bool(conf < 0.6 or category in ("verification_needed", "billing_metering_review", "multi_cause")
                           or gaps or "P6_stale_feed" in fired or "P7_offline_feed" in fired)
    fired.append("P10_no_auto_dispatch")
    for k in R:
        caveats += R[k]["caveats"]
    factors = []
    for k in PRIOR:
        if k in R:
            factors.append({"factor": f"{k}_evidence", "score": round(R[k]["score"], 3), "role_confidence": round(R[k]["confidence"], 2),
                            "weight": PRIOR[k], "contribution": round(PRIOR[k] * R[k]["confidence"] * R[k]["score"] / den, 3) if den else 0})
    factors.append({"factor": "impact_multiplier", "score": round(imp, 3), "weight": "x(0.6+0.4*impact)",
                    "contribution": round(0.6 + 0.4 * imp, 3)})
    headline = {"physical_loss_suspected": "Suspected physical loss - needs verification",
                "verification_needed": "Unusual report pattern - verify first",
                "billing_metering_review": "Billing/metering artifact suspected - not a leak signal",
                "demand_surge": "Demand surge - monitor", "multi_cause": "Demand surge plus night-flow rise - suspected loss needs verification",
                "monitor": "No unusual pattern"}[category]
    evidence = []
    for k in ("temporal", "hydraulic", "reports", "impact"):
        if k in R:
            evidence += [f"[{k}] {e}" for e in R[k]["evidence"]]
    return {"dma_id": dma, "dma_name": name, "zone": state.dma.loc[dma, "zone_code"],
            "lat": float(state.dma.loc[dma, "centroid_lat"]), "lon": float(state.dma.loc[dma, "centroid_lon"]),
            "priority_score": round(float(priority), 3), "likelihood": round(float(likelihood), 3), "impact": round(float(imp), 3),
            "confidence": round(conf, 2), "confidence_band": band(conf), "review_required": review_required,
            "category": category, "headline": headline, "factors": factors, "evidence": evidence,
            "caveats": list(dict.fromkeys(caveats)), "policies_fired": list(dict.fromkeys(fired)),
            "alternatives": alternatives, "next_step": NEXT_STEP[category],
            "alert_bn": ALERT_BN[category].format(name=name), "role_gaps": gaps,
            "patterns": sorted(set().union(*[set(R[k]["patterns"]) for k in R])) if R else [],
            "roles": {k: {"score": round(v["score"], 3), "confidence": round(v["confidence"], 2), "patterns": v["patterns"],
                          "signals": v["signals"]} for k, v in R.items()}}


def _allocate_crews(state, items):
    """Recommend (never dispatch) crews respecting shift and capacity. Only crews on shift now are usable."""
    now = pd.Timestamp(state.as_of)
    cr = state.crews.copy()
    cr["t0"] = pd.to_datetime(cr["shift_start"], utc=True); cr["t1"] = pd.to_datetime(cr["shift_end"], utc=True)
    avail = cr[(cr["status"] == "available") & (cr["t0"] <= now) & (cr["t1"] >= now)]
    cap = {c["crew_id"]: int(c["max_jobs_per_shift"]) for _, c in avail.iterrows()}
    try:  # jobs already held by open cases count against capacity
        held = state.db.execute("SELECT dma_id, assigned_to FROM cases WHERE status IN ('assigned','acknowledged','in_progress')").fetchall()
    except Exception:
        held = []
    held_dmas = {}
    for dma, a in held:
        for cid in list(cap):
            if a and cid in a:
                cap[cid] -= 1; held_dmas[dma] = cid
    needs_field = {"physical_loss_suspected", "multi_cause", "verification_needed"}
    for it in items:
        if it["dma_id"] in held_dmas:
            it["crew_recommendation"] = {"crew_id": held_dmas[it["dma_id"]], "status": "already assigned via open case"}
        elif it["category"] in needs_field and it["priority_score"] >= 0.2:
            pick = next((c for c, n in cap.items() if n > 0 and avail.set_index("crew_id").loc[c, "crew_type"] == "acoustic_survey"), None)
            if pick and it["category"] != "verification_needed":
                cap[pick] -= 1
                it["crew_recommendation"] = {"crew_id": pick, "status": "recommended (human must confirm)",
                                             "capacity_left": cap[pick]}
            elif it["category"] == "verification_needed":
                it["crew_recommendation"] = {"crew_id": None, "status": "desk verification first (call-back, SCADA check); field crew only if confirmed"}
            else:
                it["crew_recommendation"] = {"crew_id": None, "status": ("awaiting crew - on-shift acoustic capacity is used up; queue for next shift"
                                             if len(avail) else "no crew on shift in current roster - escalate to duty manager")}
        elif it["category"] == "billing_metering_review":
            it["crew_recommendation"] = {"crew_id": "CREW-D3", "status": "next day shift (meter audit team, off shift now)"}
        else:
            it["crew_recommendation"] = None
