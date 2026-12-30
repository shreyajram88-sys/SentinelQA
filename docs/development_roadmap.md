# Development roadmap

| Phase | Scope | State |
|---|---|---|
| 0 | Environment, repository baseline | Done |
| 1 | Package layout, domain models, provider controls, persistence, services | Done. The `tests` workflow has passed on GitHub, including the Docker image build and its smoke test |
| 2 | Dataset/prompt loading, evaluators, runner, baselines, comparison, threshold verdicts, reports | Done. The `tests` workflow has passed on GitHub |
| 3 | McNemar, bootstrap intervals, practical significance, category and drift analysis | Implemented. Closes with Stage F, below |
| 3, Stage F | Report sections, pull request regression gate, documentation cleanup, reproducible installation | Report sections and the gate are done; the gate passed and failed as expected on pull requests. Reproducible installation: dependency constraints are merged and passed on GitHub (F8.1); the built-wheel check (F8.2) and the Docker image build with its smoke test (F8.3) passed on GitHub |
| 4 | Hallucination, semantic and security checks, PII redaction, clustering, human review, replay, optional judge | Pattern-based PII redaction and replay are done, and there is a small prompt injection set; the rest is planned |
| 5 | Cost forecasting, tracing, history, audit, Slack alerts, release-readiness score | Planned, not started |
| 6 | Full CLI, versioned API with authentication, dashboard | Planned. The CLI has `db upgrade`, `init`, `run`, `compare`, `replay`, `baseline`, `gate` and `demo`; the API has only `/health`; there is no dashboard |
| 7 | Hardening: end-to-end and security tests, dependency audit | Done: pinned packages, actions and base image, a weekly package audit and a security policy. The security tests are the prompt injection set, run by hand |
| 8 | GitHub publication and CI quality gates | Done: the repository is published on GitHub, and the `tests`, `security` and `evaluation-foundation` workflows exist and have passed. `main` cannot be deleted or force-pushed, and accepts only commits that passed `test`, `wheel` and `docker` |
| 9 | Deployment (needs owner approval) | Done: version 1.0.0 is a GitHub release with a static [web page](https://shreyajram88-sys.github.io/SentinelQA/). No server is hosted |

The dashboard of Phase 6 is planned for version 1.1. The rest of Phases 4 and 5 follows only if it proves useful.

## Requirement status

| Requirement | Status |
|---|---|
| P0 Evaluation engine | Implemented (six deterministic evaluators; no LLM judge) |
| P0 Golden dataset management and versioning | Partial: load, validate, hash, store; no listing, import or export commands |
| P0 Prompt registry and versioning | Partial: load, hash, store; no listing or history commands |
| P0 Baseline comparison | Implemented; a baseline can be kept in a file |
| P0 Regression detection | Implemented: tolerances confirmed by paired tests |
| P0 Statistical testing | Implemented (McNemar, Newcombe, Holm, bootstrap), used for verdicts and shown in reports. The McNemar and Newcombe results match published numeric examples; Holm and the bootstrap are checked against reference values only |
| P0 CI/CD quality gates | Implemented for pull requests: the mock provider, two prompts (the customer classifier and a stand-in). It passed and failed as expected on pull requests. It does not run after a merge, and it never calls a model |
| P0 HTML and JSON reports | Implemented |
| P1 Hallucination detection | Planned, Phase 4 |
| P1 Semantic regression detection | Planned, Phase 4 |
| P1 Prompt injection and security tests | Partial: a 20-case label-forcing set, run by hand on one local model. No other attack types |
| P1 Human-in-the-loop review | Planned, Phase 4 |
| P1 Failure clustering | Planned, Phase 4 |
| P1 Evaluation replay | Implemented: `replay` repeats a stored run; the suite file is still needed |
| P1 Observability and tracing | Planned, Phase 5; structured logger only |
| P1 Cost and budget protection | Partial: budgets and limits enforced; no forecasting; the cost cap needs configured prices |
| P1 PII detection and redaction | Partial: emails, phone, card and IPv4 numbers, by pattern, when `REDACT_PII=true`. Names and addresses are not detected |
| Dataset drift detection | Implemented: added, removed and changed case ids and category counts, shown in reports. Datasets that differ make the comparison inconclusive |
| Category-level analysis | Implemented: category pass rates, paired tests and verdict rules. Categories have no confidence intervals |
| Historical evaluation tracking | Partial: runs stored; no query or trend views |
| Failure investigation and root cause | Partial: per-case reasons, newly failing cases and exclusions |
| Slack notifications | Planned, Phase 5 |
| CLI, API and dashboard execution | Partial: CLI and the pull request gate; the API is a health check; the dashboard is planned for Phase 6 |
| Cost, latency and token metrics | Implemented; cost needs configured prices. Gates on them are optional |
| Multi-provider-ready architecture | Implemented (mock, Groq and local Ollama models). The automated tests use simulated services, and only the Ollama adapter has also been run by hand on a real model |
| Release-readiness score | Planned, Phase 5 |

The full feature list is in [requirements](requirements.md).
