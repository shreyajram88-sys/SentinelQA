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

## Verdicts (threshold-based)

Evaluated in this order:

1. **INCONCLUSIVE** if the runs are incompatible (dataset, evaluators, provider, model,
   parameters or seed differ, or a run did not complete), either run exceeds `max_error_rate`
   (default 0), fewer than `min_cases` (default 10) were evaluated, or a metric is missing.
2. **REGRESSION** if any rate drops by more than its allowed amount (default 0.05, overridable
   per evaluator with `metric_max_drop`).
3. **IMPROVEMENT** if a rate rises by at least `min_improvement` (default 0.05).
4. **PASS** otherwise.

The candidate run's suite supplies the policy, which is recorded with the run. Anyone who can
edit a suite can therefore loosen the gate; review suite changes like code.

These thresholds are practical tolerances. A difference on a small dataset may be noise;
statistical testing is planned for Phase 3.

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
