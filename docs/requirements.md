# SentinelQA requirements and target scope

This document lists the **target scope** agreed for SentinelQA. It is what the project aims to
cover, not a description of what exists today. The status of each item is in the table below;
the phase plan is in the [roadmap](development_roadmap.md).

SentinelQA evaluates versions of prompts and LLM-powered applications against versioned golden datasets. It should identify quality degradation, hallucinations, semantic and security regressions, performance changes, and operational problems. Evaluation runs must be reproducible and usable as CI quality gates.

## Status

**Implemented**: works in the current code. **Partial**: part of the item works; the gap is named.
**Not started**: nothing exists yet.

### P0 — core features

| # | Feature | Status |
|---|---|---|
| 1 | LLM evaluation engine | Implemented: six deterministic evaluators, no LLM judge |
| 2 | Golden dataset management | Partial: load, validate, hash, store; no listing, import or export commands |
| 3 | Prompt registry and versioning | Partial: load, hash, store; no listing or history commands |
| 4 | Baseline comparison | Implemented |
| 5 | Regression detection | Implemented |
| 6 | Statistical significance testing | Implemented; the McNemar and Newcombe results match published examples |
| 7 | CI/CD quality gates | Implemented for pull requests, with the mock provider and two prompts |
| 8 | HTML and JSON reports | Implemented |

### P1 — advanced features

| # | Feature | Status |
|---|---|---|
| 9 | Hallucination detection | Not started |
| 10 | Semantic regression detection | Not started |
| 11 | Prompt injection and security regression tests | Partial: 20 label-forcing cases, run by hand on one local model |
| 12 | Human-in-the-loop evaluation | Not started |
| 13 | Failure clustering | Not started |
| 14 | Evaluation replay | Implemented; needs the original suite file |
| 15 | LLM observability and tracing | Not started; a structured logger exists |
| 16 | Cost protection and API budgets | Partial: budgets and limits are enforced; no forecasting; the cost cap needs configured prices |
| 17 | PII detection and redaction | Partial: by pattern, opt-in |

### Supporting capabilities

| Capability | Status |
|---|---|
| Category-level analysis | Implemented; no category confidence intervals |
| Dataset drift detection | Implemented |
| Historical evaluation tracking | Partial: runs are stored; no query or trend views |
| Failure investigation | Partial: per-case reasons, newly failing cases and exclusions |
| Slack notifications | Not started |
| Multi-provider-ready interfaces, Groq as the primary hosted provider | Implemented for the mock, Groq and local Ollama providers; the automated tests use simulated services, and only the Ollama adapter has also been run by hand on a real model |
| CLI, API, GitHub Actions and dashboard execution modes | Partial: CLI and the pull request gate; the API is a health check; no dashboard |

## Constraints

Mock and deterministic evaluation must work without API credentials. Groq is the primary hosted provider; no paid provider is required or used as a fallback. Model names and API budgets are configurable. PII controls, secret hygiene, and non-sensitive logging are design requirements. Secret hygiene and budgets are in place; PII redaction is opt-in and finds only some kinds of data, so still keep sensitive data out of datasets and prompts (see the [methodology](evaluation_methodology.md#privacy)).
