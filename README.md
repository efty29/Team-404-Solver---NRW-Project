# NRW Command Platform — Water Loss & Leak Prioritization

**Team 404 Solver · NeuraHack 2026 Final**

This is a decision-support platform for a water utility's night operations room. It brings together:

- DMA flow metrics
- pressure events and sensor feed status
- work orders
- citizen reports in Bangla, English and Banglish
- critical sites
- crew rosters

From these it produces a **ranked, explained queue of DMAs that need attention**, with a confidence level on every item. Operators then run each item through a **case workflow** (assign → acknowledge → start → resolve/escalate), and every step is audited.

> **Guardrails.** The platform only shows *suspected* loss and *unusual* patterns. It never proves illegal use. It never changes billing, service or valves, and it never dispatches crews by itself. When data is stale, missing or conflicting, it lowers confidence and asks for human review.

## Login (two portals)

| Role | Email | Password | Lands on |
|---|---|---|---|
| **Admin / control room** | `admin@nrw.gov.bd` | `Admin@2026` | Full command console (queue, map, DMA detail, cases, citizen inbox, scenarios, system) |
| **Citizen user (demo)** | `user@nrw.demo` | `User@2026` | Citizen Water Portal: report no water / low pressure / leak / dirty water for their area |

Change them with the env vars `ADMIN_EMAIL`, `ADMIN_PASSWORD`, `USER_EMAIL` and `USER_PASSWORD`. Passwords are stored only as salted PBKDF2 hashes in `state/portal.sqlite`.

**Citizen → control room flow.** A citizen submits a report, which is stored in `portal_reports` as *pending*. The admin can then use the **Citizen portal** tab to:
1. **Download the reports as CSV.** The CSV uses the exact `citizen_reports` schema, so it can be re-uploaded through Ingest.
2. **Ingest pending reports.** They go through the same validation, NLP de-duplication and fusion as every other source, and the ranking refreshes.

The portal never asks for names or phone numbers, and phone numbers typed into the free text are redacted.

## Quick start

### Option A: Docker (recommended)
```bash
docker compose up --build
# UI  -> http://localhost:8501
# API -> http://localhost:8000/docs   (OpenAPI)
```

### Option B: no Docker (Windows)
```bat
run.bat
```
This creates a `.venv`, installs `requirements.txt`, and opens the API and UI in two windows.
On Linux or macOS, use `./run.sh`.

### Tests, validation and load test
```bash
pytest -q                                   # 15 API tests: scenarios, workflow, faults, ingest
python validate.py                          # writes docs/VALIDATION.md (19 acceptance checks + studies)
python loadtest/run_loadtest.py --users 25 --duration 30   # writes docs/LOADTEST_RESULTS.md
python loadtest/run_loadtest.py --users 25 --duration 20 --reads-only --append
```

## What is where

| Path | Purpose |
|---|---|
| `app/ingest.py` | Schema validation using the Data Pack JSON schemas, plus timestamp and DMA checks. Rejected rows are logged with reasons. |
| `app/generator.py` | Extended labelled history: 28 synthetic days per DMA, anchored on real rows and marked `source=generated`. |
| `app/roles/temporal.py` | **Role 1.** Robust z-score, CUSUM drift and IsolationForest. Separates billing artifacts and demand surges from leaks. |
| `app/roles/hydraulic.py` | **Role 2.** Pressure stress, work-order ageing and SLA. Confidence depends on the feed status. |
| `app/roles/reports.py` | **Role 3.** Bangla/English/Banglish NLP: location resolution, de-duplication (char TF-IDF), incident clusters, credibility. |
| `app/roles/impact.py` | **Role 4.** MCDA scoring of population, critical sites, water at stake (as a band) and SLA. |
| `app/fusion.py` | Reliability-weighted fusion, conflict policies P1–P10, confidence caps, crew capacity, Bangla alert drafts, fallback ranker. |
| `app/cases.py` | Case state machine, review guard, work-order merge (Scenario E), audit. |
| `app/scenarios.py` | Replays scenarios A–E and the holdout (H) through the same ingest path, with a before/after diff. |
| `app/main.py` | FastAPI: queue, DMA detail, ingest, cases, audit (JSON/CSV), scenarios, faults, `/health`, `/ready`, `/metrics`, `/logs`. |
| `app/portal.py` | Accounts (admin/user, PBKDF2 hashes, server-side sessions) and the citizen complaint store. |
| `ui/app.py` | Login, then a citizen portal or the admin console. The console has six tabs: Queue (with clickable pattern highlight) + map, DMA detail (donut and bar charts), Cases & audit, Citizen portal inbox, Scenarios & ingest, System & resilience. |
| `docs/` | Architecture, data note, responsible design, validation, load test, observability, demo script. |

## Rubric map

| Rubric item | Where |
|---|---|
| Intelligence + fusion (25) | 4 roles + fusion policy (`docs/ARCHITECTURE.md`); evidence in `docs/VALIDATION.md` |
| Operator app + case workflow (20) | `ui/app.py`, `app/cases.py`; review guard; audit export |
| Ingest + scenarios (15) | `app/ingest.py`, Scenarios tab or `POST /scenarios/{A-E,H}/replay`; rejected-row log |
| Resilience (15) | System tab fault toggles: model down, one role down, DB down, stale feeds (Scenario C), invalid ingest |
| Deploy / observability / load test (15) | `docker-compose.yml`, `/health`, `/ready`, `/metrics` (Prometheus), JSON logs with PII redaction, `docs/LOADTEST_RESULTS.md` |
| Docs (10) | `docs/*`; AI-assistance disclosure in `docs/RESPONSIBLE_DESIGN.md` |

The simulated ops clock starts at `2025-12-01T18:30Z`, the evening in the Data Pack. It moves forward as newer data is ingested.
