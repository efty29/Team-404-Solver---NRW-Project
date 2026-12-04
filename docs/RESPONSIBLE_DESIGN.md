# Responsible design note

## What the platform will not do

- **No verdicts about people.** Outputs say *suspected loss*, *unusual pattern* or *needs verification*. `illegal_connection_review` exists only as a work-order review category. There is no model that accuses a customer or address.
- **No automatic actions.** Nothing changes billing, cuts service or operates valves. Crew suggestions are *recommendations*. Every dispatch needs a named human actor, and that actor is recorded in the audit trail.
- **No false certainty.**
  - Stale, estimated, offline or conflicting data caps confidence at 0.60, 0.50 or 0.55 and sets `review_required`.
  - A case built from a review-required item **cannot be assigned to a field crew** until a named reviewer confirms the human review (HTTP 409 otherwise).
  - Loss is shown as a band, never as an exact number.
- **Viral ≠ true.** A report flood without SCADA or pressure corroboration becomes "verify first" (Scenario B). Duplicates are removed, and single-channel social bursts are discounted.

## Fairness and equity

Ranking uses physical evidence and impact (population, clinics, schools, hospitals). It does not use neighbourhood wealth or billing revenue. Demand surges (for example, heat) are not treated as wrongdoing. Ambiguous locations are sent to a person to resolve; the platform does not guess them.

## Privacy and security

- Logs are structured JSON. Phone numbers, e-mails and long ID numbers are redacted (`core.redact`).
- The operator identities in the seed data are synthetic.
- There are no hard-coded secrets. An optional `ADMIN_TOKEN` comes from the environment and protects `/admin/faults` and `/reset`.
- All inputs are validated:
  - Pydantic models with patterns and lengths for the API.
  - JSON schemas, timestamp checks and DMA checks for ingest.
  - A 5 MB upload limit.
- The containers run as a non-root user.

## Accounts and access

- There are two roles:
  - **admin**: control room.
  - **user**: citizen.
- Passwords are salted PBKDF2-SHA256 hashes (200k iterations), and sessions are random server-side tokens that expire after 8 hours.
- The citizen inbox, its CSV export and the portal ingest are admin-only (HTTP 403 for users).
- **Limitation:** the operational endpoints (queue, cases, scenarios, faults) are protected only by the UI login in this demo. In production every endpoint would require a token, with finer roles (coordinator / crew lead / analyst).

## Accountability

Every case transition, work-order merge and system resolution is written to the `audit` table with: who, when, from→to, and a note. It can be exported as CSV. Policy and model versions are attached to every queue response.

## AI-assistance disclosure

The team used AI coding assistants (including Claude) to help write code and documentation. The design choices, tests and validation results were reviewed and run by the team. No organiser test data or labels were used to tune behaviour beyond the published Data Pack, and the ground-truth tags are excluded from ranking.
