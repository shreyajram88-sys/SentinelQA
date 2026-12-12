# SentinelQA

SentinelQA is a modular quality and regression testing platform for LLM powered applications. It compares prompt or application versions against versioned golden datasets and is designed to surface quality, safety, semantic, and operational regressions before release.

## Why LLM regression detection matters

Model output can change when prompts, models, retrieval data, or application code changes. Conventional unit tests rarely catch changes in correctness, groundedness, safety, latency, or cost. SentinelQA is intended to make those changes reproducible and reviewable through versioned evaluation runs and CI quality gates.

## Feature roadmap

### P0 — core

- LLM evaluation engine and golden dataset management
- Prompt registry and versioning
- Baseline comparison and regression detection
- Statistical significance testing
- CI/CD quality gates
- HTML and JSON evaluation reporting

### P1 — advanced

- Hallucination and semantic regression detection
- Prompt injection and security regression testing
- Human review, failure clustering, and evaluation replay
- LLM tracing and observability
- Cost protection, API budgets, and PII detection/redaction

Supporting scope includes category analysis, dataset drift, historical tracking, failure investigation, Slack alerts, a provider-ready design with Groq as the primary hosted provider, and CLI, API, GitHub Actions, and dashboard execution modes. See [requirements](docs/requirements.md) for the complete scope.

## Architecture overview

FastAPI and CLI entry points call a future orchestration engine. The engine will use provider interfaces, versioned prompt and dataset registries, deterministic metrics, optional Groq judging, and pluggable storage/reporting. SQLite is the initial local database target; SQLAlchemy boundaries are intended to permit PostgreSQL. See [architecture](docs/architecture.md).

## Technology stack

Python 3.13, Pydantic Settings, FastAPI/Uvicorn, Groq (optional at runtime), SQLAlchemy/Alembic, SciPy, scikit-learn, pytest, Ruff, and Streamlit/Plotly. Local deterministic and mock-provider workflows do not require a Groq key. Dashboard libraries and heavyweight semantic/DeepEval integrations are intentionally kept in `requirements-optional.txt`; install only the integrations you plan to use.

## Repository structure

`app/` contains API, CLI, and dashboard entry points; `core/` owns config, logging, and security primitives; `engine/`, `evaluation/`, and `providers/` contain the evaluation boundaries; `registry/` and `storage/` own versioning and persistence; `observability/`, `security/`, `human_review/`, `reporting/`, `alerts/`, and `budgets/` are planned supporting subsystems. `tests/`, `docs/`, `.github/`, and `scripts/` hold verification, design records, CI, and local utilities.

## Windows setup

Install Python 3.13 from python.org or another trusted source, and ensure the `py` launcher or `python` is on PATH. Docker is optional. From PowerShell:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements-dev.txt
Copy-Item .env.example .env
```

If PowerShell execution policy blocks activation, do not change system policy; invoke `.venv\Scripts\python.exe` directly instead. On Windows machines with Smart App Control enabled, some unsigned compiled extensions (seen with SQLAlchemy and scikit-learn) may be blocked from loading with `An Application Control policy has blocked this file`.

## Configuration

Copy `.env.example` to `.env` and set only the values needed for your workflow. Never commit `.env`. `GROQ_API_KEY` is optional for mock and deterministic workflows; live Groq use must be explicitly enabled and budgeted. Configure `GROQ_MODEL` for a model currently available to your account; no model is assumed permanent. Settings are validated when the corresponding execution boundary needs them.

## Testing and linting

With the project environment installed:

```powershell
.venv\Scripts\python.exe -m pytest
.venv\Scripts\ruff.exe check .
.venv\Scripts\ruff.exe format --check .
```

Tests must use mocks and must not make external model calls.

## Run the health endpoint

```powershell
.venv\Scripts\python.exe -m uvicorn app.main:app --reload
Invoke-RestMethod http://127.0.0.1:8000/health
```

The liveness endpoint does not contact Groq or inspect downstream dependencies.

## Groq provider

The Groq adapter is an optional hosted provider and requires `GROQ_API_KEY` only when instantiated for a live request. There is no paid-provider fallback. Retries, timeout, concurrency, request count, and token budget are configured centrally. Phase 0 makes no model requests.

## Security practices

Secrets are environment supplied, never logged, and excluded from Git and Docker build context. Keep `.env` local, use secret stores in deployment, restrict logging of prompts and outputs, and enable planned PII redaction before storing sensitive evaluation data. Review third-party dependencies before production use.

## Development status

Phase 0 establishes repository, configuration, provider/API interfaces, tests, CI, container scaffolding, and documentation. It does not implement the evaluation engine, regression gates, dashboard, migrations, or production deployment. No evaluation results or coverage claims are implied.

## Known limitations

Python is not currently available in the inspected shell, so a local virtual environment, dependency installation, pytest, Ruff, and runtime API verification could not be performed. Docker is also unavailable. These are environment limitations; Docker remains optional. Future evaluation and regression modules are explicitly pending.

