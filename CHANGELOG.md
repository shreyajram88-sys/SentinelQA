# Changelog

## Unreleased

The first release will contain:

- `run`, `compare` and `baseline`: evaluate a prompt on a dataset and compare it with an earlier run,
  using paired statistical tests.
- `gate` and a GitHub Action: compare a prompt with its version in Git and fail on a confirmed
  regression.
- `replay`: repeat a stored run.
- `init` and `demo`: a starter project and an offline demonstration.
- HTML and JSON reports.
- Providers: an offline mock, local models through Ollama, and Groq.
- Optional redaction of recognisable personal data (`REDACT_PII`).
