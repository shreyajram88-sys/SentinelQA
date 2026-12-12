# Architecture

## Layers

```
entry points   api/  cli/  dashboard/ (planned)
                        |
composition      bootstrap.py
                        |
services         services/   (catalog, runs; depends on ports, not on SQLAlchemy)
                  |                        |
domain           domain/     pure immutable models and hashing
                  |                        |
adapters         providers/  budgets/      storage/
```

Dependency rule: `domain/` imports only `core.exceptions` and Pydantic. `services/` imports
`domain/` and its own repository protocols (`services/ports.py`). `bootstrap.py` is the only
place that wires services to concrete storage.

## Packages under `src/sentinelqa/`

| Package | State |
|---|---|
| `core/` | Settings, logging, exceptions, secret masking |
| `domain/` | Dataset, prompt, generation and run models |
| `providers/` | Contract, mock, Groq adapter, resilient wrapper, factory |
| `budgets/` | Request, token and cost budget; rate limiter; cost estimate |
| `services/` | Catalog and run lifecycle |
| `storage/` | SQLAlchemy models, repositories, Alembic migrations |
| `api/` | Liveness route only |
| `cli/` | `db upgrade` only |
| `engine/`, `evaluation/`, `security/`, `human_review/`, `observability/`, `reporting/`, `alerts/`, `dashboard/` | Placeholders for planned features |

## Versioning and reproducibility

Datasets and prompts are immutable and identified by name plus the SHA-256 of their canonical
JSON. Case order does not change a dataset hash. A run stores both hashes, the provider, model,
evaluator versions, parameters and seed. Loading a stored version re-checks its hash.

## Provider controls

Adapters make exactly one call and raise a sanitized `ProviderError`. `ResilientProvider` adds,
in one place: an in-memory cache (temperature 0 only), request, token and cost budgets, rate and
concurrency limits, and bounded retries with backoff. It returns a `GenerationResult` carrying
text, usage, latency, model identity, attempts and error. A `Retry-After` longer than the
maximum backoff fails immediately. There is no fallback between providers.

`build_provider` creates a new budget and cache each time, so build one per evaluation run.

## Persistence

SQLite by default. The schema uses portable types for a later PostgreSQL move, which has not
been tested. Apply migrations with `python -m sentinelqa db upgrade`. Response text and score
detail are not stored unless `STORE_RESPONSE_CONTENT=true`. Datasets and prompts are stored in
full, so keep sensitive data out of them until PII redaction exists.

## Data flow (planned)

An entry point selects dataset and prompt versions; the Phase 2 runner renders each case, calls
the provider, applies evaluators, records results and compares them with a baseline. Reporting
and CI gates consume the stored run.
