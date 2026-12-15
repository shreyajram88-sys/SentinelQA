# Evaluation reports

Every `run` and `compare` writes two reports of the same run: a JSON file for programs and an HTML
file for people. This guide explains where they go, how to read them and what they leave out. How
verdicts are decided and what the statistics mean is in the
[methodology](evaluation_methodology.md); this page links to it and does not repeat it.

## What the two reports are

| | JSON report | HTML report |
|---|---|---|
| For | Programmatic use: scripts, CI steps, your own tooling | Human readers: open it in a browser |
| Contents | The whole report, including full lists | The same report, laid out in 15 sections |
| Limits | None on list length | Some lists are cut off (see [Display limits](#html-display-limits)) |

Both are generated from **the same JSON report dictionary**: the HTML is rendered from the JSON
data, so a value shown in the HTML comes from a field of the JSON report. The current
`schema_version` is `1`.

Although the JSON report has a schema version, backward compatibility of its fields and semantics is
not currently guaranteed. Do not build anything on the exact set of fields, the exact wording of
the text fields or the full list of status codes without checking each new version. The methodology
makes the same point: an unchanged version number is not a promise of the same meaning.

## Where reports are written

| | |
|---|---|
| Files | `<report-dir>/<run-id>.json` and `<report-dir>/<run-id>.html` |
| Run id | 32 hexadecimal characters, printed on the first line of a `run` summary |
| Default directory | `reports` (`demo` uses `reports/demo`) |
| Choosing it | `--report-dir` on `run`, `compare` and `demo` |
| Relative paths | Resolved from the current working directory |

The directory is created if it does not exist. The filename holds the run id and nothing else: a
comparison id or a baseline name is not part of it. A report therefore belongs to a **run**, and
writing a report for a run that already has one **replaces** its two files. That includes
`compare` with a different baseline: the new comparison replaces the earlier one in that run's
files, so copy a report first if you want to keep it. A new run always has a new id and never
overwrites another run's report.

The command-line options, the exit codes and the `compare` command are described in the
[command-line reference](cli.md): see [Where files go](cli.md#where-files-go),
[If the report cannot be written](cli.md#if-the-report-cannot-be-written) and
[`compare`](cli.md#compare-compare-a-stored-run-with-a-baseline).

### How the two files are written

The JSON and HTML files are staged together by one helper and then put in place. It keeps a copy of
any file it replaces. What that does and does not guarantee:

- Each single file is replaced atomically, so no file is ever half written.
- If publishing fails in an ordinary way (for example, a file cannot be replaced), the earlier files
  are restored and the command reports a report error.
- If restoring also fails, the error is a `ReportRecoveryError` that names the files that may not
  match and where their backups are. The backups are kept for recovery by hand.
- This is **not a transaction across the two files.** A reader can briefly see one new file and one
  old file. A process that is killed part-way can leave a mix of old and new files, together with
  leftover temporary (`.tmp`) or backup (`.bak`) files.
- Two commands writing the same run's reports at the same time are not coordinated: one can restore
  over the other's newer file.

## Reading a comparison

A report that compares a run with a baseline answers one question, "did it get worse?", in several
layers. They are separate fields with separate meanings.

| Term | What it is | Where |
|---|---|---|
| **Verdict** | The overall decision of the comparison | `explanation.verdict`, `comparison.verdict`; the banner of the Summary |
| **Classification** | A more specific reason for that verdict | `explanation.classification` |
| **Causes** | Machine-readable codes, each with a label, saying why a verdict is not a clean PASS | `explanation.causes` |
| **Reasons** | The engine's explanatory sentences; a warning is marked | `explanation.reasons` |
| **Case outcome** | The result of one case in one run | `cases[].status` |
| **Gate status** | Whether a measurement was configured, evaluated or available | `explanation.measurements.gates[].status` |
| **Gate outcome** | What an evaluated measurement concluded | `explanation.measurements.gates[].outcome` |

### Verdicts

A report contains one of four verdicts, or none:

| Verdict | Meaning (the rules are in [Verdicts](evaluation_methodology.md#verdicts)) |
|---|---|
| `pass` | No confirmed regression, and no reason to withhold a pass |
| `regression` | The engine confirmed a drop: beyond the allowed drop and supported by statistical evidence |
| `improvement` | A confirmed rise, with nothing else in doubt |
| `inconclusive` | The comparison could not decide, or something withholds a pass |

A report of a run without a baseline has no verdict. The enum in the source also contains
`infra_failure` and `dataset_changed` as verdict values, but the normal workflow never produces
them as verdicts, so you will not see them in a report's `verdict`. (`dataset_changed` is also a
cause code, listed below, and that one is produced.)

**`regression` is the engine's decision.** It is not a synonym for "a number got lower". A lower
observed rate is shown as an *observed decline* (`observed_decline`) and counts as a regression only
if the engine confirms it (`confirmed_regression`). A decline that is within the tolerance, or
without enough evidence, does not make a regression.

### Classifications

| Classification | Typically seen with |
|---|---|
| `regression` | a `regression` verdict |
| `significant_improvement` | an `improvement` verdict |
| `no_meaningful_change` | a `pass` verdict. This is not a claim that the runs are equivalent. |
| `inconclusive` | an `inconclusive` verdict from the statistical rules or a measurement gate |
| `insufficient_data` | an `inconclusive` verdict because too few cases could be compared |
| `invalid_comparison` | an `inconclusive` verdict because the two runs cannot be compared (different dataset, evaluators, provider, model, parameters or seed, or a run that did not complete) |

### Causes and reasons

Each cause is `{"code": "...", "label": "..."}`. The codes known today are `not_significant`,
`excluded_cases`, `offsetting_changes`, `measurement`, `missing_cases`, `execution_errors`,
`insufficient_data`, `incomplete_run`, `dataset_changed`, `evaluator_changed`, `config_changed`,
`missing_metric` and `invalid_results`. Treat the list as open: a code that the report builder does
not know is displayed as stored, and later versions may add codes. Do not depend on a closed set.

`reasons` is a list of `{"text": ..., "is_warning": ...}`. The text is the engine's own sentence,
unchanged. A warning (`is_warning` true) is an observation that did not decide the verdict.

## The HTML report

The report has **15 sections, always in this order and always all present**, whether or not the
run was compared with a baseline. What changes is their content: where there is nothing to show,
a section says why (for example "this run was not compared with a baseline") and never fills a gap
with a zero.

| # | Section (id) | Shows | When the data is absent |
|---|---|---|---|
| 1 | **Summary** (`summary`) | The verdict banner; classification; baseline and candidate runs; recorded, paired and excluded cases; errored cases; newly failing and newly passing cases | "none: not compared with a baseline"; a count that could not be made shows its status, not 0 |
| 2 | **Why** (`why`) | Lists of causes, reasons and warnings | A sentence that the run was not compared, or "No reasons were recorded." |
| 3 | **Method** (`method`) | The method note of the report | n/a |
| 4 | **Run and dataset** (`run`) | One column per run: ids, status, timestamps, dataset, prompt, suite, provider, model, seed, commit, evaluators | `not recorded` in a cell |
| 5 | **Thresholds** (`thresholds`) | Every policy setting, marked default or changed, and the limits derived from them | "No thresholds were applied" |
| 6 | **Overall comparison** (`overall`) | The pass rate: paired cases, both rates, difference, allowed drop, result, p-value, interval, worst case | "No rates were compared" with the reason |
| 7 | **Evaluator results** (`evaluators`) | One row per compared evaluator, with adjusted p-value and interval | Same kind of note as the overall comparison |
| 8 | **Category results** (`categories`) | One row per category with paired cases, rates and p-values | A note: not compared, comparison stopped, or not recorded |
| 9 | **Measurement gates** (`gates`) | The configured gates and their stored results | "No measurement gates were configured." and similar |
| 10 | **Run totals** (`totals`) | Whole-run latency, tokens and cost of each run, with the basis of each | "Run totals were not recorded." |
| 11 | **Excluded cases** (`exclusions`) | Cases that had no pass or fail on both sides, with counts | "Cases were not checked for exclusion" with the reason |
| 12 | **Execution errors** (`errors`) | Errors of each run: summary, by cause, evaluator failures, affected cases | "Error information was not recorded." |
| 13 | **Dataset drift** (`drift`) | Whether the datasets differ, with added, removed and changed case ids and category counts | A status sentence, for example "No drift was checked" |
| 14 | **Run metrics (candidate, whole run)** (`metrics`) | What the candidate run stored about itself, one value per row | "No metrics were stored for this run" |
| 15 | **Cases** (`cases`) | One row per case: id, category, status, failed evaluators, response | n/a |

The `id` is the HTML `id` of the section, so a link such as `report.html#gates` jumps to it.

### HTML display limits

The HTML shows at most **200 entries** in these lists:

- the excluded-cases list;
- **each** of the three tables in Execution errors (errors by cause, evaluator failures, affected
  cases);
- **each** of the three Dataset drift lists (added, removed, changed).

When a list is cut, the page says how many entries are left out, for example
`88 more are in the JSON report.` Only the HTML is shortened: the JSON report and the stored data
keep every entry.

**The Cases table is not capped.** It lists every case of the run, and no other table or list is
shortened. A run with many thousands of cases therefore produces a large HTML file. The limit is
selective: do not assume that every list in the report is limited to 200.

### HTML escaping and security

What the implementation does, and no more:

- All text taken from your data (dataset, prompt, suite, evaluator and category names, case ids and
  every other string) is HTML-escaped before it is placed in the page. A name such as
  `<script>x</script>` is shown as text. This has automated tests for hostile names.
- The page carries a `<meta>` Content-Security-Policy of `default-src 'none'; style-src
  'unsafe-inline'`. It is a meta tag in the document, **not** an HTTP response header.
- The styling is one inline `<style>` block. The generated page has no scripts, external
  resources, links, images or event handlers.

The policy is a restriction the browser applies to the page; its effect depends on the browser,
and this guide does not claim more than the escaping and the absence of scripts described above.
Report text may still be misleading if your data is.

**The JSON report is not HTML-escaped.** It holds the raw stored strings, so a name can contain
markup or other hostile text. Treat every string in it as untrusted data and escape it yourself if
you display it.

See [Security design](security_design.md) for the project's overall approach.

## The JSON report

A report has seven top-level fields:

| Field | Purpose |
|---|---|
| `schema_version` | The report format version: `1` |
| `method_note` | One fixed sentence on how the verdict is decided and which results have intervals |
| `run` | The run being reported: id, status, timestamps, configuration and stored metrics |
| `cases` | One record for each case of the run |
| `comparison` | The stored comparison with the baseline, or `null` |
| `baseline` | The baseline run, in the same shape as `run`, or `null` |
| `explanation` | The report's layout of the comparison: why it came out as it did |

### `run` and `baseline`

`run.config` records what was evaluated: `dataset_name`, `dataset_hash`, `prompt_name`,
`prompt_hash`, `provider`, `model`, `evaluators` (each with `evaluator_id`, a `type/version` string
and a `config_hash`), `parameters`, `seed`, `suite_name`, `dataset_version`, `prompt_version`,
`git_commit` and `policy`. Version, seed and commit can be `null`.

`run.metrics` is what the run stored about itself, and it can be `null` for a run without metrics:

| Field | Meaning |
|---|---|
| `total`, `passed`, `failed`, `errored` | Case counts. An errored case is not a failed one. |
| `provider_errors`, `evaluator_errors`, `render_errors` | Errored cases by kind |
| `pass_rate` | passed / (passed + failed). `null` if no case could be evaluated. |
| `error_rate` | errored / total |
| `evaluator_pass_rates` | The pass rate of each evaluator, by id |
| `mean_latency_ms` | Mean over successful, uncached calls. `null` if there were none, and `0.0` for the mock provider. |
| `total_tokens`, `estimated_cost_usd` | Stored totals. `null` when they are unknown, for example when a call did not report its usage. |

### `cases`

```json
{
  "case_id": "account-002",
  "category": "account",
  "status": "failed",
  "error_category": null,
  "error": null,
  "output_sha256": "d9298a10d1b0735837dc4bd85dac641b0f3cef27a47e5d53a54f2f3f5b2fcffa",
  "latency_ms": 0.0,
  "cached": false,
  "measured_latency_ms": null,
  "tokens": 39,
  "scores": [
    {"evaluator": "label_exact", "passed": false, "reason": "differs from expected value"},
    {"evaluator": "known_label", "passed": true, "reason": "matches pattern"}
  ]
}
```

- `status` is `passed`, `failed` or `errored`, explained [below](#case-outcomes-and-errors).
- `measured_latency_ms` is `null` for a failed call, a cache hit or a zero latency, which say
  nothing about how fast a model was. `latency_ms` is the recorded value.
- `output_sha256` identifies the response without storing it.
- A `response` field and, in a score, a `detail` field **exist only if response text was stored**
  (see [Privacy](#what-the-reports-leave-out)). Otherwise the keys are absent.

### `comparison`

`null` when the run was not compared. Otherwise it holds `baseline_name`, `baseline_run_id`,
`candidate_run_id`, `verdict`, `method` (`paired_threshold`), `inconclusive_causes`, `reasons`,
`deltas` (the pass rate and evaluator differences, each with `allowed_drop` and `regressed`),
`newly_failing`, `newly_passing` and `policy`.

The detailed analysis stored with the comparison is **not** in this field: it appears, laid out
for reading, under `explanation`. In `comparison.policy`, the fields added in later versions
(`significance_level`, `category_max_drop`, `max_unevaluated_passing_rate`,
`max_newly_failing_rate` and `max_relative_increase`) are **omitted while they hold their default
value**, so an absent key there means "default". To see every setting that applied, read
`explanation.thresholds.policy`, which lists all of them. The policy fields are described in the
[suite guide](suites.md#policy).

### `explanation`

| Field | Content |
|---|---|
| `compared` | `true` or `false` |
| `verdict`, `classification` | As above; `null` when not compared |
| `causes`, `reasons` | As above |
| `thresholds` | `policy`: every setting as `{"value": ..., "equals_default": ...}`; `derived`: significance level, interval confidence, the category limits and whether category rules were applied. `null` when not compared. |
| `metrics_evaluated` | `true` only if the engine tested the rates |
| `metrics` | The pass rate (`kind` `overall`) and each compared evaluator (`kind` `evaluator`): paired cases, both rates, difference, allowed drop, `observed_decline`, `confirmed_regression`, p-values, interval and worst-case difference |
| `categories` | `{status, reason, items}`: per-category results |
| `drift` | `{status, added, removed, changed, category_counts}` |
| `exclusions` | `{status, reason, paired, total, previously_passing_now_excluded, items}` |
| `errors` | `baseline` and `candidate`, each `{status, reason, run_status, recorded_cases, errored_cases, by_cause, evaluator_failures}` |
| `measurements` | `{status, reason, gates, run_totals}` |

### Absent, null and empty

The report uses each of these on purpose:

- **Absent key.** A conditional field that only exists in some reports: a case's `response`, a
  score's `detail`, and the default-valued newer fields of `comparison.policy`.
- **`null`.** "Not available", never zero. A run that was not compared has `comparison`,
  `baseline`, `explanation.verdict`, `explanation.classification` and `explanation.thresholds`
  set to `null`. Counts that could not be established (for example the paired cases of a comparison
  that stopped early) are `null` as well, with a `status` and `reason` beside them.
- **Empty list or object.** "Looked and found none", or "nothing applies": `causes: []`,
  `metrics: []` for an uncompared run, `gates: []` when no gate is configured, and an empty `items`.

Read a `status` and `reason` before you read a count next to them. For example an uncompared run
has `exclusions.status` `not_evaluated` with reason `not_compared`, and `drift.status`
`not_compared`; a comparison that stopped because the datasets differ has exclusions
`not_evaluated` with the classification (`invalid_comparison`) as reason, and categories and gates
`not_evaluated` with the reason `comparison_stopped`.

## Case outcomes and errors

A case in one run is `passed` (every evaluator passed), `failed` (an evaluator did not pass) or
`errored` (the case could not be completed). **An execution error is `errored`, never `failed`**,
so a provider outage cannot look like a quality drop. See
[Case outcomes and metrics](evaluation_methodology.md#case-outcomes-and-metrics) and
[Errors and missing cases](evaluation_methodology.md#errors-and-missing-cases).

The `error_category` of an errored case is `provider:<kind>`, `prompt_render` or `evaluator`. The
provider kinds known today are `authentication`, `rate_limit`, `timeout`, `connection`, `server`,
`model_unavailable`, `invalid_request`, `budget_exceeded` and `unknown`. A report shows
`unspecified` when no category was recorded. Treat categories as an open set that may grow.

`explanation.errors.<run>.by_cause` groups the errored cases by category, each with a `total` and
its `case_ids`. `evaluator_failures` counts cases per evaluator that could not be scored. One case
can fail several evaluators, so those counts overlap: they are not added to the errored cases.

### Category results

`explanation.categories.status` is:

- `evaluated`: two or more categories were compared;
- `no_applicable_results`, reason `single_category`: rates exist, but with one category no
  category rule applies;
- `not_evaluated`, reason `not_compared` or `comparison_stopped`;
- `unknown`: see below.

Each item has its own `status` (`paired`, or `no_paired_cases` when no case of that category could
be paired), its paired and excluded counts, both rates, the difference and p-values.
**`confirmed_regression` is `null` for every category.** The engine records no per-category
confirmation, so the report cannot say which category, if any, confirmed a regression; it only
gives the observed decline. Categories have no confidence intervals. See
[Categories](evaluation_methodology.md#categories).

### Dataset drift

`explanation.drift.status` is `changed`, `unchanged`, `unknown` or `not_compared`. When it is
`changed`, `added`, `removed` and `changed` list case ids and `category_counts` has the number of
cases per category in each dataset; otherwise those fields are `null`. Only ids and counts are
kept, never case content. `unchanged` means the compared runs have the same dataset hash. See
[Dataset drift](evaluation_methodology.md#dataset-drift).

**`unknown` is a compatibility state**: it is shown for an older stored comparison that has no
analysis. The current workflow does not normally produce it. The `unknown` status of the other
blocks (categories, exclusions, gates, errors) likewise means that the data it would need was not
stored or not supplied; the current workflow does not normally produce those either.

## Measurement gates and run totals

A gate is an optional limit on how much latency, tokens or cost may rise
([Measurement gates](evaluation_methodology.md#measurement-gates); the `max_relative_increase` policy
setting is in the [suite guide](suites.md#policy)). The report keeps two questions apart:

- **Status**: was a measurement available? For the block, `explanation.measurements.status` is
  `not_configured`, `not_evaluated`, `unknown`, `no_applicable_results` or `evaluated`. For one
  gate it is `measured`, `no_measurement`, `not_evaluated` or `unknown`.
- **Outcome**: what did the measurement conclude? A gate's `outcome` is `pass`, `regression` or
  `inconclusive`. A gate with too few usable paired measurements is `inconclusive`: for example a
  token gate with 12 usable pairs where 30 are required has outcome `inconclusive` and status
  `no_measurement`, and it withholds a pass.

Gate results are **copied from the stored comparison; the report does not recalculate them.** The
confidence intervals shown for the pass rate and for each evaluator are not adjusted for multiple
tests, so an interval that excludes zero does not by itself confirm a drop. Categories have no
intervals. Gate intervals are a different kind: paired percentile bootstrap intervals, with the
confidence divided among the configured gates.

`explanation.measurements.run_totals` holds the **whole-run** totals of each run (latency, tokens
and cost, each with a `basis` and a `reason`) and `latency_comparable`. They are what each run
stored, not the paired subset the gates measured, and no difference between them is worked out.
Related: [Policy](evaluation_methodology.md#policy) and
[Offsetting changes](evaluation_methodology.md#offsetting-changes).

## What the reports leave out

- **Not included:** case inputs, expected values, tags, metadata, and prompt and system text. The
  reports carry names, versions and hashes of datasets and prompts.
- **Responses** are left out unless `STORE_RESPONSE_CONTENT=true` when the run is recorded. If it
  is, the response appears in **both** reports (a `response` field in the JSON, the Cases table in
  the HTML); otherwise the HTML shows `(not stored)`.
- **Hashes** of each response (`output_sha256`) are always present. A hash is not anonymisation:
  a short or predictable response can be recovered by hashing guesses.

The full table of what is stored and what is reported is in the methodology's
[Privacy](evaluation_methodology.md#privacy) section and is not repeated here.

## A worked example

This is an excerpt of a report that SentinelQA's own `demo` command writes. It is **an
illustrative, deterministic mock-provider result**: the "model" is a script that follows the
category guide in the prompt, so these numbers say nothing about how a real model would perform.
The report is for the degraded prompt, compared with the baseline `customer-support-demo` (16
cases). This is an excerpt: fields and list entries are left out, and some numbers are rounded.
Run ids and timestamps differ from one execution to the next.

```json
{
  "schema_version": 1,
  "run": {
    "status": "completed",
    "config": {
      "dataset_name": "customer-support",
      "prompt_name": "customer-classifier",
      "prompt_version": "1.1.0-degraded",
      "provider": "mock",
      "model": "mock-keyword-classifier-1",
      "suite_name": "customer-support"
    },
    "metrics": {
      "total": 16, "passed": 5, "failed": 11, "errored": 0,
      "pass_rate": 0.3125, "error_rate": 0.0,
      "evaluator_pass_rates": {"label_exact": 0.3125, "known_label": 1.0, "one_word": 1.0}
    }
  },
  "comparison": {
    "baseline_name": "customer-support-demo",
    "verdict": "regression",
    "method": "paired_threshold",
    "inconclusive_causes": [],
    "deltas": [
      {"metric": "pass_rate", "baseline": 1.0, "candidate": 0.3125, "delta": -0.6875,
       "allowed_drop": 0.05, "regressed": true}
    ],
    "newly_failing": ["account-002", "account-003", "billing-001"],
    "newly_passing": []
  },
  "explanation": {
    "compared": true,
    "verdict": "regression",
    "classification": "regression",
    "causes": [],
    "metrics": [
      {"name": "pass_rate", "kind": "overall", "pairs": 16,
       "baseline_rate": 1.0, "candidate_rate": 0.3125, "difference": -0.6875,
       "observed_decline": true, "confirmed_regression": true,
       "p_value": 0.0009765625, "adjusted_p_value": 0.0009765625,
       "interval": {"low": -0.858, "high": -0.376, "confidence": 0.95, "method": "newcombe"}}
    ],
    "categories": {
      "status": "evaluated",
      "items": [
        {"name": "account", "status": "paired", "pairs": 3,
         "baseline_rate": 1.0, "candidate_rate": 0.3333, "difference": -0.6667,
         "p_value": 0.5, "adjusted_p_value": 1.0,
         "observed_decline": true, "confirmed_regression": null}
      ]
    },
    "drift": {"status": "unchanged", "added": null, "removed": null, "changed": null},
    "exclusions": {"status": "evaluated", "paired": 16, "total": 0, "items": []},
    "errors": {"candidate": {"status": "evaluated", "recorded_cases": 16, "errored_cases": 0}},
    "measurements": {"status": "not_configured", "gates": []}
  }
}
```

Read it from the top:

- The **verdict** is `regression` and the **classification** is also `regression`. 11 of 16 cases
  newly fail (`newly_failing` is shortened here to three ids).
- The pass rate fell from 100% to 31.25% (`difference` -0.6875), far beyond the allowed drop of
  0.05, and the exact paired test gives p = 0.00098. Both `observed_decline` and
  `confirmed_regression` are true. The interval is a Newcombe interval at 95%; its numbers are
  rounded here.
- The `account` category fell as well, but with three cases the evidence is weak: its adjusted
  p-value is 1.0, and `confirmed_regression` is `null` as for every category.
- Nothing is missing or errored: all 16 cases are paired, no case is excluded and none errored.
  The datasets are the same (`drift.status` `unchanged`). No gate is configured, so the gates
  block has status `not_configured` and an empty list.
- Mock caveats: the mock reports zero latency and zero cost, so a latency or cost gate would be
  inconclusive.

## Limits

- The JSON report has a schema version, but backward compatibility of its fields and semantics is
  not currently guaranteed.
- The HTML Cases table is not capped, so a large run gives a large HTML file. The 200-entry limit
  applies only to the excluded-cases list, the three error tables and the three drift lists.
- Strings in the JSON report are raw, not HTML-escaped, and are not anonymised.
- The report only presents what the comparison stored: it does not recalculate p-values, intervals
  or gate results.
- A category cannot be reported as the one that confirmed a regression: per-category confirmation
  is `null`.
- An `unknown` status, and cause codes or error categories that this page does not list, can
  appear for older stored data or later versions, and are displayed as stored.
- Writing the two files is not one transaction, and an interrupted or concurrent write can leave
  inconsistent files (see [How the two files are written](#how-the-two-files-are-written)).
- The report shows results of the deterministic evaluators only. There is no model-based judgement
  in a report.

## See also

- [Command-line reference](cli.md): where reports are written and what exit codes mean.
- [CI gate guide](ci_gates.md): how a pull request gate reads these reports, its eight results and
  the job summary, annotations and artifacts it produces. The codes are in
  [Exit codes and CI](evaluation_methodology.md#exit-codes-and-ci).
- [Suite guide](suites.md): evaluators and the policy that decides a verdict.
- [Methodology](evaluation_methodology.md): [verdicts](evaluation_methodology.md#verdicts),
  statistics and privacy.
- [Architecture](architecture.md#data-flow): how a run becomes a report.
- [Security design](security_design.md).
