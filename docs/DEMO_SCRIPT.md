# Demo script (7–8 minutes)

Before the demo, open `http://localhost:8501` and press **Reset to baseline** on the Scenarios tab.

## 1. Queue (1 min)

1. GUL-014 is ranked #1 as "Suspected loss", with confidence 0.81 (high). Open "Explain a queue item" and show:
   - the factor bars;
   - priority = likelihood × impact;
   - evidence: night flow +18% (z=6.7), CUSUM drift since 11-29, pressure event PE-4401, WO-8831 aged 14 days, the clinic and school nearby, and the loss band 35–39 kL/day;
   - "alternatives considered" (billing and demand ruled out);
   - the Bangla alert draft.
2. Crew: CREW-N1 is already on CASE-0001. MDP-007 takes its second slot, and the rest show "awaiting crew".

## 2. Scenario B: report flood (judge may pick B) (1.5 min)

1. Replay B. In the diff table, DHN-003 goes monitor → **Verify first**, with confidence 0.55 and review required.
2. Open DMA detail for DHN-003. Ten reports become 5 unique posts and 2 clusters. Point out:
   - the Bangla, English and Banglish texts;
   - the language relabels;
   - reports with no hint resolved through the landmark field.
3. The ranking stays below GUL-014 because SCADA is flat.
4. On the Cases tab, open a case for DHN-003 and try to assign CREW-N1. The request is **blocked (review guard)**. Tick the review box, enter a reviewer name, and the assignment goes through. Show the audit trail.

## 3. Scenario C: stale pressure (judge may pick C) (1.5 min)

1. Reset, then replay C. A **degraded banner** appears.
2. GUL-014 confidence drops 0.81 → 0.47 (stale + estimated). MDP-007 drops 0.76 → 0.44 (offline). DHN-003 is unchanged because its feed is live.
3. Each item now has review_required. Caveats show "last live 14:32 (238 min ago)" and "rank uses last known values".
4. System tab: the sensor feed table and `nrw_sensor_live` in `/metrics`.

## 4. Scenario E: case closure (1 min)

1. Replay E. WO-8831 is merged by id (closed, leak_repaired) and the owner role is kept.
2. CASE-0001 is auto-resolved by `system:wo-sync`, and both steps are audited.
3. GUL-014 drops to monitor. Export the audit as CSV.

## 5. Resilience (1 min)

On the System tab, apply each fault in turn:

1. **Model down**: the fallback rule ranker takes over with a red banner, and every item needs review.
2. **Role down (temporal)**: the remaining roles are fused and the gap is shown on every item.
3. **DB down**: a cached snapshot is served read-only, and case actions return 503.
4. Upload `invalid_ingest.csv` on the Scenarios tab: 6/6 rows are rejected with reasons and logged.

## 6. Ops & evidence (1 min)

Show:

- `/metrics`
- the structured logs
- `docs/LOADTEST_RESULTS.md` (0 errors, latency percentiles)
- `docs/VALIDATION.md` (19/19 checks, 8/8 labelled rows, injection study with its honest caveat)
- `pytest -q` (15 passed)

Bonus: replay A (billing → meter review, not a leak), D (leak + heat → multi-cause; the surge does not hide the leak) and H (holdout: BRD-005 flagged, UTT-011 not).

## 0. Opening: two portals (1 min)

1. Log in as the citizen (`user@nrw.demo` / `User@2026`) and submit a "low pressure" report for an area. Point out that the portal asks for no name and no phone number.
2. Log out, then log in as the admin (`admin@nrw.gov.bd` / `Admin@2026`).
3. On the **Citizen portal** tab, show the pending report, download the CSV (it uses the citizen_reports schema), then press **Ingest pending**. The report now feeds the Reports NLP role.
4. On the Queue tab, click a pattern button (for example "Suspected loss"). The matching rows flash and the rest dim.
