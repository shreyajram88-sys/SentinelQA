# Development roadmap

## Phase 0 — repository foundation (current)

Acceptance: repository scaffold; isolated Python environment; settings and secret hygiene; mock/Groq provider boundaries; lightweight health route; test/lint setup; CI and Docker foundations; complete scope docs. Python 3.13 environment and dependency installation verified on Windows. Open: Windows Smart App Control blocks some SQLAlchemy and scikit-learn extensions locally, and the Docker build is unverified.

## Phase 1 — deterministic evaluation core

Acceptance: typed dataset and result schemas; dataset and prompt versioning; deterministic runner/metrics; persisted run history; baseline comparison; regression status; paired statistical analysis; JSON/HTML reports; tests on fixed fixtures; no model key required.

## Phase 2 — safety and semantic quality

Acceptance: optional Groq judge with explicit enablement and limits; hallucination/semantic checks with documented limitations; injection regression corpus; PII handling; audit traces; replayable evaluation configuration.

## Phase 3 — quality gates and operations

Acceptance: usable CLI and API workflows; CI gate fails on configured regressions; budgets/rate limiting; category and drift analysis; historical investigation; Slack alerts with safe payloads.

## Phase 4 — human review and dashboard

Acceptance: review queue and adjudication lifecycle; honest dashboard over stored runs; deployment and operational guidance; PostgreSQL migration path validated.
