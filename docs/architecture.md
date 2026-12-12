# Architecture

## Runtime boundaries

- `app/`: FastAPI, CLI, and future Streamlit entry points. The current `/health` route is process liveness only.
- `core/`: environment configuration, common exceptions/constants, logging, and secret-safe helpers.
- `providers/`: provider protocol plus lazy Groq and deterministic mock adapters. Network calls happen only on explicit Groq `generate` calls.
- `engine/`: future orchestration, deterministic scoring, baseline comparison, regression/drift detection, and specialized evaluators.
- `evaluation/`: future metric and judge contracts, schemas, and replay support. Judges are optional and Groq-oriented.
- `registry/`: future prompt/dataset identities, immutable versions, and content tracking.
- `storage/`: future SQLAlchemy models, repository boundaries, SQLite first and PostgreSQL-compatible persistence; Alembic migrations.
- `observability/`: future traces, metrics, and audit events with sensitive data minimization.
- `security/`: future PII redaction, injection fixtures, and policy rules.
- `human_review/`: future review queue and reviewer decisions.
- `reporting/`: future reproducible JSON/HTML output and templates.
- `budgets/`: future request/token budgets, cost accounting, concurrency and rate controls.
- `alerts/`: future Slack notifications, gated by explicit configuration.
- `tests/`: unit, integration, regression, and security test suites with no real provider calls by default.

## Data flow (planned)

An entry point selects a dataset and prompt version. The runner invokes a configured provider, applies deterministic metrics and optional judge/security/semantic checks, compares results with an explicit baseline, and persists run metadata and findings. Reporting serializes the run; CI exits according to configured quality gates. Each stage should record versions and bounded metadata to support replay.

## Provider and cost policy

The provider protocol avoids coupling evaluation logic to an API vendor. Groq is the primary hosted implementation; mock operation is credential-free. Provider and model selection are explicit; there is no silent paid-provider fallback. Timeouts, retries, concurrency, request count, and token budget are configurable. Health checks make no provider calls.

## Persistence and deployment

Repository interfaces isolate evaluation logic from SQLAlchemy. SQLite supports local work; schema and URL handling should remain PostgreSQL-compatible. Docker runs a non-root user, reads configuration from the environment, and stores data in a mounted volume. Docker is optional for local development.

## Phase 0 status

Only configuration, provider foundations, health API, and scaffolding are implemented. Engine, registry, persistence, dashboard, security analysis, reporting, and quality gates remain pending.
