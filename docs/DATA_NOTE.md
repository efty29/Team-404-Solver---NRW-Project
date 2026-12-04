# Data note

## Sources used (all from the organiser Data Pack)

- `samples/`: dma_master (8 DMAs), dma_metrics (17 rows), citizen_reports (5), work_orders (4), pressure_events (3), critical_sites (5), crews (5), landmark_gazetteer (8), dma_boundaries.geojson (2 polygons), holdout_injection (2), invalid_ingest (6 bad rows).
- `scenarios/` A–E overlays and JSON docs.
- `schemas/*.schema.json` are used **as-is** for validation.

## Conventions applied

Timestamps are UTC. The local time shown is UTC+6 only.

| Quantity | Definition / handling |
|---|---|
| `night_flow_kl_h` | Daily minimum flow. |
| Apparent loss | `inflow_kl − metered_consumption_kl`. Negative values come from billing-batch artifacts and are **not** treated as physical loss. |
| Flags-only overlays (Scenario C) | The last observed values are kept with their original timestamp. Flags are added, which lowers confidence. |
| `"null"`, empty strings | Treated as missing. A bad `dma_id_hint` on a report is dropped (location is then resolved another way) rather than rejecting the whole report. |
| Idempotency | Re-ingesting the same key replaces the old row and does not duplicate it. Keys are `dma_id+ts` for metrics, `report_id` for reports and `wo_id` for work orders. |

## Extended labelled history (required)

There are only 1–4 real days per DMA, which is too few for a baseline. So `app/generator.py` creates **28 days before each DMA's first real row**:

- It is anchored on the first `ok` real observation.
- It has a weekly profile: Friday −4%, Saturday −2.5%.
- It adds Gaussian noise: consumption 1.5%, loss ratio 6%, night flow 2.5% (night flow is capped below inflow/24).
- Generated rows carry `source="generated"`, flag `ok` and `ground_truth_tag = none`. The seed is fixed (2026), so the history is reproducible.

The UI marks generated points, and the temporal role reports how many baseline days are real. If fewer than 3 are real, confidence drops by 0.10.

## Labels

`ground_truth_tag` is **never read by any role or by fusion**. `tests/test_platform.py::test_ground_truth_not_used` proves this: removing the tags leaves the ranking unchanged. Tags are used only in `validate.py`.

## Known limitations

- The generated history is smoother than real SCADA data.
- Only 8 labelled rows exist.
- Crew shifts are known only for the evening of 2025-12-01.
- Polygons exist for only 2 DMAs; other DMAs fall back to their centroid within 1.2 km.
- Report volumes are small, so credibility weights are heuristic.
