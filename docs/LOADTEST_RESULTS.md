# Load test results

- Target: `http://127.0.0.1:8000` · 25 concurrent virtual users · 30s · mixed traffic (reads, valid ingest, deliberately invalid ingest)
- Total requests: **2000** · throughput **66.2 req/s** · server errors (5xx / transport): **0 (0.00%)**
- Overall latency ms: p50 **297**, p95 **955**, p99 **1429**

| endpoint | n | mean ms | p50 | p95 | p99 | max | errors |
|---|---|---|---|---|---|---|---|
| GET /cases | 210 | 221 | 172 | 618 | 698 | 707 | 0 |
| GET /dma/{id} | 499 | 516 | 466 | 1155 | 1517 | 1806 | 0 |
| GET /health | 194 | 212 | 183 | 486 | 697 | 709 | 0 |
| GET /metrics | 88 | 192 | 168 | 428 | 509 | 612 | 0 |
| GET /queue | 810 | 424 | 359 | 1067 | 1432 | 1685 | 0 |
| POST /ingest/citizen_reports | 128 | 242 | 211 | 451 | 650 | 661 | 0 |
| POST /ingest/dma_metrics (invalid) | 71 | 247 | 206 | 463 | 600 | 695 | 0 |

Invalid-ingest requests return HTTP 200 with every row rejected and logged (expected behaviour, not an error).


## Run

- Target: `http://127.0.0.1:8000` · 25 concurrent virtual users · 20s · traffic (reads only)
- Total requests: **3994** · throughput **198.8 req/s** · server errors (5xx / transport): **0 (0.00%)**
- Overall latency ms: p50 **118**, p95 **194**, p99 **239**

| endpoint | n | mean ms | p50 | p95 | p99 | max | errors |
|---|---|---|---|---|---|---|---|
| GET /cases | 459 | 115 | 113 | 156 | 175 | 246 | 0 |
| GET /dma/{id} | 1120 | 159 | 154 | 227 | 268 | 320 | 0 |
| GET /health | 400 | 110 | 110 | 145 | 180 | 230 | 0 |
| GET /metrics | 219 | 112 | 111 | 145 | 159 | 176 | 0 |
| GET /queue | 1796 | 112 | 110 | 150 | 182 | 249 | 0 |

Invalid-ingest requests return HTTP 200 with every row rejected and logged (expected behaviour, not an error).
