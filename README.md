# SentinelQA

SentinelQA is a regression-testing tool for LLM prompts. It runs a prompt against a versioned golden dataset, scores the answers with deterministic evaluators, compares the run with a stored baseline using paired statistical tests (with optional latency, token and cost gates), and writes JSON and HTML reports. Hallucination, semantic, safety and PII checks are planned, not implemented: see [Known limitations](#known-limitations) and [requirements](docs/requirements.md).

## Windows setup

Install Python 3.13 from python.org or another trusted source, and ensure the `py` launcher or `python` is on PATH. Docker is optional. From PowerShell:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements-dev.txt -c constraints.txt
python -m pip install --no-deps -e .
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

The last line copies the example settings to `.env` only if you do not already have one, so an existing `.env` is never overwritten.

`constraints.txt` pins the versions that CI uses (Linux, Python 3.13). It is not a cross-platform lock file: pip applies it on Windows as well, and ignores pins for packages that it does not install there. Only Python 3.13 is supported.

If PowerShell execution policy blocks activation, do not change system policy; invoke `.venv\Scripts\python.exe` directly instead. On Windows machines with Smart App Control enabled, some unsigned compiled extensions (seen with SQLAlchemy) may be blocked from loading with `An Application Control policy has blocked this file`. SQLAlchemy is pinned to a release verified to load.

## Try it (no API key)

After the setup above, from the project root:

```powershell
.venv\Scripts\python.exe -m sentinelqa demo
```

The demo inputs ship inside the package, so it also works from any folder once SentinelQA is installed.

It evaluates a support-message classifier, saves a baseline, re-runs the same prompt (PASS) and then a deliberately degraded one (REGRESSION). Reports go to `reports/demo/`, the database to `data/demo.db`. The model is a scripted mock that follows the category guide in the prompt, so it shows the workflow, not how a real model would behave.

## Start your own evaluation

An installed SentinelQA provides the `sentinelqa` command; `python -m sentinelqa` does the same.

```powershell
sentinelqa init
sentinelqa run --dataset evals/dataset.json --prompt evals/prompt.json --suite evals/suite.json --set-baseline main
```

`init` writes a small working example into `evals/` and never overwrites a file. Edit `evals/prompt.json` and run again with `--baseline main` to compare. The [quickstart](docs/quickstart.md) explains each step.

## Use the gate in another repository

`sentinelqa gate` compares a prompt file with the same file at a Git revision and exits 1 on a confirmed regression. As a GitHub Actions step:

```yaml
on: pull_request
jobs:
  prompt-gate:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0 # the gate reads the base revision from this clone
      - uses: shreyajram88-sys/SentinelQA@main
        with:
          prompt: evals/prompt.json
          dataset: evals/dataset.json
          suite: evals/suite.json
```

By default it uses the offline mock, a scripted keyword classifier that suits the `init` example but not other prompts. Judging a real prompt needs a real model: `provider: groq`, with `GROQ_API_KEY` and `GROQ_MODEL` in the job's environment, which spends your quota. The action needs a Linux or macOS runner; it is tested on Linux only. See the [command reference](docs/cli.md#gate-compare-with-a-git-revision).

## Build and verify the wheel

`pip install -e .` (see the setup above) is for development: Python imports the package straight from `src/`. To check that the *built package* works on its own, build a wheel, install it into a clean environment and use it from there:

```powershell
.venv\Scripts\python.exe scripts\verify_wheel.py
.venv\Scripts\python.exe scripts\verify_wheel.py --installed-tests
```

The script builds the wheel from a copy of the sources (with the pinned `setuptools==84.2.1`), creates a fresh virtual environment in a temporary folder outside the repository, and installs the wheel there with `constraints.txt` (not editable). It then runs everything with `python -I` from an empty directory and checks the metadata, that every module is imported from the new environment and not from the checkout, the command line, the database migrations, the offline mock demo and the failure paths. With `--installed-tests` it also runs the repository's tests against the installed wheel, from a copy of `tests/` that has no `src/` directory. The temporary files are removed at the end. `--wheel FILE` verifies an existing wheel instead of building one, and `--keep` keeps the temporary folder.

The same check is available as an opt-in test, off by default because it is slow. It runs the script with `--installed-tests`:

```powershell
$env:SENTINELQA_VERIFY_WHEEL = "1"
.venv\Scripts\python.exe -m pytest tests/integration/test_installed_wheel.py -rP
```

- It also reads the wheel file itself (the "wheel contents" step): the wheel must contain `sentinelqa/py.typed` and `sentinelqa/storage/migrations/script.py.mako`, and have exactly one `RECORD`. Every `RECORD` row must name a file that is in the wheel, with a matching SHA-256 hash and size, and `RECORD` must list itself with empty hash and size fields. A duplicate file, or a file in the wheel that `RECORD` does not list, fails the check. A failure names the file and the mismatch. Signatures are not checked. The checking code has fast tests in `tests/integration/test_installed_wheel.py` that build small wheels and need no network.
- It needs network access to the package index, for the build backend and the dependencies. It needs no API key and makes no model call: the demo uses the mock provider.
- On one Windows machine the script took about 1 minute, and about 5 minutes with `--installed-tests`. These are single measurements, not guarantees.
- To build only a wheel, use a folder outside the repository: `python -m pip wheel --no-deps -w <folder> .`. The build can leave `build/` and `*.egg-info` folders in the repository. Both are ignored by git.
- The `wheel` job in the `tests` workflow runs this check on GitHub: see the [CI gate guide](docs/ci_gates.md#the-wheel-job).

## Documentation

- [Quickstart](docs/quickstart.md): evaluate your own prompt step by step, with the mock provider and an isolated database.
- [Command-line reference](docs/cli.md): every command and option, exit codes and where files go.
- [Suite guide](docs/suites.md): evaluators, the policy and the mock behaviour.
- [Report guide](docs/reports.md): the JSON and HTML reports and how to read them.
- [CI gate guide](docs/ci_gates.md): what the pull request workflows check, how to read their results and how to run the gate locally.
- [Methodology](docs/evaluation_methodology.md): file formats, how verdicts are decided, statistics and privacy.
- [Architecture](docs/architecture.md): layers, packages and data flow.
- [Requirements](docs/requirements.md): the target scope and the status of each item.
- [Roadmap](docs/development_roadmap.md): phases and what is done.
- [Security design](docs/security_design.md): the security and privacy principles. PII protection is planned, not implemented.

## Run the bundled example evaluation

This example uses the repository's own fixture files (`datasets/golden/customer_support.json`, `prompts/customer_classifier/` and `suites/customer_support.json`), not files of yours. From the project root:

```powershell
$py = ".venv\Scripts\python.exe"
& $py -m sentinelqa run --provider mock --dataset datasets/golden/customer_support.json --prompt prompts/customer_classifier/baseline.json --suite suites/customer_support.json --set-baseline main
& $py -m sentinelqa run --provider mock --dataset datasets/golden/customer_support.json --prompt prompts/customer_classifier/degraded.json --suite suites/customer_support.json --baseline main
$runId = "paste the run id printed by the second command"
& $py -m sentinelqa compare --run $runId --baseline main
```

`--provider mock` makes sure that no real model is used, whatever your settings say. The run id is on the first line of the second command's output (`run <id> [...]`).

What to expect:

- The first command exits `0` and prints `baseline saved: main`.
- The second exits `1` with a REGRESSION: the degraded prompt is worse on purpose.
- The third repeats that comparison from the stored run without calling a model, and also exits `1`.
- Running the first command again stops with `baseline already exists: main` and exit code `3`. Use another name (`--set-baseline example2` in the first command and `--baseline example2` in the second), or add `--replace` to the first command, which lets a run that passes overwrite the existing baseline.

Results go to the default database, `data\sentinelqa.db`, and the reports to `reports\`. Both are relative to the current directory and ignored by Git. Unlike the quickstart, this example does not isolate its database: it stores a baseline named `main` in your normal database. The meaning of every exit code is in the [command-line reference](docs/cli.md#exit-codes).

## Evaluate your own files

To evaluate your own prompt, dataset and suite, follow the [quickstart](docs/quickstart.md). It builds a small example from scratch, in its own folder and database, and shows each step. The [suite guide](docs/suites.md) describes the suite format, and the dataset and prompt formats are in the [methodology](docs/evaluation_methodology.md#inputs).

## Why LLM regression detection matters

Model output can change when prompts, models, retrieval data, or application code changes. Conventional unit tests rarely catch changes in correctness, groundedness, safety, latency, or cost. SentinelQA is intended to make those changes reproducible and reviewable through versioned evaluation runs and CI quality gates.

## Feature roadmap

These lists are the target scope, not what exists today. The authoritative implementation status of each item is the table in [requirements](docs/requirements.md#status).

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

The CLI calls shared services, which combine immutable domain models, deterministic evaluators, a provider layer with budget and retry controls, and SQLAlchemy storage. See [architecture](docs/architecture.md).

## Technology stack

**Used by the current code**

- Python 3.13, Pydantic and Pydantic Settings (domain models, strict loading, configuration).
- SQLAlchemy and Alembic (storage and migrations), with SQLite by default.
- NumPy (bootstrap resampling; the other statistics use the standard library), and Tenacity (provider retries).
- FastAPI and Uvicorn, for the `/health` endpoint only.
- The Groq SDK, for the optional Groq provider. No test or workflow calls Groq.
- Development: pytest and pytest-cov, httpx (tests), Ruff and mypy.

The mock-provider workflows need no API key.

## Repository structure

The application is one package in `src/sentinelqa/`. `tests/`, `docs/`, `datasets/`, `prompts/`, `scripts/` and `.github/` hold verification, documentation, inputs and CI. Package-by-package status is in [architecture](docs/architecture.md).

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

## Groq provider and cost limits

The mock provider is the default. It needs no API key and makes no network calls. Groq is optional: set `PROVIDER=groq` (or pass `--provider groq`) together with `GROQ_API_KEY` and `GROQ_MODEL`. There is no fallback to another provider. The Groq adapter is tested only against a fake client; no test in this repository calls Groq.

Retries, timeout, concurrency, rate limit and the budgets below are set in `.env`:

- `MAX_EVALUATION_REQUESTS` and `EVALUATION_TOKEN_BUDGET` limit every run. The token limit uses an estimate until real usage is reported.
- `MAX_COST_USD` works only when prices are configured (`GROQ_INPUT_COST_PER_MILLION` and `GROQ_OUTPUT_COST_PER_MILLION`). Without prices no cost is calculated and it has no effect. Even with prices it is checked against spend already recorded, before each call, so treat it as approximate and not as a guaranteed ceiling.
- `COST_PROTECTION_ENABLED=false` turns off all three budgets.

Cost is reported only if you supply prices.

## Local models with Ollama (free)

[Ollama](https://ollama.com) runs a model on your own computer: no API key, no charge, and prompts stay on the machine. Install it, download a model with `ollama pull <model>`, set `OLLAMA_MODEL` to that model's name and pass `--provider ollama`.

- Only an Ollama server on this computer is accepted. Ollama's cloud models are refused by name, and SentinelQA asks Ollama whether a model is forwarded elsewhere before it sends a prompt.
- Token and request budgets still apply. A larger dataset may need a higher `EVALUATION_TOKEN_BUDGET`.
- `OLLAMA_TIMEOUT_SECONDS` is 300 by default, because the first call also loads the model.
- Real models vary between runs. Compare a prompt with itself first to see how much.
- The adapter is tested only against a simulated server so far.

## Keep a baseline in Git

`sentinelqa baseline export main --output evals/baseline.json` writes a saved baseline to one file. In another checkout or in CI, `sentinelqa baseline import evals/baseline.json` loads it, and `sentinelqa run ... --baseline main` compares with it, without running the old prompt again. The file holds the dataset, the prompt and the scores, but never model answers. This repository keeps [its own](baselines/customer_support.json). See the [command reference](docs/cli.md#baseline-keep-a-baseline-in-a-file).

## Security practices

- **Secrets.** Keep `.env` local: it is excluded from Git and from the Docker build context. Use a secret store in deployment. The Groq key is held as a secret value in settings, and provider errors are sanitized so that they do not carry request content. That is not a guarantee that a key can never reach a log, so do not log settings or requests yourself.
- **No PII protection.** PII detection and redaction are not implemented. No setting enables it.
- **Stored data.** Datasets and prompts are stored in the database in plaintext, and the database is not encrypted. What is stored and what appears in reports is set out in the [privacy section of the methodology](docs/evaluation_methodology.md#privacy). Keep sensitive data out of datasets and prompts.
- Review third-party dependencies before production use.

## Development status

SentinelQA runs deterministic evaluations, stores them, compares a run with a baseline and writes JSON and HTML reports. A regression needs a drop beyond the suite's tolerance and an exact McNemar test on paired cases. See the [roadmap](docs/development_roadmap.md) and [methodology](docs/evaluation_methodology.md).

## Known limitations

- Reports show confidence intervals for the overall pass rate and for each evaluator, not for categories. Small datasets give weak statistical evidence.
- No LLM judge, hallucination, semantic or security checks, and no PII redaction.
- No dashboard, and the API offers only a health check.
- The demo uses a scripted mock, not a language model.
- The Groq and Ollama adapters are tested only against simulated services.
- The Docker image is built and smoke-tested on GitHub Actions only; it is not published or deployed anywhere. The `tests` workflow, which has `test`, `wheel` and `docker` jobs, runs on pushes and pull requests, and the `evaluation-foundation` workflow runs on pull requests only, not after a merge. Its regression gate covers two prompts with the mock provider, so it says nothing about a real model. It was shown to pass and to fail on pull requests; see the [CI gate guide](docs/ci_gates.md).
- The Docker image is the API server. It has no datasets, prompts or suites besides the example files inside the package.
