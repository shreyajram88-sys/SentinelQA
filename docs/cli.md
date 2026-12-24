# Command-line reference

SentinelQA has six commands: `db upgrade`, `init`, `run`, `compare`, `gate` and `demo`. This page describes what
each one does, its options and its exit codes. How verdicts are decided is in the
[methodology](evaluation_methodology.md); this page does not repeat it.

## Invocation

```text
.venv\Scripts\python.exe -m sentinelqa <command> [options]
```

Installing the package also creates a `sentinelqa` command in the environment's `Scripts` (or
`bin`) folder. `sentinelqa <command>` and `python -m sentinelqa <command>` are the same. If you
installed an earlier version, repeat `python -m pip install --no-deps -e .` to get the command. If
Windows blocks `sentinelqa.exe`, use `python -m sentinelqa`. Set up the environment first: see [Windows setup](../README.md#windows-setup).

Run every command from the project root. Relative paths, the default database and the default
report directories are resolved from the current directory, and a `.env` file is read from there
too (see [Configuration](../README.md#configuration)). Settings such as `PROVIDER`, `DATABASE_URL`
and the request, token and cost limits come from the environment or that file. A `DATABASE_URL`
environment variable that you have set takes precedence over the `DATABASE_URL` in `.env`.

`--help` works on every command and exits 0. A command-line mistake (a missing required option, an
unknown option or a bad choice) prints the usage and exits **3**, not argparse's usual 2, so that a
mistake cannot look like an inconclusive verdict.

## `db upgrade`: apply migrations

```powershell
.venv\Scripts\python.exe -m sentinelqa db upgrade
```

It takes no options. It creates or updates the database at `DATABASE_URL` (default
`sqlite:///./data/sentinelqa.db`) and prints `database is up to date`.

You do not have to run it before `run`, `compare` or `demo`: each of them applies any pending
migrations itself before it starts.

## `run`: evaluate a prompt

```text
.venv\Scripts\python.exe -m sentinelqa run --dataset <file> --prompt <file> --suite <file> [options]
```

| Option | Required | Default | Meaning |
|---|---|---|---|
| `--dataset PATH` | yes | | Golden dataset, `.json` or `.jsonl` |
| `--prompt PATH` | yes | | Prompt file |
| `--suite PATH` | yes | | Evaluation suite file: evaluators, policy and, for the mock, its behaviour |
| `--provider {mock,groq,ollama}` | no | the `PROVIDER` setting (`mock` unless you changed it) | Model provider for this run |
| `--baseline NAME` | no | none | Compare the run with the stored baseline of this name |
| `--set-baseline NAME` | no | none | Save the run as the baseline of this name |
| `--replace` | no | off | Allow `--set-baseline` to overwrite an existing baseline |
| `--report-dir PATH` | no | `reports` | Directory for the report files |

File formats are described in the [methodology](evaluation_methodology.md#inputs). Any loading or
validation problem (unreadable or invalid JSON, unknown fields, repeated keys or case ids, a bad
policy value, an unknown evaluator type or an unknown mock behaviour) is reported as
`error: ...` and exits 3. These are checked before any run is created or any case is executed.

`--provider groq` needs `GROQ_API_KEY` and `GROQ_MODEL`, and it makes real, budgeted requests: see
[Groq provider and cost limits](../README.md#groq-provider-and-cost-limits). Without them the
command fails with exit 3. With the mock provider no key and no network are needed.

`--provider ollama` needs `OLLAMA_MODEL` and a running Ollama server on this computer: see
[Local models with Ollama](../README.md#local-models-with-ollama-free).

### What a run does

1. Loads the three files, applies migrations and executes every case with the chosen provider.
2. Stores the run and its case results in the database. A case that could not be completed (a
   provider, prompt-rendering or evaluator problem, or a budget limit) is kept and marked as an
   error; it is never counted as a quality failure.
3. Prints a summary of the run: counts, pass rate, evaluator pass rates, cache hits and errors by
   cause.
4. If `--baseline` is given, compares the run with that baseline, stores the comparison and prints
   the verdict with its reasons.
5. Writes the JSON and HTML reports and prints `report: <path of the HTML file>`.
6. If `--set-baseline` is given and the run passed, saves the baseline and prints `baseline saved:
   NAME`.

### With and without `--baseline`

| | Verdict | Exit code |
|---|---|---|
| With `--baseline` | PASS, IMPROVEMENT, REGRESSION or INCONCLUSIVE | 0, 0, 1 or 2 |
| Without `--baseline` | none: the report says the run was not compared | 0 if every case executed, 2 if any case errored |

Without a baseline there is nothing to compare, so exit 0 only means that every case ran. It says
nothing about quality.

### Baselines: lookup and saving

- `--baseline NAME` looks the baseline up **before** any case runs. A name that does not exist
  fails immediately with exit 3, so no model call is spent.
- A baseline names a stored run. Create one with `--set-baseline NAME` on an earlier run.
- `--set-baseline NAME` fails with exit 3 if `NAME` already exists, unless `--replace` is given.
  This is also checked before any case runs.
- **A baseline is saved only if the command's own exit code is 0.** Otherwise (a regression with
  exit 1, or an inconclusive run or a run without a baseline that has errored cases, with exit 2)
  it prints `baseline not saved: the run did not pass (NAME)` and exits with that same code. This
  holds with `--replace` too: a bad run never replaces a good baseline.
- You can combine the options. `--baseline main --set-baseline main --replace` compares the run
  with `main` and, if the verdict is PASS or IMPROVEMENT, makes this run the new `main`.

**Runs that have execution errors.** The suite's `max_error_rate` (default 0, a share of all
cases) is how many errored cases a comparison tolerates.

- *Without `--baseline`*, a run with any errored case exits 2 and is not saved as a baseline, even
  if `max_error_rate` is above 0. A first baseline therefore needs a run in which every case
  executed.
- *With `--baseline`, errors above the allowance* make the comparison INCONCLUSIVE
  (`insufficient_data`): exit 2, `baseline not saved: the run did not pass`, and the existing
  baseline stays as it was.
- *With `--baseline`, errors within the allowance* can still give PASS or IMPROVEMENT. The run is
  then saved as the baseline with exit 0, **errored cases included**; those cases are left out of
  later comparisons (see
  [Errors and missing cases](evaluation_methodology.md#errors-and-missing-cases)).
- The save step also refuses a run whose error rate exceeds its own allowance (exit 3). A
  comparison normally stops such a run first, with exit 2, so you should rarely meet that message.

### If the report cannot be written

The report is written **after** the run and the comparison have been stored. If writing it fails
(for example, the directory is not writable) the command prints `error: ...` and exits **3**, and
the baseline is not saved. That exit code refers to the report, not to the verdict: even a
REGRESSION is reported as 3. The message says that the run, and the verdict if there was a
comparison, were computed and stored, and gives the run id. To get the report without running
anything again, use `compare` (below) with that run id. `compare` always needs a baseline, so a
run made without `--baseline` can only be re-reported together with a comparison.

## `compare`: compare a stored run with a baseline

```text
.venv\Scripts\python.exe -m sentinelqa compare --run <run-id> --baseline <name> [--report-dir <dir>]
```

| Option | Required | Default | Meaning |
|---|---|---|---|
| `--run RUN_ID` | yes | | Id of a run that is already stored |
| `--baseline NAME` | yes | | Name of an existing baseline |
| `--report-dir PATH` | no | `reports` | Directory for the report files |

`compare` works only on what is already in the database. It **does not call a model**, loads no
dataset, prompt or suite file, and executes no case. It reads the stored run and the stored
baseline, decides the verdict under the policy recorded with the run, stores the comparison, prints
the verdict and writes the reports.

The run id is printed on the first line of a `run` summary: `run <id> [provider/model]`. An id or a
baseline name that is not found exits 3. Otherwise the exit code is the verdict's, as in the table
below.

## `replay`: repeat a stored run

```text
sentinelqa replay --run <run-id> --suite <file> [--provider mock|groq|ollama] [--report-dir <dir>]
```

`replay` runs a stored evaluation again and compares the result with the original. It takes the
dataset, prompt, parameters, seed, model and policy from the database, so later edits to your files
do not matter. It prints how many answers were exactly the same and exits with the verdict's code.
Use it to see how much a model varies, or whether it changed.

- `--suite` is needed because the database keeps only a hash of each evaluator's configuration. If
  the evaluators in the file are not the ones the run used, it exits 3 before calling a model.
- It **calls the model** of the original run. To repeat a Groq run you must add `--provider groq`,
  so that quota is never spent by accident. Another provider is refused.
- Ollama and Groq can change a model behind the same name. SentinelQA records the name only.
- With `REDACT_PII=true`, a run that was stored with recognisable personal data is refused.
- Timeouts, budgets and concurrency come from your current settings. No baseline is created.

## `baseline`: keep a baseline in a file

```text
sentinelqa baseline export <name> --output <file> [--replace]
sentinelqa baseline import <file> [--replace]
```

`export` writes a stored baseline to one JSON file. `import` loads that file into the current
database under the same name, so that `run --baseline <name>` can compare with it on another
computer or in CI. Importing the same file twice changes nothing.

- The file holds the **full text of the dataset and the prompt**, the run's settings and the scores.
  Model answers and score details are never written, even with `STORE_RESPONSE_CONTENT=true`.
- `--replace` is needed to overwrite an existing file, or to move a name that already points at
  another run.
- `import` rejects a file that is incomplete, or whose content does not match its checksum, and
  stores nothing. The checksum catches accidental edits; it does not prove who made the file.
- The usual comparison rules apply: the dataset, evaluators, provider and model must match, so a
  baseline made with a local model can only be compared where that model runs.

## `init`: create starter files

```text
sentinelqa init [directory]
```

It writes `evals/dataset.json`, `evals/prompt.json` and `evals/suite.json` under the directory
(default: the current one) and prints the commands to run next. If any of the three exists it writes
nothing and exits 3. The files are the customer-support example that `demo` uses, scripted for the
mock provider. They need no key.

## `gate`: compare with a Git revision

```text
sentinelqa gate --base-ref <revision> --prompt <file> --dataset <file> --suite <file>
                [--provider mock|groq|ollama] [--report-dir <dir>] [--summary <file>]
```

| Option | Default | Meaning |
|---|---|---|
| `--base-ref REV` | required | Git revision that holds the earlier prompt |
| `--prompt`, `--dataset`, `--suite` | required | Input files, as for `run` |
| `--provider` | the `PROVIDER` setting | `mock`, `groq` or `ollama` |
| `--report-dir PATH` | `reports/gate` | Reports go to its `base` and `candidate` folders |
| `--summary PATH` | none | Append a Markdown summary, for example to `$GITHUB_STEP_SUMMARY` |

It runs the prompt from the revision, then the current file, and compares them. Both runs use the
**current** dataset and suite, so a change to those is not what it measures. It must run inside the
Git repository, and the revision must be in the clone.

- It uses a temporary database and deletes it. `DATABASE_URL` and your baselines are not touched.
- The exit code is the verdict's (see [below](#exit-codes)). If cases of the earlier prompt did not
  execute, nothing is compared and it exits 2.
- **A prompt that the revision does not have is not compared.** It says so, writes a `no-base` file
  into the report directory and exits 0. A renamed prompt is therefore not checked.
- It removes the reports of an earlier gate from the report directory, and no other file.
- The summary holds counts and the verdict only, never case names or text.

The repository's `action.yml` wraps this command for GitHub Actions: see the
[README](../README.md#use-the-gate-in-another-repository).

## `demo`: the offline demonstration

```text
.venv\Scripts\python.exe -m sentinelqa demo [--root <project-dir>] [--report-dir <dir>]
```

| Option | Default | Meaning |
|---|---|---|
| `--root PATH` | the files in the package | A source checkout to read the demo inputs from |
| `--report-dir PATH` | `reports/demo` | Directory for the report files |

The demo evaluates a customer-support classifier. Its inputs ship inside the package, so it runs
from any folder. With `--root` it reads `datasets/golden/customer_support.json`,
`suites/customer_support.json` and `prompts/customer_classifier/baseline.json` and `degraded.json`
under that directory instead.

It runs the baseline prompt and saves it as the baseline `customer-support-demo` (replacing the one
from an earlier demo), runs the same prompt again and compares it, then runs the degraded prompt
and compares that. A report is written for each of those two comparisons.

- **Fixed database.** It always uses `sqlite:///./data/demo.db`. It ignores the `DATABASE_URL`
  setting, so it never touches your normal database. The path, like `--report-dir`, is relative
  to the current directory.
- **Always the mock provider.** It ignores the `PROVIDER` setting, makes no network call and needs
  no key. The mock is scripted to follow the category guide in the prompt, so the demo shows the
  workflow, not how a real model would behave.
- **Expected outcome.** The unchanged prompt must give PASS and the degraded prompt REGRESSION. If
  so it prints `Demo succeeded: ...` and exits 0. Any other outcome prints `DEMO FAILED` and exits
  3. Note that exit 0 here means "the demo behaved as expected", although the second comparison
  is a REGRESSION.

Other settings, such as the request and token limits, still apply.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | `run` or `compare` with a baseline: PASS or IMPROVEMENT. `run` without a baseline: every case executed. Also a successful `db upgrade`, a successful `demo` and `--help`. |
| 1 | REGRESSION |
| 2 | INCONCLUSIVE; or, for a `run` without a baseline, at least one case errored |
| 3 | Usage error, invalid input or configuration, an unknown baseline or run, an existing baseline name without `--replace`, a report that could not be written, a failed demo or an unexpected failure |

Results and progress are printed to standard output, and error messages to standard error. An
unexpected exception exits 3 and never 1, so a crash cannot be mistaken for a regression. A
failure while Python is still importing the package can still exit 1: see
[Exit codes and CI](evaluation_methodology.md#exit-codes-and-ci). How a pull request gate uses these
codes, and how to run it locally, is in the [CI gate guide](ci_gates.md).

## Where files go

| What | Where | Notes |
|---|---|---|
| Database | `DATABASE_URL`, default `./data/sentinelqa.db` | `demo` always uses `./data/demo.db`. Not encrypted. `data/` is ignored by Git. |
| Reports | `<report-dir>/<run-id>.json` and `<report-dir>/<run-id>.html` | The run id is 32 hexadecimal characters. The directory is created if it does not exist. `reports/` is ignored by Git. |

- **A new run never overwrites another run's report**, because every run has its own id.
- **Re-reporting a run overwrites it.** `compare` on a run that already has a report replaces that
  run's two files, for example to add a comparison to a report that was written without one. An
  earlier report of the same run is replaced, so copy it first if you want to keep it.
- **Both files are written together**, as safely as the operating system allows, but not as one
  transaction. Each file is replaced atomically, and the previous pair is restored if publishing
  fails. A process that is killed part-way, or two commands that write the same run's reports at
  once, can still leave a mix of old and new files and leftover `.tmp` or `.bak` files. If that is
  possible, the error says which files may not match and where the backup is.
- The JSON and HTML reports leave out case inputs, expected values and prompt text. What is stored
  and what appears in a report is set out in the [methodology](evaluation_methodology.md#privacy).

## Examples

Steps 1 and 2 use the repository's own fixtures and the mock provider, so they need no key. Put the
run id that step 2 printed (`run <id> [...]`) into `$runId` before step 3.
If a baseline named `main` already exists in your database, step 1 stops with exit 3 and
`baseline already exists`; add `--replace` to overwrite it.

```powershell
$py = ".venv\Scripts\python.exe"

# Create the database (optional: every command does this itself).
& $py -m sentinelqa db upgrade

# 1. Run the good prompt and keep it as the baseline "main".
& $py -m sentinelqa run `
  --dataset datasets/golden/customer_support.json `
  --prompt prompts/customer_classifier/baseline.json `
  --suite suites/customer_support.json `
  --set-baseline main

# 2. Run the degraded prompt against it. This regresses, so the exit code is 1.
& $py -m sentinelqa run `
  --dataset datasets/golden/customer_support.json `
  --prompt prompts/customer_classifier/degraded.json `
  --suite suites/customer_support.json `
  --baseline main
$LASTEXITCODE

# 3. Write the same comparison again from the database, to another directory, without a model.
$runId = "paste the run id here"
& $py -m sentinelqa compare --run $runId --baseline main --report-dir reports\recheck

# 4. The offline demonstration.
& $py -m sentinelqa demo
```

To use a newer prompt as the baseline only if it passes, combine the options:

```powershell
& $py -m sentinelqa run `
  --dataset datasets/golden/customer_support.json `
  --prompt prompts/customer_classifier/baseline.json `
  --suite suites/customer_support.json `
  --baseline main --set-baseline main --replace
```

## Limits

- There is no command to list, show or delete runs, baselines, datasets or prompts, and none to
  export a run that is not a baseline. `compare` needs a run id that you noted from the `run` output or the report.
- `compare` re-evaluates under the policy recorded with the run, not under the current suite file.
- Only the mock, Groq and Ollama providers exist. The automated tests use
  simulated services; only the Ollama adapter has also been run by hand on a real model.
- The HTML report is intended for human readers and the JSON report for programmatic use.
  Although the JSON report has a schema version, backward compatibility of its fields and
  semantics is not currently guaranteed.
