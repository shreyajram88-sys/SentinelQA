# Architecture

## Layers

```
entry points   api/  cli/  dashboard/ (planned)
                        |
workflows        workflows.py, loading.py
                        |
composition      bootstrap.py
                        |
services         services/   (catalog, runs; depends on ports, not on SQLAlchemy)
                  |                        |
domain           domain/     pure immutable models and hashing
                  |                        |
adapters         providers/  budgets/      storage/
```

Dependency rule: `domain/` imports only `core.exceptions` and Pydantic. `engine/` works on domain objects and the provider contract, with no storage access. `services/` imports
`domain/` and its own repository protocols (`services/ports.py`). `bootstrap.py` is the only
place that wires services to concrete storage.

## Packages under `src/sentinelqa/`

| Package | State |
|---|---|
| `core/` | Settings, logging, exceptions, secret masking |
| `domain/` | Dataset, prompt, generation, run, suite and comparison models |
| `providers/` | Contract, mock, Groq adapter, resilient wrapper, factory |
| `budgets/` | Request, token and cost budget; rate limiter; cost estimate |
| `engine/` | Evaluators, runner, scoring, compatibility checks, threshold detector, pairing, statistics, measurement gates, drift detector |
| `services/` | Catalog, run lifecycle, evaluation and baselines |
| `loading.py`, `workflows.py` | Strict file loading; file-to-report workflows |
| `reporting/` | JSON report (with its `explanation` block) and the HTML report |
| `storage/` | SQLAlchemy models, repositories, Alembic migrations |
| `api/` | Liveness route only |
| `cli/` | `db upgrade`, `run`, `compare`, `demo` |
| `evaluation/`, `security/`, `human_review/`, `observability/`, `alerts/`, `dashboard/` | Placeholders only: modules with no implementation, for planned features |
| `engine/failure_clusterer.py`, `hallucination_detector.py`, `semantic_evaluator.py`, `security_evaluator.py` | Placeholders for planned features |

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

## Data flow

`workflows.py` loads the files and builds the provider. `EvaluationService` registers the
dataset and prompt, records the run, lets `engine/runner.py` execute every case, stores each
result and the metrics, and on request compares the run with a baseline. Reports are built
from the stored records.
