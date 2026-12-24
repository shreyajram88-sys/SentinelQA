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
Every field, evaluator option and example is in the [suite guide](suites.md).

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

A regression needs **both** a drop beyond a practical tolerance and statistical evidence (exact
McNemar on paired cases). Two evidence thresholds are used. Only corrected p-values (below)
declare a regression or an improvement. An unadjusted p-value is enough to withhold PASS or
IMPROVEMENT when something has declined. Every comparison also records a classification.

Checked in this order; the first that applies stops the comparison (all INCONCLUSIVE):

| condition | classification |
|---|---|
| dataset, evaluators, provider, model, parameters or seed differ, a run did not complete, or results or a metric are unusable | `invalid_comparison` |
| a case has no result in one run | `insufficient_data` |
| either run exceeds `max_error_rate` | `insufficient_data` |
| fewer than `min_cases` cases evaluated **in both runs** | `insufficient_data` |

Otherwise the first matching row decides:

| condition | verdict |
|---|---|
| pass rate or an evaluator falls beyond tolerance with adjusted p at or below the level; a category does (below); or a measurement gate confirms an increase | REGRESSION |
| such a fall without enough evidence; an exclusion safeguard; the offsetting limit; or a measurement gate without usable evidence | INCONCLUSIVE |
| rise of at least `min_improvement` with adjusted p at or below the level, nothing excluded, and no decline with unadjusted p at or below max(level, 0.05) | IMPROVEMENT |
| anything else | PASS |

"Beyond" means strictly more than the limit.

## Policy

Set in the suite's `policy`. Numbers and booleans must be JSON numbers and booleans: `true` is
not 1, and `"0.05"` is rejected.

| field | default | meaning |
|---|---|---|
| `significance_level` | 0.05 | 0.001 to 0.1; used by every quality test, with intervals at 1 minus it |
| `max_pass_rate_drop`, `max_metric_drop` | 0.05 | practical tolerances |
| `metric_max_drop` | `{}` | map of evaluator id to tolerance: overrides `max_metric_drop` for the evaluators named in it |
| `category_max_drop` | unset | see Categories |
| `max_unevaluated_passing_rate` | unset | see Errors and missing cases |
| `max_newly_failing_rate` | unset | see Offsetting changes |
| `max_relative_increase` | empty | see Measurement gates |
| `min_improvement`, `min_cases`, `max_error_rate` | 0.05, 10, 0 | |
| `allow_model_change`, `allow_parameter_change` | false | |

The candidate run's suite supplies the policy, which is recorded with the run. Anyone who can
edit a suite can therefore loosen the gate; review suite changes like code.

## Multiple tests

The significance level (alpha) is split between two tests:

- **The pass rate** is the primary test, at alpha. Its adjusted p-value is its p-value. Each
  p-value is two-sided and only drops count as regressions, so it falsely declares one at most
  alpha / 2 of the time when nothing changed.
- **All evaluator and category p-values** form **one** Holm family, at alpha / 2. A category
  with no paired case has no p-value and is not a member; with a single category, none is (it
  repeats the pass rate).

Together, the chance of falsely declaring a regression from quality metrics when nothing changed
is at most alpha. The stored `p_value` is unadjusted. The stored `adjusted_p_value` of an
evaluator or category is **twice** its Holm value (capped at 1), so that `adjusted <= alpha` is
exactly Holm at alpha / 2. An evaluator therefore needs more evidence than the pass rate: at
alpha 0.05, a single evaluator needs 7 one-way failures where the pass rate needs 6. Each added
evaluator or category raises that further.

What this bound does **not** cover:

- **Measurement gates** have their own level and are not part of it. Their bootstrap intervals
  are approximate, so no error rate is guaranteed for them, and configuring gates adds to the
  chance of a false regression.
- **Withholding PASS** (INCONCLUSIVE) is deliberately not corrected for multiple tests.
- **A real change inside the tolerance.** The bound is about no change at all. The tolerance is
  compared with the observed drop, so when the true drop equals the tolerance, a regression is
  declared about half the time.
- **Dependent cases or repeated comparisons.** It assumes independent cases and one
  comparison: rerunning until a result changes raises the rate.

## Categories

With two or more categories, and `category_max_drop` unset:

| category decline | verdict |
|---|---|
| beyond `max_pass_rate_drop`, adjusted p at or below the configured level | REGRESSION |
| beyond it, unadjusted p at or below max(configured level, 0.05), not confirmed | INCONCLUSIVE |
| beyond `max(0.10, max_pass_rate_drop)`, whatever the evidence | INCONCLUSIVE |
| any other observed decline | warning |

The 0.05 floor is a policy threshold, not an error guarantee. It reads each category's own
unadjusted p-value, so that what happens in other categories cannot turn a doubtful decline
into a PASS. With the baseline, the dataset and the policy fixed, turning a candidate result
that passed into a failure or an error does not make the quality verdict more favourable,
except that REGRESSION can become INCONCLUSIVE. This rests on an argument and sampled tests,
not a formal proof. It does not cover a case that errored and is later observed as a failure:
that adds information, and a tolerance looser than 5% can then allow it.

Setting `category_max_drop` is a deliberate override: that one value replaces **both** limits,
so it can loosen or tighten categories independently of the pass rate.

**Many categories cost INCONCLUSIVE results.** Every category is another chance of a doubtful
decline. In simulation with no true change, 14% of outcomes flipping, one evaluator and 100 cases
per category, comparisons were inconclusive about 5% of the time with 5 categories, 9% with 10
and about 20–25% with 20; at level 0.1 with 20 categories, 45%. Prefer fewer, larger categories.

Small categories are coarse. Below 10 cases one net failure already exceeds 10%, so it blocks,
and moderate real drops can still go unnoticed because no case happened to fail. More cases are
the remedy. In simulation with no true change, 2% of outcomes flipping and five equal
categories, comparisons were inconclusive about 16%, 29% and 47% of the time with 2, 4 and 8
cases per category, against 6% with 10 and 2% with 20. Those are synthetic figures that depend
on the flip rate, not guarantees.

## Errors and missing cases

Errored cases are never counted as passes or failures. A case with no result in one run stops
the comparison. A run above `max_error_rate` (default 0, of the whole run) stops it too. Within
that allowance, excluded cases are listed, block IMPROVEMENT, and the pass rate, each evaluator
and each category are INCONCLUSIVE if any of these holds, with shares of **all** cases in that
slice:

- no case in it could be paired;
- cases that passed before and were not evaluated by the candidate exceed the unevaluated limit,
  however many other cases improved;
- the worst case exceeds the slice's tolerance: an unknown baseline side counted as passed and
  an unknown candidate side as failed.

The unevaluated limit is `max_unevaluated_passing_rate` used exactly as written when set, which
may be looser than the default. Unset, it is the stricter of the slice's tolerance and 0.05.
Neither `max_error_rate` nor a loose tolerance changes the default. The worst-case check applies
as well. Cases that errored in **both** runs did not "pass before", so a very loose tolerance
still tolerates them.

## Offsetting changes

Newly failing and newly passing cases are always reported as a warning. If
`max_newly_failing_rate` is set, newly failing plus unevaluated previously passing cases above
that share of all cases is INCONCLUSIVE. Newly passing cases are not subtracted.

## Measurement gates

Off unless `max_relative_increase` names a measurement, for example
`{"latency_ms": 0.2, "total_tokens": 0.1, "cost_usd": 0.1}`. Lower is better for all three.

| metric | statistic, with a paired percentile bootstrap |
|---|---|
| `latency_ms` | median of the per-case ratios candidate / baseline |
| `total_tokens`, `cost_usd` | ratio of the means, since totals are what is paid |

An increase above the limit whose interval lies entirely above no change is a REGRESSION;
above the limit otherwise is INCONCLUSIVE; an interval reaching beyond the limit is a warning.
A gate is also INCONCLUSIVE when any case lacks a usable pair (an error, an unknown cost or
token count, or a cache hit for latency and cost), when there are fewer than
`max(min_cases, 30)` pairs, or when a zero leaves no ratio. With several gates the level is
divided among them (Bonferroni). The seed is fixed, and resamples are at least 10,000, more at
strict levels. A faster or cheaper run never produces IMPROVEMENT.

**The latency gate is not a tail-latency guarantee.** The median describes the typical case: if
a few percent of calls become much slower, it can pass even though the mean rose sharply.

Cached token counts are used. The mock provider reports zero latency and zero cost, so those
gates are inconclusive with it. Duplicate inputs are served from the cache and block latency
and cost gates; set `CACHE_SIZE=0` when measuring them. Latency depends on the machine and
network of each run.

A PASS is not proof of equivalence: when the pass-rate interval still allows a drop beyond the
tolerance, the verdict carries an `insufficient evidence` warning.

## Dataset drift

Two runs on different dataset content cannot be compared: the comparison is INCONCLUSIVE with
classification `invalid_comparison` (see Verdicts). When both datasets are available, the
comparison also records how they differ: the added, removed and changed case ids, and the number
of cases per category in each dataset. Only ids and counts are kept, never case content.

The HTML report has a "Dataset drift" section and the JSON report has the same data under
`explanation`. Its status is `changed`, `unchanged`, `unknown` (the datasets could not be
compared) or `not compared` (a run without a baseline). The HTML report lists at most 200
entries per list; the JSON report keeps them all.

## Compatibility and rollback

- Current code reads comparisons stored by earlier versions.
- New policy keys and measurement results are saved only when used. The first statistical version
  (the commit "add statistical evaluation and regression safeguards") rejects them, so after rolling back to it, runs and comparisons that use them cannot be read or
  compared. With default settings it can still read what current code writes.
- The same two runs can get a different verdict than under that version: category declines,
  loose tolerances with unevaluated cases, improvements beside a decline, and evaluators or
  categories that no longer meet alpha / 2. Some PASS results become INCONCLUSIVE (exit 2),
  some IMPROVEMENT results PASS, and some category or evaluator regressions INCONCLUSIVE.
- `adjusted_p_value` of evaluators and categories includes the alpha split, so it is larger than
  in records written by that version. The field names and `schema_version` are unchanged.
- Suites with quoted numbers or booleans used as numbers are now rejected (exit 3).
- The version before it ("implement deterministic evaluation and regression workflow") cannot read comparisons written by current code: it rejects the added
  `analysis` field. After rolling back to it, newer comparison records are unreadable.
- Recomputing a stored pair of runs can give a different verdict than the one recorded then,
  because the classification rules changed. Stored records keep their original verdict.
- Report JSON keeps the same keys and `schema_version` 1, but meanings differ: `method` is
  `paired_threshold`, `regressed` means a confirmed regression, comparison rates cover paired
  cases, `inconclusive_causes` has new values and `reasons` includes warnings. The unchanged
  version number is not a promise of the same meaning.
- `scripts/prompt_gate.sh` relies on exit codes only. `scripts/gate_summary.py` also reads fields
  of the report JSON: `comparison.verdict` and `comparison.newly_failing`,
  `explanation.classification` and `explanation.causes`, and the `total`, `passed`, `failed`,
  `errored` and `pass_rate` of `run.metrics` and `baseline.metrics`. A change to those fields or
  their meaning would appear in the CI gate as a gate error or as wrong counts. Its tests use
  fixtures. No other consumer of reports, stored comparisons or command output has been checked.

## Paired statistics

`engine/pairing.py` and `engine/statistics.py` analyse two runs case by case. Verdicts use the
McNemar test, the Newcombe interval and Holm; measurement gates use the bootstraps. Every
difference is **candidate minus baseline**.

**Pairing.** Results are matched on `case_id`; duplicate ids, conflicting categories and ids
outside the given dataset are errors. A case that either run errored, did not record or did not
score is left out of the 2x2 table and listed with what each side had. Rates cover only the
remaining pairs, so check the exclusions before reading a higher rate as an improvement.

| function | method |
|---|---|
| `mcnemar_exact` | two-sided exact McNemar: binomial test on the discordant pairs |
| `newcombe_interval` | Newcombe (1998) square-and-add interval, method 10: Wilson intervals of both rates combined with a continuity-corrected phi |
| `bootstrap_paired` | percentile bootstrap of the mean difference and relative change of latency, tokens or cost; 10,000 resamples of whole pairs, fixed seed |
| `bootstrap_median_ratio` | percentile bootstrap of the median per-pair ratio |
| `holm_adjust` | Holm step-down adjustment of a family of p-values |

Assumptions and limits:

- Cases are independent of each other and stand for the inputs you care about. A hand-picked
  golden set supports conclusions about that set more than about production traffic.
- McNemar tests only whether the two kinds of disagreement are equally likely. It needs at
  least 6 disagreements in one direction to reach p < 0.05, however large the drop looks.
  An exact test is conservative on small samples.
- The interval is approximate. It and the test are computed separately and can disagree near
  the boundary. The formulas follow the reference code of Fagerland et al. (R package
  `contingencytables`). The tests also check one published numeric result for each: the McNemar
  example in the R package `exact2x2` and the paired Newcombe interval in `ratesci`.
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

The `evaluation-foundation` workflow runs on pull requests that change evaluation inputs. A
`self-test` job runs the demo, and a `gate` job compares each gated prompt with the same file at
the pull request's base, using these exit codes. The gate uses the mock provider and a fixed
fixture dataset and suite, so it shows how an edit to those prompts affects a scripted classifier,
not how a real model behaves. Both runs use the pull request's own copies of the code, dataset and
suite, so it detects a change in the prompt only. What triggers the workflow, how to read its
results, how to run it locally and its trust model are in the [CI gate guide](ci_gates.md).

## Operational limits

- One run is capped by `MAX_EVALUATION_REQUESTS` (default 100) and `EVALUATION_TOKEN_BUDGET`.
  Larger datasets need higher limits, or the extra cases error and the verdict is inconclusive.
- `total_tokens` includes the recorded usage of cached responses; the budget does not.
- `mean_latency_ms` covers successful uncached calls only and is unknown when there were none.
  Runs stored earlier keep the figure computed then, which counted cache hits as 0 ms.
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
of datasets as far as you can.

`REDACT_PII=true` replaces recognisable personal data with labels in dataset inputs, expected values,
tags, metadata and descriptions, in prompt and system text, and in responses that are stored. It
happens before the provider is called.

| Label | What is replaced |
|---|---|
| `[EMAIL]` | Email addresses |
| `[PHONE]` | Numbers starting with `+`, numbers written like `555-010-0199`, and any separate 10-digit number |
| `[CARD]` | 13 to 19 digits with a valid card check digit |
| `[IP]` | IPv4 addresses |

- **It does not find names, postal addresses, identity numbers, IPv6 addresses or other free text.** It
  lowers the risk and does not make data anonymous.
- It can replace too much: a 10-digit order number looks like a phone number.
- Case ids, categories, names, versions and JSON keys are not changed, because reports use them.
- Runs, baselines and baseline files made before it was turned on keep their text.
- Redacted inputs are different content. If anything was replaced, a comparison with a baseline made
  without redaction is inconclusive, so save a new baseline.
- When it is off, a run whose inputs match these patterns prints a warning with counts only.

Hashes are not anonymisation. A response that is short or predictable, such as a label, can be
recovered by hashing guesses, and content hashes reveal when two contents are identical.
