# Security policy

## Supported versions

Only the latest release and the `main` branch receive security fixes.

## Reporting a vulnerability

Please **do not open a public issue**. On the repository page, open the **Security** tab and choose
**Report a vulnerability**. The report is visible only to the maintainer.

Include what you did, what happened, what you expected and the version or commit. Do not include real
API keys or personal data. This is a small project without a guaranteed response time.

## What to know before you use it

- SentinelQA is a command-line tool and a GitHub Action. The web API has only a health check, no login
  and no access control. Do not add private data to it or treat it as a protected service.
- Datasets, prompts and results are stored unencrypted in a local database.
- Personal data redaction is optional and finds only some kinds of data.
- The prompt injection cases **measure** a prompt's weakness. They do not protect an application.
- Use datasets, prompts and suites from people you trust. A suite can hold a regular expression that
  takes very long to run.
- In GitHub Actions, do not give a job that runs on pull requests from forks access to an API key.

The full design is in [docs/security_design.md](docs/security_design.md).
