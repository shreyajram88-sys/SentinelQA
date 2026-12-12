# Evaluation methodology

## Inputs

**Dataset**, `.json`: `{"name", "version"?, "description"?, "metadata"?, "cases": [...]}`.
`.jsonl`: one case per line, optionally after a first line `{"_dataset": {"name": ...}}`.
A case is `{"case_id", "inputs": {}, "expected"?, "category"?, "tags"?, "metadata"?}`.
Unknown fields, repeated keys or ids and NaN are rejected. Blank lines are ignored.

**Prompt**: `{"name", "template", "version"?, "description"?, "system"?, "parameters"?}`.
`{{name}}` in `template` is replaced from case inputs; non-strings are written as JSON.
Placeholders are not allowed in `system`. Parameters: `temperature`, `max_tokens`.

**Suite**: `{"name", "evaluators": [{"id", "type", "config"}], "policy"?, "mock_behaviour"?}`.

Identity is a SHA-256 of content. Version labels and descriptions are not part of it.

## Evaluators

| type | config | passes when |
|---|---|---|
| `exact_match` | `case_sensitive`, `strip` | output equals `expected` |
| `contains` | `keywords`, `forbidden`, `mode` (`all`/`any`), `case_sensitive` | required present, forbidden absent; with neither, `expected` is required |
| `regex` | `pattern`, `full_match`, `ignore_case` | pattern matches |
| `json_schema` | `schema` | output is JSON satisfying the schema |
| `numeric_tolerance` | `abs_tolerance`, `rel_tolerance` | number is close to `expected` |
| `length` | `min_chars`, `max_chars`, `min_words`, `max_words` | within limits |

`json_schema` supports only `type`, `enum`, `const`, `properties`, `required`,
`additionalProperties`, `items`, `minItems`, `maxItems`, `minLength`, `maxLength`, `pattern`,
`minimum`, `maximum`. Any other keyword is rejected. Regex patterns come from the suite author
and are not protected against catastrophic backtracking.

## Case outcomes and metrics

A case is **passed** (all evaluators pass), **failed**, or **errored** (prompt, provider or
evaluator problem). Errored cases are kept and never counted as quality failures.
`pass_rate = passed / (passed + failed)`; `error_rate = errored / total`; each evaluator also
has its own pass rate.

## Verdicts

A regression needs **both** a drop beyond the policy's tolerance and statistical evidence
(exact McNemar p ≤ 0.05 on paired cases). Every comparison also records a classification.

Checked in this order; the first that applies stops the comparison:

| condition | classification | verdict |
|---|---|---|
| dataset, evaluators, provider, model, parameters or seed differ, a run did not complete, or results or a metric are unusable | `invalid_comparison` | INCONCLUSIVE |
| a case has no result in one run | `insufficient_data` | INCONCLUSIVE |
| either run exceeds `max_error_rate` | `insufficient_data` | INCONCLUSIVE |
| fewer than `min_cases` cases evaluated **in both runs** | `insufficient_data` | INCONCLUSIVE |

Otherwise, for the pass rate and each evaluator, and for the pass rate of each category:

| condition | classification | verdict |
|---|---|---|
| drop beyond tolerance and significant | `regression` | REGRESSION |
| drop beyond tolerance, not significant (pass rate and evaluators) | `inconclusive` | INCONCLUSIVE |
| excluded cases could hide a drop beyond tolerance (see Errors) | `inconclusive` | INCONCLUSIVE |
| rise of at least `min_improvement`, significant, nothing excluded | `significant_improvement` | IMPROVEMENT |
| anything else | `no_meaningful_change` | PASS |

- **Tolerances** are `max_pass_rate_drop` and `max_metric_drop` (default 0.05, per evaluator with
  `metric_max_drop`). A significant drop inside the tolerance passes.
- **Multiple tests.** The pass rate is the primary test and is not adjusted. All evaluator and
  category p-values form **one** Holm family. A category with no paired case has no p-value and
  is not a member; with a single category, none is (it repeats the pass rate).
  Each p-value is two-sided and only drops count as regressions, so the chance of a false
  regression when nothing changed is at most about 2.5% from the pass rate and 2.5% from the
  family, 5% together. This assumes independent cases and one comparison: rerunning until a
  result changes raises it. The price of one family is that each added evaluator or category
  makes the others need more evidence.
- **Categories** use `max_pass_rate_drop`. A drop that is not significant is only a warning,
  because one case in a small category is a large percentage.
- **Offsetting changes** (some cases newly failing while others newly pass) are reported as a
  warning and do not change the verdict. An unchanged pass rate does not show unchanged
  behaviour. A limit that blocks on churn is not available yet.
- **Errors.** Errored cases are never counted as passes or failures. A run above
  `max_error_rate` (default 0) stops the comparison; the rate is of the whole run, not of each
  category. Within it, excluded cases are listed and block IMPROVEMENT. The pass rate, each
  evaluator and each category are then INCONCLUSIVE if any of these holds, with shares taken
  of **all** cases in that slice (paired plus excluded):
  - no case in it could be paired;
  - cases that passed before and have no candidate result exceed the tolerance, however many
    other cases improved;
  - the worst case exceeds the tolerance: an unknown baseline side counted as passed and an
    unknown candidate side as failed.

  One allowed error in a small category can therefore block. Rates shown in a comparison cover
  paired cases only.
- **PASS is not proof of equivalence.** When the confidence interval still allows a drop beyond
  the tolerance, the verdict carries an `insufficient evidence` warning. With the default 5%
  tolerance, identical results need about 73 cases to lose it.
- **Dataset drift.** When datasets differ, added, removed and changed case ids and category
  counts are recorded. Reports do not show this detail yet.

The candidate run's suite supplies the policy, which is recorded with the run. Anyone who can
edit a suite can therefore loosen the gate; review suite changes like code. The 0.05
significance level is not configurable yet.

## Compatibility and rollback

- Current code reads comparisons stored by earlier versions.
- Commit `57b3b09` cannot read comparisons written by current code: it rejects the added
  `analysis` field. After rolling back to it, newer comparison records are unreadable.
- Recomputing a stored pair of runs can give a different verdict than the one recorded then,
  because the classification rules changed. Stored records keep their original verdict.
- Report JSON keeps the same keys and `schema_version` 1, but meanings differ: `method` is
  `paired_threshold`, `regressed` means a confirmed regression, comparison rates cover paired
  cases, `inconclusive_causes` has new values and `reasons` includes warnings. The unchanged
  version number is not a promise of the same meaning.
- `scripts/prompt_gate.sh` relies on exit codes only. Other consumers of reports, stored
  comparisons or command output have not been checked.

## Paired statistics

`engine/pairing.py` and `engine/statistics.py` analyse two runs case by case. Verdicts use the
McNemar test, the Newcombe interval and Holm; the bootstrap is not used yet. Every difference is
**candidate minus baseline**.

**Pairing.** Results are matched on `case_id`; duplicate ids, conflicting categories and ids
outside the given dataset are errors. A case that either run errored, did not record or did not
score is left out of the 2x2 table and listed with what each side had. Rates cover only the
remaining pairs, so check the exclusions before reading a higher rate as an improvement.

| function | method |
|---|---|
| `mcnemar_exact` | two-sided exact McNemar: binomial test on the discordant pairs |
| `newcombe_interval` | Newcombe (1998) square-and-add interval, method 10: Wilson intervals of both rates combined with a continuity-corrected phi |
| `bootstrap_paired` | percentile bootstrap of the mean difference and relative change of latency, tokens or cost; 10,000 resamples of whole pairs, fixed seed |
| `holm_adjust` | Holm step-down adjustment of a family of p-values |

Assumptions and limits:

- Cases are independent of each other and stand for the inputs you care about. A hand-picked
  golden set supports conclusions about that set more than about production traffic.
- McNemar tests only whether the two kinds of disagreement are equally likely. It needs at
  least 6 disagreements in one direction to reach p < 0.05, however large the drop looks.
  An exact test is conservative on small samples.
- The interval is approximate. It and the test are computed separately and can disagree near
  the boundary. The formulas follow the reference code of Fagerland et al. (R package
  `contingencytables`); no published numeric example was checked.
- Cache hits are excluded from latency and cost. Latency is that of the successful attempt and
  excludes retries and waiting.
- Below 10 pairs the bootstrap reports means only. On small or skewed samples its interval can
  be too narrow, and identical differences give a zero-width interval, which is not certainty.
- A relative interval is given only when every baseline value is positive.

## Exit codes and CI

| code | meaning |
|---|---|
| 0 | pass or improvement; without `--baseline` it only means every case executed |
| 1 | regression |
| 2 | inconclusive, or cases failed to execute |
| 3 | usage, input, configuration or unexpected error |

A failure while Python is still importing the package can exit 1 before the CLI takes control.

`.github/workflows/evaluation.yml` runs the demo as a self-test, then, on pull requests,
`scripts/prompt_gate.sh`: the base branch's prompt becomes the baseline and the pull request's
prompt is compared with it. It covers only the customer-classifier prompt, uses the mock, and
takes the dataset and suite from the pull request.

## Operational limits

- One run is capped by `MAX_EVALUATION_REQUESTS` (default 100) and `EVALUATION_TOKEN_BUDGET`.
  Larger datasets need higher limits, or the extra cases error and the verdict is inconclusive.
- `total_tokens` includes the recorded usage of cached responses; the budget does not.
- Runs are matched on the requested model name, not the model identity a provider reports back.

## Privacy

| Data | Database | JSON/HTML reports |
|---|---|---|
| Dataset name, version, hash | yes | yes |
| Case ids and categories | yes | yes |
| Case inputs, expected values, tags, metadata, description | **yes, plaintext** | no |
| Prompt and system text | **yes, plaintext** | no (name, version, hash) |
| Model responses and failure detail | only if `STORE_RESPONSE_CONTENT=true` | only if stored |
| SHA-256 of each response | yes | yes |

`STORE_RESPONSE_CONTENT` (default `false`) controls **responses only**. It does not protect
datasets or prompts. It applies when a run is recorded: reports for a run recorded with storage
on still include its text. The database is not encrypted and has no access control of its own,
so protect the file with operating system permissions and keep sensitive or personal data out
of datasets until redaction or encryption exists (planned, Phase 4).

Hashes are not anonymisation. A response that is short or predictable, such as a label, can be
recovered by hashing guesses, and content hashes reveal when two contents are identical.
