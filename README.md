# SentinelQA

[![tests](https://github.com/shreyajram88-sys/SentinelQA/actions/workflows/tests.yml/badge.svg)](https://github.com/shreyajram88-sys/SentinelQA/actions/workflows/tests.yml)

**Did that prompt change make the answers worse?** SentinelQA runs a prompt against a set of questions with known answers, compares the result with an earlier version, and fails the build when the drop is statistically confirmed.

| Link | What it is |
|---|---|
| [Web page](https://shreyajram88-sys.github.io/SentinelQA/) | A one-page showcase with a real result. Nothing to install |
| [Video](https://shreyajram88-sys.github.io/SentinelQA/video/how_it_works.mp4) | How it works, step by step (70 seconds, no sound) |
| [Release 1.0.0](https://github.com/shreyajram88-sys/SentinelQA/releases/tag/v1.0.0) | The version to install, with its notes |

## See how it works

[![Animation in six steps: a prompt is shortened, both versions answer the same 40 questions, 10 answers become wrong, the report says REGRESSION, the offline demo runs, and the GitHub Action checks pull requests](docs/video/how_it_works.gif)](https://shreyajram88-sys.github.io/SentinelQA/video/how_it_works.mp4)

*Click the animation to open the video, which you can pause. Steps 1 to 4 show a real result from a local model. Step 5 is the offline demo, which uses a scripted stand-in for a model.*

![SentinelQA report with a REGRESSION verdict: the pass rate fell from 100% to 75%, with 10 newly failing cases out of 40](docs/sample_report/real_model_regression.png)

*A real result. Cutting most of a prompt's category guide made a local model (`qwen3.5:4b`) fail 10 of 40 questions it had answered correctly before. The [case study](docs/case_study.md) has the details, the limits and the runs that did not prove anything.*

- **Evidence, not a feeling.** Each question is compared with itself across the two versions, using an exact McNemar test and confidence intervals. If the evidence is too thin, it says so.
- **Free and offline by default.** The demo and the tests need no API key. Real models can run locally with Ollama, or through Groq.
- **Made for pull requests.** A command and a GitHub Action compare a prompt with its version in Git.
- **Readable reports.** HTML for people, JSON for programs. Model answers are not stored unless you ask.

## How it works

```mermaid
flowchart LR
    A[Prompt] --> C[Run every question]
    B[Questions with known answers] --> C
    C --> D[Score the answers]
    D --> E[Compare with the baseline]
    E --> F[PASS, REGRESSION or INCONCLUSIVE]
    F --> G[Report and exit code]
```

The code is typed Python in one package: immutable domain models, deterministic evaluators, providers behind a budget and retry layer, and SQLAlchemy storage. See the [architecture](docs/architecture.md).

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
      - uses: actions/checkout@v6
        with:
          fetch-depth: 0 # the gate reads the base revision from this clone
      - uses: shreyajram88-sys/SentinelQA@v1
        with:
          prompt: evals/prompt.json
          dataset: evals/dataset.json
          suite: evals/suite.json
```

By default it uses the offline mock, a scripted keyword classifier that suits the `init` example but not other prompts. Judging a real prompt needs a real model: `provider: groq`, with `GROQ_API_KEY` and `GROQ_MODEL` in the job's environment, which spends your quota. The action needs a Linux or macOS runner; it is tested on Linux only. See the [command reference](docs/cli.md#gate-compare-with-a-git-revision).

## Keep a baseline in Git

`sentinelqa baseline export main --output evals/baseline.json` writes a saved baseline to one file. In another checkout or in CI, `sentinelqa baseline import evals/baseline.json` loads it, and `sentinelqa run ... --baseline main` compares with it, without running the old prompt again. The file holds the dataset, the prompt and the scores, but never model answers. This repository keeps [its own](baselines/customer_support.json). See the [command reference](docs/cli.md#baseline-keep-a-baseline-in-a-file).

## Local models with Ollama (free)

[Ollama](https://ollama.com) runs a model on your own computer: no API key, no charge, and prompts stay on the machine. Install it, download a model with `ollama pull <model>`, set `OLLAMA_MODEL` to that model's name and pass `--provider ollama`.

- Only an Ollama server on this computer is accepted. Ollama's cloud models are refused by name, and SentinelQA asks Ollama whether a model is forwarded elsewhere before it sends a prompt.
- Token and request budgets still apply. A larger dataset may need a higher `EVALUATION_TOKEN_BUDGET`.
- `OLLAMA_TIMEOUT_SECONDS` is 300 by default, because the first call also loads the model.
- Real models vary between runs. Compare a prompt with itself first to see how much.
- Thinking is turned off for models that support it, because it would use up a short answer limit.
- Choose a model that can do the task. On the bundled example `qwen3.5:4b` answered all 16 cases correctly and `llama3.2:1b` only 2: see the [case study](docs/case_study.md).

## Groq provider and cost limits

The mock provider is the default. It needs no API key and makes no network calls. Groq is optional: set `PROVIDER=groq` (or pass `--provider groq`) together with `GROQ_API_KEY` and `GROQ_MODEL`. There is no fallback to another provider. The Groq adapter is tested only against a fake client; no test in this repository calls Groq.

Retries, timeout, concurrency, rate limit and the budgets below are set in `.env`:

- `MAX_EVALUATION_REQUESTS` and `EVALUATION_TOKEN_BUDGET` limit every run. The token limit uses an estimate until real usage is reported.
- `MAX_COST_USD` works only when prices are configured (`GROQ_INPUT_COST_PER_MILLION` and `GROQ_OUTPUT_COST_PER_MILLION`). Without prices no cost is calculated and it has no effect. Even with prices it is checked against spend already recorded, before each call, so treat it as approximate and not as a guaranteed ceiling.
- `COST_PROTECTION_ENABLED=false` turns off all three budgets.

Cost is reported only if you supply prices.

## Known limitations

- Reports show confidence intervals for the overall pass rate and for each evaluator, not for categories. Small datasets give weak statistical evidence.
- Checks are deterministic: no LLM judge, hallucination, semantic or security checks. Personal data redaction works by pattern and does not find names or addresses.
- No dashboard, and the API offers only a health check.
- The demo uses a scripted mock, not a language model.
- The Groq adapter is tested only against a fake client. The Ollama adapter has been run by hand on two local models; the automated tests use a simulated server.
- On a real model, only one large and deliberate regression has been confirmed, on 40 hand-written questions (see the [case study](docs/case_study.md)). Subtle changes are untested. The prompt injection set has 20 cases of one kind, and hardening the prompt did not stop them all.
- The Docker image is built and smoke-tested on GitHub Actions only; it is not published or deployed anywhere. The `tests` workflow, which has `test`, `wheel` and `docker` jobs, runs on pushes and pull requests, and the `evaluation-foundation` workflow runs on pull requests only, not after a merge. Its regression gate covers two prompts with the mock provider, so it says nothing about a real model. It was shown to pass and to fail on pull requests; see the [CI gate guide](docs/ci_gates.md).
- The Docker image is the API server. It has no datasets, prompts or suites besides the example files inside the package.

Planned work is in the [roadmap](docs/development_roadmap.md) and the [requirements](docs/requirements.md).

## Documentation

- [Case study](docs/case_study.md): what the tool found on a scripted model and on two real ones.
- [Quickstart](docs/quickstart.md): evaluate your own prompt step by step, with the mock provider and an isolated database.
- [Command-line reference](docs/cli.md): every command and option, exit codes and where files go.
- [Suite guide](docs/suites.md): evaluators, the policy and the mock behaviour.
- [Report guide](docs/reports.md): the JSON and HTML reports and how to read them.
- [CI gate guide](docs/ci_gates.md): what the pull request workflows check, how to read their results and how to run the gate locally.
- [Methodology](docs/evaluation_methodology.md): file formats, how verdicts are decided, statistics and privacy.
- [Development](docs/development.md): tests, the built-package check and the health endpoint.
- [Architecture](docs/architecture.md): layers, packages and data flow.
- [Requirements](docs/requirements.md): the target scope and the status of each item.
- [Roadmap](docs/development_roadmap.md): phases and what is done.
- [Security design](docs/security_design.md): the security and privacy principles, and what they do not cover.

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

## Technology stack

**Used by the current code**

- Python 3.13, Pydantic and Pydantic Settings (domain models, strict loading, configuration).
- SQLAlchemy and Alembic (storage and migrations), with SQLite by default.
- NumPy (bootstrap resampling; the other statistics use the standard library), and Tenacity (provider retries).
- FastAPI and Uvicorn, for the `/health` endpoint only.
- httpx, for local Ollama models, and the Groq SDK, for the optional Groq provider. No test or workflow calls a real model.
- Development: pytest and pytest-cov, Ruff and mypy.

The mock-provider workflows need no API key.

## Repository structure

The application is one package in `src/sentinelqa/`. `tests/`, `docs/`, `datasets/`, `prompts/`, `scripts/` and `.github/` hold verification, documentation, inputs and CI. Package-by-package status is in [architecture](docs/architecture.md).

## Configuration

Copy `.env.example` to `.env` and set only the values needed for your workflow. Never commit `.env`. `GROQ_API_KEY` is optional for mock and deterministic workflows; live Groq use must be explicitly enabled and budgeted. Configure `GROQ_MODEL` for a model currently available to your account; no model is assumed permanent. Settings are validated when the corresponding execution boundary needs them.

## Security practices

- **Secrets.** Keep `.env` local: it is excluded from Git and from the Docker build context. Use a secret store in deployment. The Groq key is held as a secret value in settings, and provider errors are sanitized so that they do not carry request content. That is not a guarantee that a key can never reach a log, so do not log settings or requests yourself.
- **Personal data.** `REDACT_PII=true` replaces email addresses, phone numbers, card numbers and IPv4 addresses with labels such as `[EMAIL]` before anything is sent to a model or stored. It is off by default; a run then warns if the inputs seem to contain any. It works by pattern: it does **not** find names, postal addresses or other free text, so it is not a guarantee of anonymity.
- **Stored data.** Datasets and prompts are stored in the database in plaintext, and the database is not encrypted. What is stored and what appears in reports is set out in the [privacy section of the methodology](docs/evaluation_methodology.md#privacy). Keep sensitive data out of datasets and prompts.
- Review third-party dependencies before production use.
