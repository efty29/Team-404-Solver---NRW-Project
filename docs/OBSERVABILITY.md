# Observability

| Endpoint | What it gives |
|---|---|
| `GET /health` | Liveness and uptime. Used by the docker-compose healthcheck. |
| `GET /ready` | DB status, active faults, ingest status, ops clock, policy and model versions, applied scenarios, and per-sensor feed status. |
| `GET /metrics` | Prometheus text format (see the table below). |
| `GET /logs?n=100` | Tail of the structured JSON log (`state/app.log`; also written to stdout, so `docker compose logs api` works). |
| `GET /events` | Platform event timeline: baseline loads, ingests, replays, fault changes, role errors. |

## Metrics exposed by `/metrics`

| Metric | Labels / meaning |
|---|---|
| `nrw_http_requests_total` | route, method, status |
| `nrw_http_request_seconds` | Histogram, by route |
| `nrw_queue_compute_seconds` | Time to recompute the queue |
| `nrw_ingest_rows_total` | entity, result (accepted / rejected) |
| `nrw_audit_events_total` | Audit rows written |
| `nrw_case_transitions_total` | Case state changes |
| `nrw_scenario_replays_total` | Scenario replays |
| `nrw_fallback_rankings_total` | Times the fallback ranker was used |
| `nrw_snapshot_served_total` | Times the cached snapshot was served |
| `nrw_dma_priority_score` | Per DMA |
| `nrw_dma_confidence` | Per DMA |
| `nrw_sensor_live` | Per sensor |
| `nrw_fault_active` | Per fault |
| `nrw_uptime_seconds` | Process uptime |

## Logs

Each log line is JSON: `ts`, `level`, `logger`, `msg`, plus fields. Every HTTP line carries a `request_id`, which is also returned in the `x-request-id` header. PII is redacted before writing.

## Alerting suggestions

Prometheus rules for production:

- `nrw_fault_active == 1` for 5 min
- the rate of `nrw_ingest_rows_total{result="rejected"}` above 10% of accepted rows
- `nrw_sensor_live == 0` for 30 min
- p95 of `nrw_http_request_seconds` above 1 s
