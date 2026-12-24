# Evaluation suite guide

A **suite** is the JSON file that tells SentinelQA how to judge a run: which evaluators score each
answer, which thresholds decide a regression, and (for the offline mock provider) how the scripted
model behaves. This guide describes every field and shows complete examples. How the verdicts and
statistics work is in the [methodology](evaluation_methodology.md); this page links to it and does
not repeat it.

## How a suite fits with datasets and prompts

A run needs three files, passed to [`run`](cli.md#run-evaluate-a-prompt):

| File | Holds | Format |
|---|---|---|
| Dataset | The cases: inputs and, usually, the expected answer | [methodology: Inputs](evaluation_methodology.md#inputs) |
| Prompt | The template that turns a case's inputs into a request | [methodology: Inputs](evaluation_methodology.md#inputs) |
| Suite | The evaluators, the policy and the mock behaviour (this page) | below |

Each case is rendered with the prompt, answered by the provider, and then scored by **every**
evaluator in the suite. A case passes only if all of them pass. Each evaluator's `id` is also the
name of its own metric, with its own pass rate, in reports and comparisons.

The suite is not stored with the dataset or the prompt: you can keep several suites for the same
dataset. The repository's own files are `suites/customer_support.json`,
`datasets/golden/customer_support.json` and `prompts/customer_classifier/`.

## A minimal suite

```json
{
  "name": "minimal",
  "evaluators": [
    {"id": "short_answer", "type": "length", "config": {"max_words": 20}}
  ]
}
```

The `policy` is optional and defaults to the values listed [below](#policy). `config` is optional
for an evaluator whose keys all have defaults. With no `mock_behaviour`, the mock provider answers
every case with the fixed text `mock response`.

## Top-level fields

| Field | Required | Type | Rules |
|---|---|---|---|
| `name` | yes | string | 1 to 200 characters. A label, recorded with each run as its suite name. It does not have to be unique and is not used to match runs. |
| `evaluators` | yes | list | At least one evaluator. See [Evaluators](#evaluators). |
| `policy` | no | object | Thresholds for comparing two runs. See [Policy](#policy). Default: all defaults. |
| `mock_behaviour` | no | string or `null` | How the mock provider answers. See [`mock_behaviour`](#mock_behaviour). |

Unknown fields are rejected everywhere in a suite, so a misspelled key is an error and never
silently ignored. A file with a repeated key in one object, `NaN` or `Infinity`, or invalid JSON
is also rejected.

### When errors are reported

The structure (field names, types, duplicate or reserved ids, policy values) is checked when the
file is loaded. What an evaluator needs (an unknown `type`, a bad `config`, an invalid regular
expression, an unsupported JSON Schema keyword) and an unknown `mock_behaviour` are checked when
`run` starts. Either way the message starts with `error:`, the exit code is 3, and **no run is
created and no case is executed**. There is no separate command that only validates a suite:
starting a `run` is the check. `compare` never reads a suite file.

## Evaluators

Each entry of `evaluators` has three keys:

| Key | Required | Rules |
|---|---|---|
| `id` | yes | 1 to 100 characters, **unique** within the suite, and not `pass_rate`, which is reserved for the overall pass rate. It names the evaluator's metric. Letters, digits and underscores keep it readable in reports. |
| `type` | yes | One of the six types below. |
| `config` | no | An object with the keys of that type. Default `{}`. Unknown keys are rejected. |

Use native JSON types in `config`: `true`, not `"true"`, and `0.5`, not `"0.5"`. The suite's
`policy` is strict about this, but evaluator configuration is currently more lenient: some values
are converted (for example the text `"yes"` was accepted as a boolean in a test of the current
version). Do not depend on that.

Two runs are only comparable if their evaluators are the same. See
[How suite changes affect results](#how-suite-changes-affect-results).

### Which types need `expected`

| Type | Needs the case's `expected` |
|---|---|
| `exact_match` | yes |
| `numeric_tolerance` | yes, and it must be a finite number |
| `contains` | only if neither `keywords` nor `forbidden` is set (then `expected` is the keyword) |
| `regex`, `json_schema`, `length` | no |

A case that lacks a required `expected` is an **error**, not a failure: it is stored as errored,
never counted as a quality failure, and it makes the run inconclusive unless the policy's
`max_error_rate` allows it. See [Errors and missing cases](evaluation_methodology.md#errors-and-missing-cases)
and [baselines with errors](cli.md#baselines-lookup-and-saving).

### `exact_match`

The output must equal `expected`.

| Key | Type | Default | Meaning |
|---|---|---|---|
| `case_sensitive` | boolean | `true` | When `false`, both sides are compared case-folded |
| `strip` | boolean | `true` | Remove leading and trailing whitespace from both sides first |

### `contains`

Required and forbidden keywords, matched as plain substrings (not whole words).

| Key | Type | Default | Meaning |
|---|---|---|---|
| `keywords` | list of non-empty strings | `[]` | Keywords the output must contain |
| `forbidden` | list of non-empty strings | `[]` | Keywords the output must **not** contain |
| `mode` | `"all"` or `"any"` | `"all"` | Whether every keyword or at least one is needed |
| `case_sensitive` | boolean | **`false`** | Note the default differs from `exact_match` |

A forbidden keyword fails the case first. With only `forbidden` set, the case passes if none
appears. With neither list set, the case's `expected` is the one required keyword (an empty
`expected` is an error, so it cannot match everything).

### `regex`

| Key | Type | Default | Meaning |
|---|---|---|---|
| `pattern` | string | **required** | A Python regular expression |
| `full_match` | boolean | `false` | The whole answer must match (after stripping whitespace). Otherwise the pattern may match anywhere in the answer. |
| `ignore_case` | boolean | `false` | Case-insensitive matching |

An invalid pattern is reported when the run starts. Patterns come from the suite author and are
not protected against catastrophic backtracking (see the methodology).

### `json_schema`

The whole output must be a JSON document that satisfies a schema.

| Key | Type | Default | Meaning |
|---|---|---|---|
| `schema` | object | **required** | The schema. The key is `schema`: `json_schema` is rejected. |

SentinelQA implements a deliberately small subset of JSON Schema and rejects anything else when
the run starts, so a schema is never half applied (see
[ADR 0002](decisions/0002-json-schema-subset.md)). Supported keywords:

| Keyword | Notes |
|---|---|
| `type` | A name or a list of names from `object`, `array`, `string`, `integer`, `number`, `boolean`, `null`. A boolean is not a number. A whole number written as `3.0` counts as an integer. |
| `enum`, `const` | A list of allowed values, or one required value. `true` and `1` are different values. |
| `properties`, `required`, `additionalProperties` | `additionalProperties` is `true`, `false` or a schema. Extra properties are allowed unless it is `false`. |
| `items` | One schema for every item. The list form is not supported. |
| `minItems`, `maxItems` | Array length, inclusive |
| `minLength`, `maxLength`, `pattern` | String length, and a regular expression that may match anywhere in the string |
| `minimum`, `maximum` | Inclusive bounds on numbers |

The annotations `$schema`, `title` and `description` are accepted and ignored. Everything else,
such as `$ref`, `anyOf`, `oneOf`, `allOf`, `not`, `format` or `patternProperties`, is rejected
with `unsupported schema keywords`. A failure reason names the schema path, never the output's
content. Output that is not valid JSON, or that contains `NaN` or `Infinity`, fails.

### `numeric_tolerance`

The output, read as a number, must be close to the case's `expected` number.

| Key | Type | Default | Meaning |
|---|---|---|---|
| `abs_tolerance` | number, at least 0 | `0` | Allowed absolute difference |
| `rel_tolerance` | number, at least 0 | `0` | Allowed difference relative to the larger value |

The two follow Python's `math.isclose`: the check passes if the difference is within **either**
tolerance. With both at `0` the numbers must be equal. An output that is not a plain finite number
fails (text with underscores such as `1_000`, `NaN` and `Infinity` are not numbers here).

### `length`

| Key | Type | Default | Meaning |
|---|---|---|---|
| `min_chars`, `max_chars` | integer, at least 0 | none | Limits on the length of the output in characters |
| `min_words`, `max_words` | integer, at least 0 | none | Limits on the number of whitespace-separated words |

At least one limit is required, and a minimum may not exceed its maximum. All limits are
inclusive. The characters are counted on the output as returned, without stripping it.

## Policy

The `policy` object sets the practical tolerances and evidence rules that turn two runs into a
verdict. Its validation is **strict**: a quoted number (`"0.05"`), a boolean where a number is
expected (`true` as `min_cases`), a value out of range or an unknown field is an error. Rates and
shares are fractions: `0.05` means five percentage points.

| Field | Type and range | Default | Meaning |
|---|---|---|---|
| `max_pass_rate_drop` | number, 0 to 1 | `0.05` | Largest tolerated drop of the overall pass rate |
| `max_metric_drop` | number, 0 to 1 | `0.05` | Largest tolerated drop of each evaluator's pass rate |
| `metric_max_drop` | object: evaluator `id` to number, 0 to 1 | `{}` | Per-evaluator override of `max_metric_drop`. Only the named evaluators are affected, and every key must be an evaluator `id` of this suite. |
| `min_improvement` | number, above 0 up to 1 | `0.05` | Smallest rise that counts as an improvement |
| `min_cases` | integer, at least 1 | `10` | Fewest cases that must be evaluated in both runs |
| `max_error_rate` | number, 0 to 1 | `0` | Share of all cases that may error in a run before the comparison is inconclusive |
| `significance_level` | number, 0.001 to 0.1 | `0.05` | Level for the statistical tests and intervals |
| `allow_model_change` | boolean | `false` | Allow comparing runs that used different models |
| `allow_parameter_change` | boolean | `false` | Allow comparing runs with different generation parameters or seed |
| `category_max_drop` | number, 0 to 1 | unset | Overrides the category limits; see [Categories](evaluation_methodology.md#categories) |
| `max_unevaluated_passing_rate` | number, 0 to 1 | unset | See [Errors and missing cases](evaluation_methodology.md#errors-and-missing-cases) |
| `max_newly_failing_rate` | number, 0 to 1 | unset | See [Offsetting changes](evaluation_methodology.md#offsetting-changes) |
| `max_relative_increase` | object: measurement to number, at least 0 | `{}` | Opt-in gates on `latency_ms`, `total_tokens` and `cost_usd`; see [Measurement gates](evaluation_methodology.md#measurement-gates) |

A whole number is fine where a number is expected (`1` for `1.0`), but a decimal such as `10.0`
is not accepted where an integer is required.

What the thresholds mean, how they combine with the statistical tests and what each verdict is are
in the methodology: [Verdicts](evaluation_methodology.md#verdicts) and
[Policy](evaluation_methodology.md#policy). A threshold alone never produces a regression: it
needs statistical evidence as well.

**The policy of the run being checked decides.** The candidate run's suite supplies the policy
for the comparison, and it is recorded with the run. Anyone who can change a suite can loosen the
gate, so review suite changes like code.

### A policy example

```json
{
  "name": "policy-example",
  "evaluators": [
    {"id": "label_exact", "type": "exact_match"},
    {"id": "short", "type": "length", "config": {"max_words": 3}}
  ],
  "policy": {
    "max_pass_rate_drop": 0.03,
    "max_metric_drop": 0.05,
    "metric_max_drop": {"label_exact": 0.02},
    "min_improvement": 0.05,
    "min_cases": 30,
    "max_error_rate": 0.02,
    "significance_level": 0.05,
    "category_max_drop": 0.1,
    "max_unevaluated_passing_rate": 0.05,
    "max_newly_failing_rate": 0.1,
    "max_relative_increase": {"total_tokens": 0.1}
  }
}
```

Here the overall pass rate may drop by at most three points, `label_exact` by at most two, and
`short` (which is not named in `metric_max_drop`) by the general five. At least 30 cases must be
evaluated in both runs, and up to 2% of the cases may error. A token gate allows at most a 10%
relative increase. Latency and cost gates are inconclusive with the mock provider, which reports
zero latency and zero cost.

## `mock_behaviour`

`mock_behaviour` chooses how the offline **mock provider** answers. It is only used when the
provider is the mock, and it is **ignored** when you run with `--provider groq` or `ollama`. The mock is a
scripted stand-in: it shows how the workflow behaves and says nothing about how a real model would
answer.

| Value | Answer | Recorded model |
|---|---|---|
| omitted or `null` | The fixed text `mock response` for every case | `mock-1` |
| `"keyword_classifier"` | A category chosen from the prompt's own guide (below) | `mock-keyword-classifier-1` |
| anything else | An error when the run starts: `unknown mock behaviour: <value>`, exit 3 | |

### The `keyword_classifier` prompt guide

The classifier reads the prompt it is given, so editing the prompt changes its answers. The
prompt must contain:

1. A category guide: one line per category, in the exact form `- name: keyword, keyword, ...`.
   The line starts with `- ` at the very start of the line (no indentation), the name uses only
   lowercase letters and underscores, and a colon follows it directly.
2. The marker `Customer message:` (exactly this text, with the capital C) before the case's text.
   Only the text **before the last** marker is read for the guide, and only the text after it is
   treated as the message.

```json
{
  "name": "ticket-router",
  "template": "Route the ticket.\n- billing: refund, invoice, charged\n- technical: error, crash\n- other: anything else\n\nCustomer message:\n{{message}}"
}
```

How it answers:

- A keyword matches when it appears as a **whole word**, ignoring case: `error` matches
  `ERROR on page` but not `terror`, and `debug` does not match `debugging`.
- The category with the **most** matching keywords wins. On a tie the one listed first wins.
- With no match at all, the answer is `other`, even if the guide has no `other` line.
- A prompt without the marker, a category with uppercase letters or digits, or an indented line
  produces no categories, so every answer is `other`.

The repository's `prompts/customer_classifier/baseline.json` and `degraded.json` use this format
(the degraded one deliberately trims the keywords and removes the `shipping` category).

## How suite changes affect results

| Change between the baseline and the candidate | Effect |
|---|---|
| An evaluator added, removed, or changed (its `id`, `type` or `config`) | The runs cannot be compared: INCONCLUSIVE with the cause `evaluator_changed`. Create a new baseline. |
| `mock_behaviour` changed | The mock's recorded model changes (`mock-1` versus `mock-keyword-classifier-1`), so the runs differ in model: INCONCLUSIVE with `config_changed`, unless `allow_model_change` is `true`. |
| `policy` changed | Not a reason to refuse the comparison. The candidate's policy is used, so loosening it loosens the gate. |
| `name` changed | No effect on the comparison. |

The dataset, provider, model, generation parameters and seed must also match; see the table of
causes under [Verdicts](evaluation_methodology.md#verdicts).

## Common mistakes

| Mistake | You see | Fix |
|---|---|---|
| Misspelled field | `descripion: Extra inputs are not permitted` | Use the names in this guide; unknown fields are never ignored |
| No evaluators | `evaluators: Tuple should have at least 1 item after validation, not 0` | Add at least one evaluator |
| Duplicate `id` | `evaluator ids must be unique` | Give each evaluator its own `id` |
| `id` is `pass_rate` | `'pass_rate' is reserved for the overall metric` | Rename it |
| Unknown `type` | `unknown evaluator type: fuzzy` | Use one of the six types |
| Unknown config key | `evaluator 'a': ('ignore_case',): Extra inputs are not permitted` | Check the key against the table for that type |
| `regex` without `pattern` | `evaluator 'a': ('pattern',): Field required` | Add `pattern` |
| Invalid regular expression | `evaluator 'a': invalid regular expression` | Fix the pattern |
| `length` with no limit | `at least one length limit is required` | Set at least one of the four limits |
| `min_words` above `max_words` | `a minimum exceeds its maximum` | Swap or correct the limits |
| `json_schema` config key written `json_schema` | `('schema',): Field required; ('json_schema',): Extra inputs are not permitted` | Name the key `schema` |
| Unsupported schema keyword | `unsupported schema keywords: ['anyOf']` | Rewrite using the supported subset |
| Quoted number in the policy | `policy.max_pass_rate_drop: Input should be a valid number` | Write `0.05`, not `"0.05"` |
| Number out of range | `policy.significance_level: Input should be less than or equal to 0.1` | Stay within the range in the table |
| Unknown policy field | `policy.max_drop: Extra inputs are not permitted` | Use a field from the policy table |
| `metric_max_drop` names a missing evaluator | `metric_max_drop names unknown evaluators: ['zzz']` | Use an evaluator `id` of this suite |
| Unknown gate measurement | `unknown measurement(s): ['speed']` | Use `latency_ms`, `total_tokens` or `cost_usd` |
| Unknown `mock_behaviour` | `unknown mock behaviour: echo` | Omit it, or use `keyword_classifier` |
| `expected` missing for `exact_match` or `numeric_tolerance` | Cases are reported as errors, with evaluator errors in the run summary | Add `expected` to every case, or use a type that does not need it |

The messages below show the field-level detail. Errors in the structure of the file (names, types,
duplicate ids, policy values) are found when the file is loaded, and read `error: <file path>:
<message>`. Errors in an evaluator's configuration (an unknown type, unknown keys, an invalid
pattern or schema) and an unknown `mock_behaviour` are found when the run starts, and have no file
path: they read `error: <message>`.

## Limits

- Exactly six evaluators exist. There is no way to add your own, and there is no model-based or
  semantic evaluator: every evaluator is deterministic and never calls a model.
- `json_schema` supports only the subset above.
- A suite cannot choose the dataset, the prompt or the provider; those are options of
  [`run`](cli.md#run-evaluate-a-prompt).
- Category limits are one shared value (`category_max_drop`), not one per category.
- Evaluator configuration is validated less strictly than the policy; write native JSON types.
- Mistakes inside an evaluator's configuration, and an unknown `mock_behaviour`, appear only when
  a run starts.
- `mock_behaviour` has one scripted behaviour, `keyword_classifier`. It is checked by the
  automated tests only through the demonstration and command-line regression tests, which use the
  repository's fixture suite. The parsing rules above come from reading the source and from
  calling the classifier directly, not from a dedicated unit test.

## The repository's suite

`suites/customer_support.json` is the suite used by the demonstration and by the README examples.
It scores a support-message classifier with three evaluators and the mock's `keyword_classifier`:

```json
{
  "name": "customer-support",
  "mock_behaviour": "keyword_classifier",
  "evaluators": [
    {"id": "label_exact", "type": "exact_match", "config": {"case_sensitive": false}},
    {"id": "known_label", "type": "regex", "config": {"pattern": "billing|technical|account|shipping|other", "full_match": true}},
    {"id": "one_word", "type": "length", "config": {"min_words": 1, "max_words": 1}}
  ],
  "policy": {"max_pass_rate_drop": 0.05, "max_metric_drop": 0.05, "min_cases": 10, "max_error_rate": 0.0}
}
```

It is also the suite used in the [command-line examples](cli.md#examples).

## A suite that uses all six evaluators

This illustrative suite shows every type with its main options. Dataset cases for it would need an
`expected` value (a number, for `number_close`).

```json
{
  "name": "all-evaluators",
  "evaluators": [
    {"id": "exact", "type": "exact_match", "config": {"case_sensitive": false, "strip": true}},
    {"id": "has_words", "type": "contains", "config": {"keywords": ["mock", "response"], "forbidden": ["error"], "mode": "all"}},
    {"id": "lowercase_text", "type": "regex", "config": {"pattern": "^[a-z ]+$", "full_match": true, "ignore_case": false}},
    {"id": "valid_json", "type": "json_schema", "config": {"schema": {"type": "object", "required": ["answer"], "properties": {"answer": {"type": "string", "minLength": 1}}, "additionalProperties": false}}},
    {"id": "number_close", "type": "numeric_tolerance", "config": {"abs_tolerance": 0.5, "rel_tolerance": 0.01}},
    {"id": "short", "type": "length", "config": {"max_chars": 200, "max_words": 30}}
  ],
  "policy": {"min_cases": 10, "max_error_rate": 0.0}
}
```

## See also

- [Command-line reference](cli.md): `run` options, baselines, exit codes and where reports go.
- [Methodology](evaluation_methodology.md): file formats, verdict rules, the policy in detail and
  the statistics.
- [ADR 0002](decisions/0002-json-schema-subset.md): why the JSON Schema is a subset.
