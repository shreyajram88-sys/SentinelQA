# CI gates

SentinelQA has two GitHub Actions workflows that test it, and a third, `security`, that checks the
pinned packages for known vulnerabilities every week and whenever the pins change. This guide explains what each one runs, what the pull
request **evaluation gate** does and does not prove, how to read its result, how to run it on your
own machine, and what its security model is. How verdicts are decided and what the statistics mean
is in the [methodology](evaluation_methodology.md); this page links to it and does not repeat it.

The gates run **only with the offline mock provider**. They check that a change to a prompt does
not make a scripted classifier worse on one small fixture dataset. They do not evaluate a real
language model: see [What the gates prove](#what-the-gates-prove-and-do-not-prove).

## What runs and when

| Workflow | File | Runs on | What it does |
|---|---|---|---|
| `tests` | `.github/workflows/tests.yml` | Every push and every pull request | Three parallel jobs. `test` installs `requirements-dev.txt` with `constraints.txt` and the package, then runs `pip check`, ruff, the format check, mypy, `db upgrade`, `alembic check` and pytest with coverage. `wheel` builds the wheel and verifies it in a clean environment ([below](#the-wheel-job)). `docker` builds the production image and runs `scripts/verify_docker.sh` on it ([below](#the-docker-job)) |
| `evaluation-foundation` | `.github/workflows/evaluation.yml` | A pull request that changes one of the paths below, and a manual start (`workflow_dispatch`) | Runs the `self-test` job and the `gate` jobs |

The evaluation workflow starts on a pull request only when it changes at least one of these paths:

```text
scripts/**
src/**
tests/**
prompts/**
suites/**
datasets/golden/**
requirements*.txt
constraints.txt
pyproject.toml
alembic.ini
.github/workflows/**
```

It does **not** start on a push of any kind, or on a pull request that changes only other files (for
example `docs/**`, `README.md` or `.env.example`); `tests` still runs for those. If you make a
workflow with a path filter a required check, GitHub documents that a pull request that matches no
path leaves the check pending. That is GitHub's documented behavior and was not tested here.

A manual start runs `self-test` only: the `gate` job has the condition
`github.event_name == 'pull_request'`.

### The jobs

| Job | Runs for | Does |
|---|---|---|
| `self-test` | pull requests and manual starts | Installs the package and runs `python -m sentinelqa demo` |
| `gate` | pull requests only | A matrix of two targets, `customer_classifier` and `gate_proof`, each compared with the base branch |

- The two jobs are independent: the workflow has no `needs`. A failing `self-test` does not stop the
  gate, and the other way round.
- The matrix has `fail-fast: false`, so the two targets run and report independently. The
  `gate_proof` target can fail while `customer_classifier` passes.
- Each job runs on `ubuntu-latest` with Python 3.13, installs `requirements.txt` with
  `constraints.txt`, then the package with `--no-deps -e .`, and runs `pip check`. The evaluation
  workflow uses `requirements.txt` and not the development file. `constraints.txt` pins every
  package that these installs bring in on Linux with Python 3.13. It is not a lock file with
  hashes, so a package can still change if its pin is edited or a build is replaced upstream.
- The workflow token has `contents: read` and nothing else. The workflow sets `PROVIDER: mock` and
  `STORE_RESPONSE_CONTENT: "false"` for every job.
- `evaluation.yml` has no job timeout and no concurrency group. (The `wheel` and `docker` jobs in `tests.yml` have timeouts.)

### What a passing `self-test` shows

`demo` re-creates the offline demonstration: an unchanged prompt must give PASS and the degraded
example prompt must give REGRESSION, otherwise it exits 3 and the job fails. A pass therefore shows
that the engine can still detect the known-bad prompt. It does not show anything about the pull
request's own prompt change, and it says nothing about the `gate` wiring.

### The wheel job

The `tests` workflow has a second job, `wheel`, next to `test`. It is not an evaluation gate: it does not read a prompt and it does not feed the gate above. It checks the *package*: that a freshly built wheel installs into a clean environment and works there. As configured in `.github/workflows/tests.yml`:

- It runs on `ubuntu-latest` with Python 3.13, on every push and every pull request, in parallel with `test` (no `needs`). It has `timeout-minutes: 25`.
- It installs `requirements-dev.txt` with `constraints.txt` and the package with `--no-deps -e .` (the tests import `sentinelqa`), then runs `pip check`.
- It runs `python -m pytest tests/integration/test_installed_wheel.py -rP` with `SENTINELQA_VERIFY_WHEEL=1`. That test runs `scripts/verify_wheel.py --installed-tests`, which builds the wheel, installs it into a fresh virtual environment with `constraints.txt` and checks it there, including the repository's tests run against the installed wheel. The checks are described in the [README](development.md#build-and-verify-the-wheel). The test prints the script's output, so `-rP` shows it in the job log.
- The same script also reads the built wheel file: it must contain `sentinelqa/py.typed` and `sentinelqa/storage/migrations/script.py.mako`, have exactly one `RECORD`, and every `RECORD` row must match its file by existence, SHA-256 hash and size, with `RECORD` listing itself with empty hash and size fields. Duplicate and unlisted files fail, and the error names the file and the mismatch. Signatures are not checked.
- It uses the workflow's read-only token (`contents: read`), no secrets and the offline mock provider. It makes no model call. It needs the package index.
- `tests/unit/test_wheel_workflow.py` checks these properties in the workflow file. It cannot show that the job passes.

**Status:** this job has passed on GitHub Actions, and the same check has passed locally on Windows.

### The docker job

The `docker` job in `tests.yml` builds the production `Dockerfile` and runs `scripts/verify_docker.sh` against the image. The script checks the user id, the image contents, a writable data volume, migrations, the `/health` endpoint, the exit code for invalid configuration, and that no secret is in the image metadata. It installs nothing on the runner, uses no secret, and does not push the image anywhere.

**Status:** this job has passed on GitHub Actions. It cannot be run without Docker, so it has not been run locally.

## What the gates prove, and do not prove

Each `gate` target compares one prompt file with **the same file at the pull request's base
commit**:

| Target | Prompt | Purpose |
|---|---|---|
| `customer_classifier` | `prompts/customer_classifier/baseline.json` | The example prompt of the repository |
| `gate_proof` | `prompts/gate_proof/prompt.json` | A stand-in, so that a pull request can show the gate failing without touching a real prompt |

- **Baseline:** the prompt as it is at the base commit (`git show`). If the base has no such file,
  nothing is compared: see `NOT EVALUATED` below.
- **Candidate:** the prompt as it is in the pull request.
- **Dataset and suite:** both runs use `datasets/golden/customer_support.json` and
  `suites/customer_support.json` from the pull request's own checkout. They are fixed in
  `scripts/prompt_gate.sh`.
- **Model:** the mock provider with the suite's `keyword_classifier` behavior. It is a script that
  follows the category guide written in the prompt, so a change to that guide changes its answers
  in a deterministic way.

So the gate shows that an edit to the prompt text does not make that scripted classifier worse on
16 fixture cases. It **does not** show how a real model would behave with the edited prompt. A pass
does not establish general prompt quality, safety or readiness for production, and the gate cannot
check a prompt against a dataset or suite of your own without changing the script (see
[Adding another gated prompt](#adding-another-gated-prompt)).

## Reading the result

For each target the gate step runs `scripts/prompt_gate.sh`, and then `scripts/gate_summary.py`
turns its exit code and the reports into one result. The summary step and the artifact upload run
even when the gate step failed (they are skipped only if the job was cancelled).

### The eight results

`gate_summary.py` reports exactly one of these. A verdict counts only when the candidate report
holds the verdict that matches the exit code: this keeps a crash that happens to exit 1 from being
read as a regression.

| Result | Meaning | Comparison made? | Job |
|---|---|---|---|
| `PASS` | Verdict pass, exit code 0 | Yes | Passes |
| `IMPROVEMENT` | Verdict improvement, exit code 0 | Yes | Passes |
| `REGRESSION` | Verdict regression, exit code 1: the engine confirmed a drop | Yes | **Fails** |
| `INCONCLUSIVE` | Verdict inconclusive, exit code 2: the comparison could not decide | Yes (without a conclusion) | **Fails** |
| `BASELINE RUN FAILED` | Exit code 2 and cases of the base run did not execute, with no candidate report | No: the base run failed first | **Fails** |
| `NOT EVALUATED` | The base commit has no such prompt, so nothing was run | **No** | **Passes**, with a warning |
| `DID NOT RUN` | The gate step produced no exit code: an earlier step failed | No | **Fails** |
| `GATE ERROR` | The exit code and the reports do not agree, or are unusable | Unknown | **Fails** |

Three points to keep apart:

- **`INCONCLUSIVE` is not `REGRESSION`.** It means the evidence did not allow a verdict, for
  example because a drop is too small to be statistically confirmed on 16 cases. It still fails the
  job, because a pass is withheld.
- **`NOT EVALUATED` passes without evaluating anything.** It means no comparison was made for this
  pull request and target. Do not read it as "the prompt was checked".
- **`BASELINE RUN FAILED`, `DID NOT RUN` and `GATE ERROR` are operational problems**, not
  evaluation verdicts. They say that the gate could not do its job, not that the prompt is good or
  bad.

### The job summary, annotations and artifacts

**Job summary.** `gate_summary.py` writes a Markdown page to the job summary (`GITHUB_STEP_SUMMARY`)
with a heading `Evaluation gate <target>: <RESULT>`, one sentence of detail and, when a candidate
report holds a verdict, a table of cases, passed, failed, errored and pass rate for the baseline
and the candidate, followed by the classification, the cause codes and the number of newly failing
cases. A warning block at the top lists changed trusted inputs (below). It names the artifact
`gate-reports-<target>`. Only verdicts, codes and counts are written: case names, reasons and
model text never are.

**Annotations.** One line is printed as a GitHub Actions workflow command, with the title
`Evaluation gate (<target>)`:

| Level | Used for |
|---|---|
| `::notice` | `PASS` and `IMPROVEMENT` |
| `::warning` | `NOT EVALUATED`; and a second warning when trusted evaluation inputs changed, or could not be checked |
| `::error` | every other result |

**Artifacts.** The reports of both runs are uploaded as `gate-reports-customer_classifier` and
`gate-reports-gate_proof`: the JSON and HTML files of the base run (in `base/`) and of the
candidate (in `candidate/`), kept for 14 days. A re-run of a target replaces its own artifact. They
hold case ids, categories and response hashes, and no inputs, prompts or responses; the database,
which holds prompt and dataset text, is never uploaded. The pages and the artifact are described
here from the source and the tests. How GitHub renders them was not inspected for this guide.

### Telling a regression from a broken gate

- `PASS`, `IMPROVEMENT`, `REGRESSION` and `INCONCLUSIVE` are results of an evaluation: the candidate
  report holds the verdict and the exit code agrees. Download the artifact and open the candidate's
  HTML report: the **Summary** and **Why** sections explain the verdict (see the
  [report guide](reports.md)).
- `DID NOT RUN`, `GATE ERROR`, `BASELINE RUN FAILED` and `NOT EVALUATED` mean there is no usable
  comparison of the pull request's prompt. Where to look differs:
  - `DID NOT RUN`: open the job's steps and logs and find the step that failed before the gate.
  - `GATE ERROR`: read the logs of the gate step and of the summary step, and check whether the
    exit code and the reports are consistent.
  - `BASELINE RUN FAILED`: open the **base** report in the artifact (`base/`). The logs are not the
    place to look.
  - `NOT EVALUATED`: no comparison took place and there may be no failed step. Find out why the
    prompt was absent at the base revision.
- An expected regression is a deliberate one: a proof pull request, or a change that really
  degrades the prompt's category guide. A `REGRESSION` is never an infrastructure failure.

## Troubleshooting

| Result or symptom | What to check |
|---|---|
| `REGRESSION` | Open the summary's counts and the candidate's HTML report (artifact). The newly failing cases and the **Why** section show which cases fail. If the change is intended (for example a proof pull request), close the pull request without merging. Otherwise restore the part of the prompt that the classifier relies on: the `- category: keyword, ...` guide. |
| `INCONCLUSIVE` | The classification and cause codes in the summary say why (for example `not_significant`: the drop is too small to confirm). It is not a confirmed regression, but the job fails because a pass is withheld. Look at which cases newly fail in the candidate report, and decide whether the edit is acceptable. A larger dataset would give stronger evidence, but changing the dataset is a change to a trusted input. |
| `BASELINE RUN FAILED` | The prompt at the **base** commit did not run on the current dataset and suite. Open the artifact's `base/` HTML report and its **Execution errors** section. A common reason is a template that references an input variable the fixed dataset does not provide (the dataset's input is `message`): the affected cases then fail with prompt-render errors, and when every case errors the result is `BASELINE RUN FAILED`. |
| `NOT EVALUATED` | The base commit has no file at the matrix path. This is expected for a pull request that adds the prompt, and it also happens if a pull request moves or renames it. Nothing was compared. If the prompt should be gated, add it in an earlier pull request, or compare by hand with the local command below. |
| `DID NOT RUN` | A step before the gate failed (checkout, Python setup or installation). Open that step's log. |
| `GATE ERROR` | The summary says which check failed, for example that the report and the exit code disagree, that a report is missing its JSON or HTML twin, or that the exit code is not a number. Read the log of the step "Compare the prompt with the base branch": an exit code 3 there means a usage problem (unknown base revision or missing prompt), and an exit code 1 with no report can be an import failure. |
| No artifact | The upload runs unless the job was cancelled, but it has `if-no-files-found: warn`: when the gate wrote no report (`NOT EVALUATED` writes only a marker, and `DID NOT RUN` and a wrong call write none), there is nothing to upload and the step warns. Artifacts also expire after 14 days. |
| Workflow did not start | A push alone does not start the evaluation workflow: a pull request must be open. A push that updates a branch with an open pull request can start it, if the pull request changes one of the [paths](#what-runs-and-when). A pull request that changes only other paths does not start it. The `tests` workflow is separate and runs on every push and pull request. |

## Run the gate locally

`scripts/prompt_gate.sh` is the same script that CI runs. It calls [`sentinelqa gate`](cli.md#gate-compare-with-a-git-revision)
with this repository's dataset and suite and the mock provider.

**Prerequisites:**
- **Bash.** On Windows use Git Bash, which comes with Git for Windows. The script was run for this
  guide from Git Bash and from PowerShell calling Git's `bash.exe`. The WSL `bash` was not tested.
- **Git**, and a clone that has the base revision: the script reads the prompt at that revision
  with git and offline.
- **SentinelQA installed** in the Python that you give it. Set the `PYTHON` environment variable to
  that Python (a full path is the safest); without it the script runs `python`.
- **The repository root** as the current directory: the prompt, dataset and suite paths are relative.

**Syntax:**

```text
scripts/prompt_gate.sh <base-revision> [prompt] [report-directory]
```

- `base-revision`: any commit that git can resolve, such as `HEAD`, `main` or a commit id.
- `prompt` (optional): a prompt file in your working tree, relative to the repository root. The
  default is `prompts/customer_classifier/baseline.json`. It does not have to exist at the base
  revision: if it does not, nothing is compared, and the script writes the `no-base` result (shown
  as `NOT EVALUATED`) and exits 0.
- `report-directory` (optional): where the reports go. The default is `reports/gate`.

From Git Bash:

```bash
export PYTHON=/c/path/to/SentinelQA/.venv/Scripts/python.exe
bash scripts/prompt_gate.sh HEAD prompts/gate_proof/prompt.json reports/gate/gate_proof
echo $?
```

From PowerShell, calling the `bash.exe` of Git for Windows (change the path if Git is installed
elsewhere):

```powershell
$env:PYTHON = (Resolve-Path .venv\Scripts\python.exe).Path
& "$env:ProgramFiles\Git\bin\bash.exe" scripts/prompt_gate.sh HEAD prompts/gate_proof/prompt.json reports/gate/gate_proof
$code = $LASTEXITCODE
$code
```

**What it does:**
- It overrides three settings: `PROVIDER=mock`, `STORE_RESPONSE_CONTENT=false` and `DATABASE_URL`
  (a temporary SQLite file), whatever your environment or `.env` says. Your own database is never
  used. The script does not change the working directory, so other settings from the repository's
  `.env`, such as the request and token limits, can still apply.
- It runs the base prompt against `datasets/golden/customer_support.json` and
  `suites/customer_support.json` with the mock provider, saves it as a baseline named `base`, then
  runs your prompt against that baseline.
- Reports go to `<report-directory>/base` and `<report-directory>/candidate`, one JSON and one HTML
  file in each, whether or not the gate passes. Reports of an earlier run in the same directory are
  removed first (only files named like a report).
- If the base revision has no such prompt, it prints that nothing can be compared, writes an empty
  `no-base` file in the report directory and exits 0.
- The temporary directory with the database is removed when the script exits. A hard kill can leave
  it behind; it holds prompt and dataset text, so delete it by hand.
- **Exit codes** are the CLI's: 0 pass or improvement, 1 regression, 2 inconclusive or cases that
  did not execute, and 3 for a wrong call (no arguments, an unknown revision or a missing prompt),
  so that a mistake never looks like a result. See the
  [command-line reference](cli.md#exit-codes).

The candidate is the file **in your working tree**, so you can test an edit before you commit it.

To get the same summary as CI, run `gate_summary.py` with the exit code. It uses only the Python
standard library:

```bash
"$PYTHON" scripts/gate_summary.py --target gate_proof --report-dir reports/gate/gate_proof --exit-code 0 --base HEAD
```

In PowerShell, after the block above, the same command is:

```powershell
& $env:PYTHON scripts/gate_summary.py --target gate_proof --report-dir reports/gate/gate_proof --exit-code $code --base HEAD
Remove-Item Env:PYTHON -ErrorAction SilentlyContinue
```

The last line removes `PYTHON` from the current PowerShell session only; it does not change any
persistent Windows environment setting.

Use the exit code that the gate printed instead of `0`. Without `GITHUB_STEP_SUMMARY` it prints the
page and the annotation line. `--base` is only used to list changed trusted inputs, and it compares
commits, so uncommitted edits are not listed. The script exits 0 for a result that passes and 1
otherwise.

**Local and CI are similar, not identical.** CI starts from the pull request's merge checkout, gets
the base from the event, writes one report directory for each target (`reports/gate/<target>`), and
adds the job summary, annotations and artifacts. A local run prints only the gate's output, uses
your working tree as the candidate, and leaves the reports on disk.

## Security and trust model

What the workflow does:

- **Mock only.** No API key, secret or paid provider is used. A test checks that the workflow file
  contains no `secrets.` and no Groq reference.
- **Read-only token.** The workflow has `contents: read`.
- **No credentials left behind.** Both checkouts use `persist-credentials: false`, so scripts of the
  pull request cannot read the token from the checkout.
- **No response text stored.** `STORE_RESPONSE_CONTENT=false` is set by the workflow and again by
  the script.
- **Sanitised output.** The summary and annotations contain only verdicts, codes and counts. Anything
  that came from a report or from the target name is cleaned to letters, digits and `. _ / -`
  (everything else becomes `?`, which also removes the colon that ends a workflow command) and cut to
  120 characters. This is covered by tests with hostile names and codes.
- **Reports only in artifacts.** The upload takes only `*.json` and `*.html` files under the
  target's report directory, never the database.

What it does **not** do (limits to keep in mind):

- **A pull request runs its own version of everything.** The event is `pull_request`, so the
  workflow file, the scripts, the code, the dataset and the suite that run are those of the pull
  request. It can change the workflow, the script and the flagging itself.
- **Pull-request datasets and suite policies influence the result.** Both runs use the pull
  request's dataset and suite, and the candidate suite supplies the policy: a pull request can
  loosen its own gate. The gate therefore detects a change in the prompt only.
- **Trusted-input changes are flagged, not blocked.** A change under `suites/`, `datasets/golden/`,
  `scripts/` or `.github/workflows/` adds a warning to the summary. Changes under `src/`, `tests/`,
  `requirements*.txt`, `constraints.txt`, `pyproject.toml` or the prompts are not flagged, although `src/` and the
  dependencies also affect both sides. Nothing is blocked.
- **Read-only permissions do not make a pull request's code safe.** They only limit what the token
  can do. The code of a pull request still runs on the runner.
- **Branch protection is a GitHub setting.** Whether the evaluation workflow is a required check,
  and whether anyone must review a pull request, depends on the repository's GitHub configuration,
  which this repository's files cannot show. This guide does not claim either is enabled.
- **Pull requests from forks were not tested.**

See also the [security design](security_design.md) and the
[privacy section](evaluation_methodology.md#privacy) of the methodology.

## Proof scenarios

Two real pull requests showed on GitHub that the gate passes and fails as intended. Both were
opened against the feature branch that held the gate (before it was merged), and neither was
merged:

- **Pull request #1: a harmless change.** The only edit rewords `Choose one category` to `Pick one
  category` in `prompts/gate_proof/prompt.json`. Result: `self-test` and both gates passed. It shows
  that a harmless prompt edit passes.
- **Pull request #2: a degraded prompt.** The template of the stand-in was replaced with the
  degraded one (a trimmed category guide). Result: the `gate_proof` job failed, and the
  `customer_classifier` job and `self-test` still passed. The same prompt change produces a
  `REGRESSION` when reproduced locally. It shows that a degraded prompt fails the gate, and that the
  two targets are independent.
- What is verified for these pull requests is the **job conclusions** on GitHub. The classification
  (`PASS` or `REGRESSION`) is the result of reproducing the same changes locally: the summary and
  annotation text of the GitHub runs was not inspected for this guide.
- The feature pull request (#3), which added the gate, ran all jobs green and was merged.

These were **actual GitHub workflow executions**. They are not repeated automatically. The local
equivalents are **automated tests**: `tests/regression/test_prompt_gate.py` runs the script against
a temporary git repository for an unchanged prompt (exit 0) and a degraded one (exit 1) and checks
that both reports are kept and the temporary database is removed, and
`tests/unit/test_evaluation_workflow.py` and `tests/unit/test_gate_summary.py` check the workflow
file and the summary logic. The script test needs bash and is skipped without it.

How to repeat a proof, and what to avoid:

- Change only `prompts/gate_proof/prompt.json`. Do not touch a real prompt.
- A **pass** proof rewords a sentence outside the category guide. A **fail** proof trims the guide.
- **Never merge a regression proof.** Close it. A merged degraded stand-in would become the
  baseline of every later comparison for that target.
- **The base branch matters.** The gate compares with the pull request's base. A proof pull request
  must have a base that already contains the stand-in. When the proofs were made, that was the
  feature branch; the stand-in is now on `main`, so a new proof can target `main`. With a base that
  lacks the file, the result is `NOT EVALUATED`.
- Tests and the demo must not read `prompts/gate_proof/prompt.json`: they would then fail before
  the gate does (see its [README](../prompts/gate_proof/README.md)).

## Adding another gated prompt

Adding one entry to the matrix is **not enough** if the prompt does not fit the fixed setup.

1. **The prompt must fit the fixed dataset and suite.** The dataset's cases have a `message` input
   and the suite uses the `keyword_classifier` mock. The template should use `{{message}}` and
   follow the `- category: keyword, ...` guide and `Customer message:` marker described in the
   [suite guide](suites.md#mock_behaviour). A template that references a variable the dataset does
   not provide makes the affected cases fail with prompt-render errors. A template that merely
   omits `{{message}}` or the guide does not necessarily error: the classifier then returns
   `other` for most answers, which can produce a `REGRESSION`.
2. **Add the matrix entry** in `.github/workflows/evaluation.yml`: a `target` and the `prompt` path.
   The artifact name `gate-reports-<target>` follows from the target.
3. **Update the test that pins the matrix**,
   `test_both_prompts_are_gated_independently` in `tests/unit/test_evaluation_workflow.py`, which
   compares the list exactly. If the prompt lives outside `prompts/`, add its path to the path
   filters and update `test_path_filters_cover_every_input` too.
4. **The first pull request that adds the prompt gets `NOT EVALUATED`** for it, because the base
   has no such file.

**A different dataset or suite is not supported by the script.** `scripts/prompt_gate.sh` names the
dataset and the suite directly. For another one, call
[`sentinelqa gate`](cli.md#gate-compare-with-a-git-revision), which takes them as options.

## Terminology

- **CI gate** (this guide): the pull request check that compares a prompt file with its base. Its
  results are the eight listed above.
- **Measurement gate**: an optional limit in a suite's policy (`max_relative_increase`) on how much
  latency, tokens or cost may rise between two runs. It is part of the verdict of a comparison and
  is described in the [methodology](evaluation_methodology.md#measurement-gates). The CI gates do
  not configure any, and the mock provider reports zero latency and cost, so such gates would be
  inconclusive there.

## What was not verified

- How GitHub displays the job summary, the annotations and the artifact list.
- Branch protection and required-check settings.
- The comparison of trusted inputs on GitHub's merge checkout (tested locally with git, not seen in
  a real run).
- A manual `workflow_dispatch` run, and pull requests from forks.
- Bash other than Git Bash (including WSL).

## See also

- [Methodology: exit codes and CI](evaluation_methodology.md#exit-codes-and-ci)
- [Command-line reference](cli.md): the commands that the gate uses and the exit codes.
- [Report guide](reports.md): the reports in the artifacts.
- [Suite guide](suites.md): the suite and the mock behavior that the gate relies on.
- [Security design](security_design.md)
