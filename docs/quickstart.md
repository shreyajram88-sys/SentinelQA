# Quickstart: evaluate your own prompt

You will build a small evaluation from scratch, record a **baseline**, change the prompt, and
watch SentinelQA report a **regression**. Each run leaves a JSON and an HTML report.

Everything here uses the offline **mock provider**: no API key, no network and no cost. The mock is
a script that follows the category guide written in the prompt. It demonstrates the workflow and
says nothing about how a real language model would answer, so the numbers below are not a
measurement of model quality.

## Before you start

- You have cloned the repository and finished the [Windows setup](../README.md#windows-setup), so
  `.venv\Scripts\python.exe` exists.
- Use **Windows PowerShell 5.1**, the version this guide was checked with, and stay in **one
  window** for the whole guide: one step sets an environment variable that a separately started
  window may not have.
- Open the window in the **project root** (the folder that holds `README.md`) and do not change
  directory: every path below is relative to it.
- The guide runs SentinelQA as `& $py -m sentinelqa`, which works without activating the virtual
  environment. The installed `sentinelqa` command does the same.
- In a hurry? `sentinelqa init` writes a ready-made example instead of the files below.

## 1. Create a sandbox and isolate its database

SentinelQA stores runs and baselines in a database. By default that is `data\sentinelqa.db` in the
current directory. To keep this guide away from any database you already use, it points
SentinelQA at a database of its own inside a new folder, `my-eval`.

```powershell
if (Test-Path my-eval) { throw "my-eval already exists. Finish or clean up the earlier attempt first (see Clean up)." }
New-Item -ItemType Directory -Path my-eval | Out-Null

# Remember your current value once. The marker stops a second paste from overwriting it.
if (-not (Test-Path Variable:quickstartInitialized)) {
    $hadPreviousDatabaseUrl = Test-Path Env:DATABASE_URL
    $previousDatabaseUrl = $env:DATABASE_URL
    $quickstartInitialized = $true
}

$env:DATABASE_URL = "sqlite:///./my-eval/quickstart.db"

if ($env:DATABASE_URL -ne "sqlite:///./my-eval/quickstart.db") {
    throw "Quickstart database URL is not set correctly."
}

$py = ".venv\Scripts\python.exe"
```

If either check prints an error, **stop and fix it before you continue**: when you paste the block
into a console, the lines after a failed check still run.

What this does:

- The `DATABASE_URL` environment variable **overrides** both the default database and any
  `DATABASE_URL` in a `.env` file. The path is relative to the current directory, so the database
  becomes `my-eval\quickstart.db`.
- The `if` block saves whether the variable existed and its value, so [Clean up](#clean-up) can
  restore it. A separate marker variable, `$quickstartInitialized`, records that this has been
  done, so pasting the block a second time cannot overwrite your original value. The marker does
  not look at the URL, so it also works if your original value is already the quickstart URL.
- The check only confirms that the variable holds exactly the value shown. It cannot protect you
  if you change the URL by hand afterwards, so keep it as written.
- **Run every command in this guide, including the optional `db upgrade` and `compare`, in this
  same PowerShell window.** A separately started window may not have the setting, and its commands
  would then use your normal database (by default `data\sentinelqa.db`). Before running a command
  anywhere else, check `$env:DATABASE_URL` for the exact quickstart URL. If commands did run
  against your normal database by accident, see [Clean up](#clean-up).

The sandbox folder is yours: it is not part of the repository, and `git status` will list it as
untracked. Do not commit it.

## 2. Create a dataset

A **dataset** holds the cases: an input and the answer you expect. This one has 12 support tickets
in three categories (`billing`, `technical`, `other`) and expects each ticket to be labelled with
its category.

```powershell
@'
{
  "name": "quickstart-tickets",
  "version": "1.0.0",
  "cases": [
    {"case_id": "billing-1", "category": "billing", "inputs": {"message": "I was charged twice this month"}, "expected": "billing"},
    {"case_id": "billing-2", "category": "billing", "inputs": {"message": "Please refund my last invoice"}, "expected": "billing"},
    {"case_id": "billing-3", "category": "billing", "inputs": {"message": "My payment did not go through"}, "expected": "billing"},
    {"case_id": "billing-4", "category": "billing", "inputs": {"message": "I need a copy of my invoice"}, "expected": "billing"},
    {"case_id": "technical-1", "category": "technical", "inputs": {"message": "The app shows an error on login"}, "expected": "technical"},
    {"case_id": "technical-2", "category": "technical", "inputs": {"message": "The page freezes when I upload"}, "expected": "technical"},
    {"case_id": "technical-3", "category": "technical", "inputs": {"message": "There is a bug in the export"}, "expected": "technical"},
    {"case_id": "technical-4", "category": "technical", "inputs": {"message": "The mobile app will crash on start"}, "expected": "technical"},
    {"case_id": "other-1", "category": "other", "inputs": {"message": "Thanks for the quick help"}, "expected": "other"},
    {"case_id": "other-2", "category": "other", "inputs": {"message": "Do you have an office in Berlin"}, "expected": "other"},
    {"case_id": "other-3", "category": "other", "inputs": {"message": "Just saying hello"}, "expected": "other"},
    {"case_id": "other-4", "category": "other", "inputs": {"message": "What are your opening hours"}, "expected": "other"}
  ]
}
'@ | Set-Content -Encoding utf8 my-eval\tickets.json
```

Twelve cases are enough for the default policy, which needs at least ten cases evaluated in both
runs. (File formats are in the [methodology](evaluation_methodology.md#inputs).)

## 3. Create two prompts

A **prompt** is the template that turns a case's input into a request. `{{message}}` is replaced by
each case's `message`. **Version 1** has a good category guide. **Version 2** is the "change" you
want to test: someone trimmed the guide so that it names keywords that rarely occur.

```powershell
@'
{
  "name": "ticket-router",
  "version": "1",
  "system": "You route support tickets. Reply with only the category name.",
  "template": "Choose one category using this guide:\n- billing: refund, invoice, charged, payment\n- technical: error, crash, bug, freezes\n- other: anything else\n\nCustomer message:\n{{message}}"
}
'@ | Set-Content -Encoding utf8 my-eval\prompt_v1.json

@'
{
  "name": "ticket-router",
  "version": "2",
  "system": "You route support tickets. Reply with only the category name.",
  "template": "Choose one category using this guide:\n- billing: refunded\n- technical: exception\n- other: anything else\n\nCustomer message:\n{{message}}"
}
'@ | Set-Content -Encoding utf8 my-eval\prompt_v2.json
```

The mock needs the prompt to look like this, because it reads the guide in the prompt text:

- one line per category in the form `- name: keyword, keyword`, at the start of the line, with the
  name in lowercase letters and underscores;
- the exact text `Customer message:` before the case's message;
- a keyword counts when it appears as a whole word, ignoring case; the category with the most
  matches wins, and with no match at all the answer is `other`.

That is why the `other` cases pass in both versions, and why version 2 breaks the `billing` and
`technical` cases. The rules are in the [suite guide](suites.md#mock_behaviour).

## 4. Create a suite

A **suite** says how to judge the answers: here one evaluator, `exact_match`, checks that the
answer equals the case's `expected` label. `mock_behaviour` selects the keyword-following mock.

```powershell
@'
{
  "name": "quickstart",
  "mock_behaviour": "keyword_classifier",
  "evaluators": [
    {"id": "label_exact", "type": "exact_match"}
  ]
}
'@ | Set-Content -Encoding utf8 my-eval\suite.json
```

The suite also holds the policy (the thresholds for a regression). This one uses the defaults.
More evaluators and options are in the [suite guide](suites.md).

PowerShell 5.1's `Set-Content -Encoding utf8` writes a byte-order mark. SentinelQA reads that
without trouble.

## 5. Optional: create the database

```powershell
& $py -m sentinelqa db upgrade
```

You can skip this. `run` and `compare` create and update the database themselves. It creates
`my-eval\quickstart.db` and prints `database is up to date`.

## 6. Run the baseline

The **baseline** is the run you trust: version 1 of the prompt. `--set-baseline quickstart` stores
it under the name `quickstart`. `--provider mock` is given explicitly so that the guide cannot use
any provider your settings might name.

```powershell
& $py -m sentinelqa run --provider mock --dataset my-eval/tickets.json --prompt my-eval/prompt_v1.json --suite my-eval/suite.json --set-baseline quickstart --report-dir my-eval/reports
```

Expect output like this. The run id differs on every run, and the exact layout can change between
versions:

```text
run 4d022a3015444fd090075e83af77afc4 [mock/mock-keyword-classifier-1]
  cases 12: passed 12, failed 0, errored 0
  pass rate 100.0%
    label_exact: 100.0%
report: my-eval\reports\4d022a3015444fd090075e83af77afc4.html
baseline saved: quickstart
```

All 12 cases pass and the exit code is 0 (check it with `$LASTEXITCODE`). Without `--baseline`
there is nothing to compare, so exit 0 only means that every case ran, and nothing about quality.
A baseline is saved only when the command exits with 0.

## 7. Run the candidate

The **candidate** is the run you want to judge: version 2 of the prompt, compared with the
baseline.

```powershell
$candidate = & $py -m sentinelqa run --provider mock --dataset my-eval/tickets.json --prompt my-eval/prompt_v2.json --suite my-eval/suite.json --baseline quickstart --report-dir my-eval/reports 2>&1
$candidate
$candidateExit = $LASTEXITCODE
$candidateExit
```

Expect an excerpt like this (the full output has more lines, and run ids differ):

```text
run 11fbc2ae14c546099e47e72bae6b27db [mock/mock-keyword-classifier-1]
  cases 12: passed 4, failed 8, errored 0
  pass rate 33.3%
  VERDICT: REGRESSION (exit 1)
    classification: regression
    - pass_rate fell from 100.0% to 33.3% (allowed drop 5.0%, p = 0.00781)
    newly failing: billing-1, billing-2, billing-3, billing-4, technical-1, technical-2, technical-3, technical-4
report: my-eval\reports\11fbc2ae14c546099e47e72bae6b27db.html
```

The exit code is **1**. What it says:

- **Eight cases that passed before now fail**, the four `billing` and the four `technical`
  cases. The pass rate fell from 100% to 33.3%.
- **The overall pass-rate test confirmed the regression.** The drop is far beyond the allowed 5
  points, and the exact paired test (it looks at the cases that changed between the runs) gives
  p = 0.0078. A small p-value means the drop is unlikely to be chance; the default threshold is
  0.05.
- **The evaluator and the categories were not confirmed on their own.** The full output lists
  them. The evaluator's p-value (0.0078) is adjusted for the other tests, and the adjusted 0.0625 is
  above 0.05. A category here has four cases, and even four failures out of four give p = 0.125,
  so a category of this size cannot be confirmed. Read this regression as the verdict of the
  overall pass rate.
- **The classification** (`regression`) is a more specific label for the verdict; see
  [Classifications](reports.md#classifications).
- This change was deliberately large enough to show a regression on a 12-case dataset. A smaller
  change can give PASS or INCONCLUSIVE, see [What the results mean](#what-the-results-mean).
- The candidate is not saved as a baseline: that needs `--set-baseline`, and a regressing run is
  never saved as one.

## 8. Compare again, without running anything

`compare` takes a run that is already stored and compares it with a baseline. It **does not run
the model again**; it recomputes the comparison and writes the reports. It needs the candidate's
run id: the first line below picks it out of the `run <id>` line of the output saved in
`$candidate`. If step 7 printed an error instead of a `run` line, fix that first.

```powershell
$runId = ($candidate | Select-String -Pattern '^run ([0-9a-f]{32})').Matches[0].Groups[1].Value
$runId
& $py -m sentinelqa compare --run $runId --baseline quickstart --report-dir my-eval/recheck
$LASTEXITCODE
```

It prints the same verdict (REGRESSION, exit 1) and writes the reports of that run to
`my-eval\recheck`. Writing them to the same directory as before would replace that run's reports.
See [`compare`](cli.md#compare-compare-a-stored-run-with-a-baseline).

## 9. Read the reports

Each run has two reports of the same data, named after its run id:

| File | For |
|---|---|
| `my-eval\reports\<run-id>.html` | People: open it in a browser |
| `my-eval\reports\<run-id>.json` | Programs: scripts and tools |

```powershell
Get-ChildItem my-eval\reports, my-eval\recheck
```

To open the candidate's HTML report, run `Invoke-Item "my-eval\reports\$runId.html"`. (This is an
ordinary way to open a file; it was not tested for this guide.) The page has
15 sections: start with **Summary** and **Why**.

To read the JSON from PowerShell:

```powershell
$report = Get-Content -Raw -Encoding UTF8 "my-eval\reports\$runId.json" | ConvertFrom-Json
$report.explanation.verdict
$report.explanation.classification
$report.comparison.newly_failing -join ", "
```

Treat text in a JSON report as data, not as something safe to paste into a web page. What each
section and field means, and what the reports leave out, is in the
[report guide](reports.md).

## What the results mean

| Verdict | Exit code | Meaning |
|---|---|---|
| PASS | 0 | No confirmed regression. For example, a harmless rewording (below). |
| IMPROVEMENT | 0 | A confirmed rise, with nothing else in doubt |
| REGRESSION | 1 | The engine confirmed a drop beyond the allowed one with statistical evidence |
| INCONCLUSIVE | 2 | The comparison could not decide: too few cases, runs that cannot be compared, errors, or too little evidence |

Exit code **3** is not a verdict. It means a usage error, bad input or configuration, an unknown
baseline or run, an existing baseline name used without `--replace`, or a report that could not
be written. The full table is in the [command-line reference](cli.md#exit-codes).

Two more things you can try, in the same window:

```powershell
# A harmless rewording of prompt v1: expect PASS (exit 0)
(Get-Content -Raw -Encoding UTF8 my-eval\prompt_v1.json) -replace 'Choose one category','Pick one category' | Set-Content -Encoding utf8 my-eval\prompt_v3.json
& $py -m sentinelqa run --provider mock --dataset my-eval/tickets.json --prompt my-eval/prompt_v3.json --suite my-eval/suite.json --baseline quickstart --report-dir my-eval/reports
```

When this guide was tested, the rewording gave `VERDICT: PASS` with classification
`no_meaningful_change` (which is not a claim that the two prompts are equivalent). Also when it
was tested, a dataset of only **8 cases** (not one of the files above) compared with an 8-case
baseline gave `VERDICT: INCONCLUSIVE`, classification `insufficient_data` and exit code 2, because
the policy requires at least 10 cases evaluated in both runs. A change that breaks only a few
cases can end as PASS or INCONCLUSIVE too: the paired test needs at least six cases to move the
same way before it can confirm a drop. How the verdict is decided is in the
[methodology](evaluation_methodology.md#verdicts).

## Try your own data

Replace the dataset, the prompts and the suite with your own, in the same format. The mock only
understands prompts written like the sample. To test a real model, which is outside this guide, use
a free local one ([Local models with Ollama](../README.md#local-models-with-ollama-free)) or Groq
with an API key and a budget
([Groq provider and cost limits](../README.md#groq-provider-and-cost-limits)).

**Baseline names.** `--set-baseline NAME` creates a baseline. If `NAME` already exists in the
database, the command stops before running anything, with `baseline already exists` and exit code
3. `--baseline NAME` is different: it only compares a run with a baseline that already exists.
`--replace` is not a cleanup command and deletes nothing. It only allows `--set-baseline` to
overwrite a name that is already in use, and the overwrite happens only if the command exits with
0 (with `--baseline`, a PASS or IMPROVEMENT). A regressing or inconclusive run never replaces a
baseline, with or without `--replace`. See
[Baselines](cli.md#baselines-lookup-and-saving).

To run this guide again in the same database, use a new baseline name, for example
`--set-baseline quickstart2` in step 6 and `--baseline quickstart2` in step 7. The simplest repeat
is to [clean up](#clean-up) first and start from step 1.

## Clean up

Nothing below needs the quickstart database, so start by restoring the environment variable.
**Do this in the same window as step 1.** The block restores your original value (or removes the
variable if there was none), and then removes the marker and the saved values, so that a later
fresh quickstart starts clean. In a window where step 1 was not run, it changes nothing.

```powershell
if (Test-Path Variable:quickstartInitialized) {
    if ($hadPreviousDatabaseUrl) {
        $env:DATABASE_URL = $previousDatabaseUrl
    } else {
        Remove-Item Env:DATABASE_URL -ErrorAction SilentlyContinue
    }
    Remove-Variable quickstartInitialized, hadPreviousDatabaseUrl, previousDatabaseUrl
} else {
    "Nothing to restore: step 1 was not run in this window."
}
```

Afterwards, later commands use your normal database again.

Then, still in the project root, list what is in the sandbox:

```powershell
Get-ChildItem my-eval -Recurse -File | Select-Object FullName
```

Expect the sample files, `quickstart.db` and the report files, and nothing else. **Only if that is
what you see**, delete the folder with a second command:

```powershell
Remove-Item my-eval -Recurse
```

`Remove-Item -Recurse` deletes the folder and everything in it **without asking**, which is why the
listing comes first, as a separate step.

- **Delete only `my-eval`.** Never delete the `data` folder or `data\sentinelqa.db` as part of
  cleaning up this guide.
- **If you ran commands before setting `DATABASE_URL`** (or in another window), the runs and the
  baseline `quickstart` were stored in your normal database, `data\sentinelqa.db` unless you changed
  it. Do **not** delete or edit that database to undo it: it may hold real runs and baselines.
  The commands also applied any pending database migrations to it, as every SentinelQA command
  does. The new runs and the baseline `quickstart` stay there; they do not change your other runs
  or baselines. There is no command to remove runs or baselines, so use a different baseline name
  next time.

## Next steps

- [Command-line reference](cli.md): every option, the exit codes and where files go.
- [Suite guide](suites.md): evaluators, the policy, and how the mock works.
- [Report guide](reports.md): what each section and field of the reports means.
- [Methodology](evaluation_methodology.md): how verdicts are decided and what the statistics mean.
