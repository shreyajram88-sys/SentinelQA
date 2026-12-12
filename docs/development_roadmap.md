# Development roadmap

| Phase | Scope | State |
|---|---|---|
| 0 | Environment, repository baseline | Done |
| 1 | Package layout, domain models, provider controls, persistence, services | Done locally; CI and Docker build not yet run |
| 2 | Dataset/prompt loading, evaluators, runner, baselines, comparison, threshold verdicts, reports | Done locally; CI not yet run |
| 3 | McNemar, bootstrap intervals, practical significance, category and drift analysis | Next, on approval |
| 4 | Hallucination, semantic and security checks, PII redaction, clustering, human review, replay, optional judge | Planned |
| 5 | Cost forecasting, tracing, history, audit, Slack alerts, release-readiness score | Planned |
| 6 | Full CLI, versioned API with authentication, dashboard | Planned |
| 7 | Hardening: end-to-end and security tests, dependency audit | Planned |
| 8 | GitHub publication and CI quality gates (needs owner approval) | Planned |
| 9 | Deployment (needs owner approval) | Planned |

## Requirement status

| Requirement | Status |
|---|---|
| P0 Evaluation engine | Implemented (deterministic evaluators) |
| P0 Golden dataset management and versioning | Partial: load, validate, hash, store; no listing, import or export commands |
| P0 Prompt registry and versioning | Partial: load, hash, store; no listing or history commands |
| P0 Baseline comparison | Implemented |
| P0 Regression detection | Implemented: tolerances confirmed by paired tests |
| P0 Statistical testing | Implemented (McNemar, Newcombe, Holm, bootstrap); not yet in reports or suite settings |
| P0 CI/CD quality gates | Partial: written, never run on GitHub; one prompt, mock provider |
| P0 HTML and JSON reports | Implemented |
| P1 Hallucination detection | Planned, Phase 4 |
| P1 Semantic regression detection | Planned, Phase 4 |
| P1 Prompt injection and security tests | Planned, Phase 4 |
| P1 Human-in-the-loop review | Planned, Phase 4 |
| P1 Failure clustering | Planned, Phase 4 |
| P1 Evaluation replay | Planned, Phase 4; run records hold the needed hashes and settings |
| P1 Observability and tracing | Planned, Phase 5; structured logger only |
| P1 Cost and budget protection | Partial: budgets and limits enforced; no forecasting |
| P1 PII detection and redaction | Planned, Phase 4 |
| Dataset drift detection | Planned, Phase 3 |
| Category-level analysis | Partial: categories recorded; analysis in Phase 3 |
| Historical evaluation tracking | Partial: runs stored; no query or trend views |
| Failure investigation and root cause | Partial: per-case reasons and newly failing cases |
| Slack notifications | Planned, Phase 5 |
| CLI, API and dashboard execution | Partial: CLI; API is a health check; dashboard in Phase 6 |
| Cost, latency and token metrics | Implemented; cost needs configured prices |
| Multi-provider-ready architecture | Implemented (mock and Groq) |
| Release-readiness score | Planned, Phase 5 |

The full feature list is in [requirements](requirements.md).
