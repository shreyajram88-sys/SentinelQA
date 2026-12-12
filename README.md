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

Entry points call shared services, which use immutable domain models, a provider layer with budget and retry controls, and SQLAlchemy storage. The evaluation engine that ties them together is not built yet. See [architecture](docs/architecture.md).

## Technology stack

Python 3.13, Pydantic Settings, FastAPI/Uvicorn, Groq (optional at runtime), SQLAlchemy/Alembic, SciPy, scikit-learn, pytest, Ruff, and Streamlit/Plotly. Local deterministic and mock-provider workflows do not require a Groq key. Dashboard libraries and heavyweight semantic/DeepEval integrations are intentionally kept in `requirements-optional.txt`; install only the integrations you plan to use.

## Repository structure

The application is one package in `src/sentinelqa/`. `tests/`, `docs/`, `datasets/`, `prompts/`, `scripts/` and `.github/` hold verification, documentation, inputs and CI. Package-by-package status is in [architecture](docs/architecture.md).

## Windows setup

Install Python 3.13 from python.org or another trusted source, and ensure the `py` launcher or `python` is on PATH. Docker is optional. From PowerShell:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements-dev.txt
python -m pip install --no-deps -e .
Copy-Item .env.example .env
```

If PowerShell execution policy blocks activation, do not change system policy; invoke `.venv\Scripts\python.exe` directly instead. On Windows machines with Smart App Control enabled, some unsigned compiled extensions (seen with SQLAlchemy and scikit-learn) may be blocked from loading with `An Application Control policy has blocked this file`. SQLAlchemy and scikit-learn are pinned to releases verified to load.

## Configuration

Copy `.env.example` to `.env` and set only the values needed for your workflow. Never commit `.env`. `GROQ_API_KEY` is optional for mock and deterministic workflows; live Groq use must be explicitly enabled and budgeted. Configure `GROQ_MODEL` for a model currently available to your account; no model is assumed permanent. Settings are validated when the corresponding execution boundary needs them.

## Testing and linting

```powershell
.venv\Scripts\python.exe -m pytest --cov
.venv\Scripts\python.exe -m ruff check .
.venv\Scripts\python.exe -m ruff format --check .
.venv\Scripts\python.exe -m mypy
```

Tests block network connections and never call a model API.

## Run the health endpoint

```powershell
.venv\Scripts\python.exe -m sentinelqa db upgrade
.venv\Scripts\python.exe -m uvicorn sentinelqa.api.main:app --reload
Invoke-RestMethod http://127.0.0.1:8000/health
```

The liveness endpoint does not contact Groq or inspect downstream dependencies.

## Groq provider

The mock provider is the default and needs no credentials. Set `PROVIDER=groq`, `GROQ_API_KEY` and `GROQ_MODEL` to use Groq. There is no paid-provider fallback. Retries, timeout, concurrency, rate, request, token and cost limits are configured in `.env`. Cost is reported only if you supply prices.

## Security practices

Secrets are environment supplied, never logged, and excluded from Git and Docker build context. Keep `.env` local, use secret stores in deployment, restrict logging of prompts and outputs, and enable planned PII redaction before storing sensitive evaluation data. Review third-party dependencies before production use.

## Development status

The foundation is in place: versioned domain models, provider controls, persistence with migrations and run records. **SentinelQA cannot yet run an evaluation.** See the [roadmap](docs/development_roadmap.md).

## Known limitations

- No evaluators, regression detection, reports, dashboard or quality gates yet.
- PII redaction is not implemented; response content is not stored by default.
- The Groq adapter is tested only against a fake client.
- The Docker image and GitHub Actions workflows have not been run.
