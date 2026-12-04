# Architecture

![Architecture](architecture.png)

(Mermaid source below renders on GitHub / VS Code.)

```mermaid
flowchart LR
  subgraph Sources
    M[dma_metrics CSV]:::s
    P[pressure_events + feed status JSON]:::s
    W[work_orders]:::s
    R[citizen_reports BN/EN/Banglish]:::s
    X[critical_sites, crews, gazetteer, geojson]:::s
  end
  M & P & W & R & X --> V[Ingest + JSON-schema validation<br/>timestamp / DMA / enum checks]
  V -- invalid rows --> RJ[(ingest_log<br/>reason per row)]
  V --> ST[State: pandas frames<br/>+ generated 28-day history]
  ST --> T[Role 1 Temporal<br/>robust-z, CUSUM, IsolationForest,<br/>billing / demand-surge detectors]
  ST --> H[Role 2 Hydraulic<br/>pressure stress, WO age/SLA,<br/>feed-status confidence]
  ST --> RP[Role 3 Reports NLP<br/>location resolve, TF-IDF dedup,<br/>clusters, credibility]
  ST --> I[Role 4 Impact MCDA<br/>population, critical sites,<br/>loss band, SLA]
  T & H & RP & I --> F{Fusion + policy layer<br/>reliability-weighted evidence<br/>conflict rules P1-P10<br/>confidence caps, review_required<br/>crew capacity}
  F --> Q[Ranked queue<br/>factors, evidence, caveats,<br/>alternatives, next step, BN alert]
  F -. model down .-> FB[Fallback rule ranker<br/>all items review_required]
  Q --> API[FastAPI :8000<br/>/queue /dma /cases /audit /scenarios<br/>/health /ready /metrics /logs]
  API --> UI[Streamlit operator console :8501]
  API <--> DB[(SQLite: cases, audit,<br/>ingest_log, snapshots)]
  DB -. down .-> SNAP[Cached last-good snapshot<br/>read-only mode]
  classDef s fill:#eef,stroke:#88a
```

## Roles

| Role | Method | Output |
|---|---|---|
| **Temporal (NRW anomaly)** | Builds a per-DMA baseline from the last 28 days, excluding artifact-flagged rows. Uses robust z-scores (median/MAD) for night flow, apparent loss, consumption and inflow; one-sided CUSUM for sustained drift and its onset day; and an IsolationForest over standardised features. Named detectors cover **billing artifact** (consumption up, inflow flat, loss negative), **demand surge** (consumption and inflow up together, either against the 28-day baseline or against the prior 3 days), **night-flow uplift**, **loss widening** and **drift**. | score, confidence, patterns, numeric evidence |
| **Hydraulic** | Pressure stress = severity × time decay (12 h half-life, ongoing events are not decayed) × low-kPa bonus. Work-order stress = type weight × (age + SLA pressure + priority). Confidence follows the feed status: live 0.85, stale 0.45, offline 0.30. | score, stale minutes, last_live_at |
| **Reports NLP** | NFKC normalisation and Bangla digits. Language is re-detected (Banglish is often labelled `en`). Complaint concept comes from a BN/EN/Banglish lexicon. Location is resolved in order: hint → landmark → gazetteer alias in the text → polygon or centroid. Ambiguous places such as "Mirpur" go to review. Duplicates are found from explicit `duplicate_of` links plus char 2–4-gram TF-IDF cosine ≥ 0.6 within 3 h and the same DMA (union-find), then grouped into incident clusters. Credibility rewards channel diversity and discounts viral repetition and social-only reports. | unique vs raw counts, clusters, credibility |
| **Impact** | MCDA with these weights: population 0.30, critical sites within 400 m 0.30, water at stake (excess loss band) 0.25, SLA 0.15. | impact score, loss band (never a single number) |

## Fusion

**Likelihood.** Each evidence role gets a reliability r = prior × confidence (priors: temporal 0.45, hydraulic 0.30, reports 0.25).

- likelihood = Σ r·score / Σ r
- If ≥ 2 roles agree, a corroboration bonus is added.
- **priority = likelihood × (0.6 + 0.4 × impact).** Impact can raise urgency but cannot create it.

**Confidence.** Starts as the reliability-weighted mean of role confidences. Penalties apply for conflicting signals (−0.10) and for each missing role (−0.12). Hard caps then apply:

| Condition | Cap |
|---|---|
| Stale or estimated data | 0.60 |
| Offline feed | 0.50 |
| Report-only evidence | 0.55 |

Bands: high ≥ 0.75, medium 0.50–0.75, low < 0.50.

**Policies.** P1–P10 are listed by `GET /policy` and shown on each item:

- report-only → verify first
- billing artifact → meter review
- demand surge
- multi-cause
- corroboration
- stale feed
- offline feed
- role gap
- fallback
- no auto-dispatch

**Crews.** Only crews that are on shift now and `available` are recommended, within `max_jobs_per_shift`. Jobs held by open cases count against capacity. With the Data Pack roster at 18:30, CREW-N1 has capacity 2, and one slot is already held by CASE-0001. The remaining items show "awaiting crew".

## Resilience

| Failure | Behaviour |
|---|---|
| Model layer down | Transparent rule ranker (night flow vs 7-day median, open WOs, raw reports). Every item is review_required, with a red banner. |
| One role down / crashing | The remaining roles are fused. The gap is listed per item, confidence drops 0.12 per missing role, and review is required. |
| DB down | The last good queue snapshot is served read-only. Case writes return 503 with "blocked, not lost". |
| Stale / offline feeds (Scenario C) | Per-DMA confidence caps apply. The last values are kept with their original timestamps, and a global degraded banner is shown. |
| Invalid ingest | Each row is rejected with a reason, stored in `ingest_log`, and visible in the UI and at `/ingest/rejections`. |
| Load spikes | The queue is cached by data version, recomputed single-flight, and the temporal role has its own cache. |
