"""ROLE 1 - Temporal / NRW anomaly.

Per DMA, compares the latest observation with that DMA's own baseline (prior 28 days, extended
history included, artifact-flagged rows excluded):
  * robust z-score of night flow (median / MAD)      -> night-flow uplift
  * one-sided CUSUM on standardised night flow       -> sustained drift + onset day
  * apparent loss = inflow - metered consumption      -> loss widening vs baseline
  * IsolationForest on per-DMA standardised features  -> learned multivariate anomaly score
Distinguishes look-alikes:
  * billing_batch artifact: consumption up, inflow flat, apparent loss negative -> NOT physical loss
  * demand surge (heat): consumption and inflow up together, night flow flat     -> NOT physical loss
Confidence drops for stale / estimated / interpolated flags, old observations, or short history.
"""
import numpy as np, pandas as pd
from sklearn.ensemble import IsolationForest

ARTIFACT_FLAGS = {"billing_batch", "stale", "estimated", "interpolated"}
_IF_CACHE = {}


def _robust(series):
    med = float(np.median(series))
    mad = float(np.median(np.abs(series - med))) * 1.4826
    return med, max(mad, abs(med) * 0.02, 1e-6)


def _cusum(z, k=0.5, h=4.0):
    s, onset, alarm_at = 0.0, None, None
    for i, v in enumerate(z):
        s_new = max(0.0, s + v - k)
        if s == 0 and s_new > 0:
            onset = i
        s = s_new
        if s > h and alarm_at is None:
            alarm_at = i
    return s, onset, alarm_at


def _features(df_dma, base):
    """Per-row standardised features relative to the DMA baseline."""
    nf_m, nf_s = _robust(base["night_flow_kl_h"].values)
    loss = (base["inflow_kl"] - base["metered_consumption_kl"]).values
    l_m, l_s = _robust(loss)
    c_m, c_s = _robust(base["metered_consumption_kl"].values)
    i_m, i_s = _robust(base["inflow_kl"].values)
    f = pd.DataFrame({
        "nf_z": (df_dma["night_flow_kl_h"] - nf_m) / nf_s,
        "loss_z": ((df_dma["inflow_kl"] - df_dma["metered_consumption_kl"]) - l_m) / l_s,
        "cons_z": (df_dma["metered_consumption_kl"] - c_m) / c_s,
        "inflow_z": (df_dma["inflow_kl"] - i_m) / i_s,
    })
    return f.clip(-15, 15), dict(nf_m=nf_m, nf_s=nf_s, l_m=l_m, l_s=l_s, c_m=c_m, i_m=i_m)


def _isolation_model(metrics):
    """Fit once per data version on all clean baseline rows (all DMAs, standardised per DMA)."""
    key = (len(metrics), str(metrics["t"].max()))
    if key in _IF_CACHE:
        return _IF_CACHE[key]
    feats = []
    for dma, g in metrics.groupby("dma_id"):
        clean = g[~g["flags"].str.contains("|".join(ARTIFACT_FLAGS))].dropna(subset=["inflow_kl"])
        if len(clean) < 8:
            continue
        f, _ = _features(clean, clean)
        feats.append(f)
    X = pd.concat(feats).values
    model = IsolationForest(n_estimators=200, contamination=0.02, random_state=0).fit(X)
    _IF_CACHE.clear(); _IF_CACHE[key] = model
    return model


def run(state, as_of):
    m = state.metrics
    m = m[m["t"] <= pd.Timestamp(as_of)]
    model = _isolation_model(m)
    out = {}
    for dma in state.dma.index:
        g = m[m["dma_id"] == dma].sort_values("t")
        res = {"role": "temporal", "dma_id": dma, "score": 0.0, "confidence": 0.3, "patterns": [], "evidence": [],
               "caveats": [], "signals": {}}
        obs = g.dropna(subset=["metered_consumption_kl", "night_flow_kl_h", "inflow_kl"])
        if obs.empty:
            res["caveats"].append("no metric observations"); out[dma] = res; continue
        last = obs.iloc[-1]
        last_flags = set(str(last["flags"]).split("|"))
        base = obs[(obs["t"] < last["t"].normalize()) & (obs["t"] >= last["t"] - pd.Timedelta(days=28))]
        base = base[~base["flags"].apply(lambda f: bool(set(f.split("|")) & ARTIFACT_FLAGS))]
        if len(base) < 5:
            res["caveats"].append("baseline too short"); out[dma] = res; continue
        f, b = _features(obs.tail(10), base)
        z = f.iloc[-1]
        nf_pct = (last["night_flow_kl_h"] / b["nf_m"] - 1) * 100
        loss_now = last["inflow_kl"] - last["metered_consumption_kl"]
        loss_pct = (loss_now / b["l_m"] - 1) * 100 if b["l_m"] > 0 else 0.0
        cons_pct = (last["metered_consumption_kl"] / b["c_m"] - 1) * 100
        inflow_pct = (last["inflow_kl"] / b["i_m"] - 1) * 100
        # CUSUM over last 7 days of standardised night flow
        recent = obs[obs["t"] > last["t"] - pd.Timedelta(days=7)]
        zs = ((recent["night_flow_kl_h"] - b["nf_m"]) / b["nf_s"]).values
        cus, onset, alarm = _cusum(zs)
        onset_day = recent.iloc[onset]["t"].strftime("%Y-%m-%d") if onset is not None else None
        iso_score = float(-model.score_samples(f.iloc[[-1]].values)[0])  # higher = more anomalous
        iso_pct = float(np.clip((iso_score - 0.45) / 0.25, 0, 1))

        billing = ("billing_batch" in last_flags) or (loss_now < 0 and cons_pct > 15 and abs(inflow_pct) < 3)
        prev3 = obs[obs["t"] < last["t"]].tail(3)
        cons_3d = (last["metered_consumption_kl"] / prev3["metered_consumption_kl"].median() - 1) * 100 if len(prev3) else 0.0
        inflow_3d = (last["inflow_kl"] / prev3["inflow_kl"].median() - 1) * 100 if len(prev3) else 0.0
        # demand surge: either vs 28d baseline with flat night flow, or a fresh day-scale jump in both
        # consumption and inflow (the latter can co-exist with a leak -> multi-cause)
        demand = (cons_pct > 4 and inflow_pct > 4 and z["nf_z"] < 3 and abs(loss_pct) < 25) or \
                 (cons_3d > 5 and inflow_3d > 4 and cons_pct > 5 and not (loss_now < 0))
        nf_up = z["nf_z"] >= 3 and nf_pct >= 5
        loss_up = z["loss_z"] >= 3 and loss_pct >= 20 and not billing
        drift = alarm is not None and z["nf_z"] >= 1.5  # drift must still be present in the latest reading

        if billing:
            res["patterns"].append("billing_artifact")
            res["evidence"].append(f"Metered consumption {cons_pct:+.0f}% vs 28d baseline while inflow {inflow_pct:+.1f}% "
                                   f"-> apparent loss {loss_now:.0f} kL/day (negative): billing/metering artifact signature")
        if demand and not billing:
            res["patterns"].append("demand_surge")
            res["evidence"].append(f"Consumption {cons_pct:+.0f}% vs 28d ({cons_3d:+.0f}% vs prior 3 days) and inflow {inflow_pct:+.0f}% "
                                   f"({inflow_3d:+.0f}% vs prior 3 days) rose together; "
                                   f"night flow z={z['nf_z']:.1f} -> demand surge (e.g. heat) component")
        if nf_up:
            res["patterns"].append("night_flow_uplift")
            res["evidence"].append(f"Night flow {last['night_flow_kl_h']:.1f} kL/h = {nf_pct:+.0f}% vs 28d baseline "
                                   f"{b['nf_m']:.1f} (robust z={z['nf_z']:.1f})")
        if loss_up:
            res["patterns"].append("apparent_loss_widening")
            res["evidence"].append(f"Apparent loss {loss_now:.0f} kL/day vs baseline {b['l_m']:.0f} ({loss_pct:+.0f}%)")
        if drift:
            res["patterns"].append("sustained_drift")
            res["evidence"].append(f"CUSUM alarm on night flow (statistic {cus:.1f} > 4.0); drift began ~{onset_day}")

        phys = 0.0
        if not billing:
            phys = max(np.clip((z["nf_z"] - 2) / 6, 0, 1), np.clip((z["loss_z"] - 2) / 8, 0, 1) * 0.9,
                       0.6 if drift else 0.0)
            phys = 0.75 * phys + 0.25 * iso_pct if phys > 0 else 0.15 * iso_pct
        if demand and not nf_up:
            phys *= 0.4
        score = float(np.clip(phys, 0, 1))

        conf = 0.9
        age_h = (pd.Timestamp(as_of) - last["t"]).total_seconds() / 3600
        override = state.metric_flag_overrides.get(dma)
        eff_flags = set(last_flags) | (set(override["flags"]) if override else set())
        if eff_flags & {"stale"}:
            conf -= 0.35; res["caveats"].append(
                f"Metrics flagged stale (flags applied {override['applies_at'] if override else last['ts']}); showing last known reading from {last['ts']}")
        if eff_flags & {"estimated", "interpolated"}:
            conf -= 0.15; res["caveats"].append("Latest metric values are estimated/interpolated")
        if billing:
            conf -= 0.05
        if age_h > 36:
            conf -= 0.25; res["caveats"].append(f"Latest metric observation is {age_h:.0f} h old")
        n_real = int((base["source"] == "original").sum())
        if n_real < 3:
            conf -= 0.1; res["caveats"].append(f"Baseline mostly generated history ({n_real} real days of {len(base)})")
        res.update(score=score, confidence=float(np.clip(conf, 0.1, 0.95)))
        res["signals"] = {k: round(float(v), 2) for k, v in dict(
            night_flow=last["night_flow_kl_h"], night_flow_baseline=b["nf_m"], night_flow_pct=nf_pct, nf_z=z["nf_z"],
            apparent_loss=loss_now, loss_baseline=b["l_m"], loss_pct=loss_pct, consumption_pct=cons_pct,
            inflow_pct=inflow_pct, consumption_vs_3d_pct=cons_3d, inflow_vs_3d_pct=inflow_3d, cusum=cus, isolation_score=iso_pct).items()}
        res["signals"].update(last_obs_ts=last["ts"], flags=sorted(eff_flags), baseline_days=len(base),
                              baseline_real_days=n_real, billing_artifact=bool(billing), demand_surge=bool(demand),
                              excess_loss_kl_day=round(float(max(loss_now - b["l_m"], 0)), 1),
                              loss_noise_kl_day=round(float(b["l_s"]), 1))
        out[dma] = res
    return out
