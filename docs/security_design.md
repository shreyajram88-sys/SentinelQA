# Security design

- Store credentials in environment injection or a managed secret store; never commit `.env` or print secret values.
- Do not send prompts or outputs to hosted providers unless a user explicitly runs a live evaluation.
- Keep mock and deterministic paths network-free.
- Planned: detect and redact PII before persistence or external transmission. This is not implemented, and no setting controls it yet.
- Treat datasets, prompts, and model output as untrusted input, including prompt injection fixtures.
- Restrict logs to operational metadata; avoid raw prompts, responses, and credentials by default.
- Apply request, token, concurrency, and retry budgets to prevent runaway usage.
- Review and update pinned dependency ranges through normal dependency maintenance before production use.
- Model response text is not persisted unless `STORE_RESPONSE_CONTENT=true`. Datasets and
  prompts are stored in plaintext; see [methodology](evaluation_methodology.md#privacy).
- Provider error messages are sanitized and never include request content.
- The pull request evaluation workflow runs keyless with the mock provider; its trust model and limits are in the [CI gate guide](ci_gates.md#security-and-trust-model).
