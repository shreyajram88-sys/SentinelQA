# Security design

- Store credentials in environment injection or a managed secret store; never commit `.env` or print secret values.
- Do not send prompts or outputs to hosted providers unless a user explicitly runs a live evaluation.
- Keep mock and deterministic paths network-free.
- With `REDACT_PII=true`, replace recognisable personal data before persistence and before a provider
  sees it. This is pattern matching with known gaps: see the
  [methodology](evaluation_methodology.md#privacy).
- Treat datasets, prompts, and model output as untrusted input, including prompt injection fixtures.
  A small injection set measures how often a message can force a wrong label: see the
  [case study](case_study.md#experiment-5-can-a-customer-message-trick-the-model). It is a
  measurement, not a protection.
- Restrict logs to operational metadata; avoid raw prompts, responses, and credentials by default.
- Apply request, token, concurrency, and retry budgets to prevent runaway usage.
- Python packages are pinned to versions, GitHub Actions to commits and the Docker base image to a
  digest. The `security` workflow audits the Python packages weekly. Actions and the base image are
  updated by hand.
- How to report a vulnerability is in the [security policy](../SECURITY.md).
- Model response text is not persisted unless `STORE_RESPONSE_CONTENT=true`. Datasets and
  prompts are stored in plaintext; see [methodology](evaluation_methodology.md#privacy).
- Provider error messages are sanitized and never include request content.
- The pull request evaluation workflow runs keyless with the mock provider; its trust model and limits are in the [CI gate guide](ci_gates.md#security-and-trust-model).
