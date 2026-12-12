# SentinelQA requirements and agreed scope

SentinelQA evaluates versions of prompts and LLM-powered applications against versioned golden datasets. It should identify quality degradation, hallucinations, semantic and security regressions, performance changes, and operational problems. Evaluation runs must be reproducible and usable as CI quality gates.

## P0 — core features

1. LLM evaluation engine.
2. Golden dataset management.
3. Prompt registry and versioning.
4. Baseline comparison.
5. Regression detection.
6. Statistical significance testing.
7. CI/CD quality gates.
8. HTML and JSON reports.

## P1 — advanced features

9. Hallucination detection.
10. Semantic regression detection.
11. Prompt injection and security regression tests.
12. Human-in-the-loop evaluation.
13. Failure clustering.
14. Evaluation replay.
15. LLM observability and tracing.
16. Cost protection and API budgets.
17. PII detection and redaction.

## Supporting capabilities

Category-level analysis; dataset drift detection; historical evaluation tracking; failure investigation; Slack notifications; multi-provider-ready interfaces with Groq as the primary hosted provider; CLI, API, GitHub Actions, and dashboard execution modes.

## Constraints

Mock and deterministic evaluation must work without API credentials. Groq is the primary hosted provider; no paid provider is required or used as a fallback. Model names and API budgets are configurable. PII controls, secret hygiene, and non-sensitive logging are design requirements. Phase 0 creates boundaries and scaffolding only; it does not claim these behaviors are implemented.
