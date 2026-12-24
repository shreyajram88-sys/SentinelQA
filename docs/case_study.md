# Case study: does the tool tell the truth?

SentinelQA answers one question: *did this prompt change make the answers worse?* A useful answer
needs two things. It must notice real damage, and it must not raise an alarm, or claim success,
without evidence. This page tests both, first on a scripted model and then on two real ones.

**In short:** cutting one category from a prompt made a real local model fail 10 of 40 questions it had
answered correctly before. SentinelQA confirmed the regression (p = 0.00195). On a smaller set of 16
questions it had seen the same damage and declined to call it proven.

## The task

A model reads a customer message and replies with one category: billing, technical, account, shipping
or other. The first three experiments use a [dataset](../datasets/golden/customer_support.json) of 16
messages with known answers, and the last uses [40](../datasets/golden/customer_support_40.json).
There are two prompts:

- the [good prompt](../prompts/customer_classifier/baseline.json) explains every category;
- the [degraded prompt](../prompts/customer_classifier/degraded.json) has most of that guide cut, and
  shipping removed.

## Experiment 1: a scripted model

The offline mock is not a language model. It follows the guide in the prompt literally, so cutting the
guide must hurt. That makes it a controlled test of the detector itself.

| Comparison | Pass rate | Verdict |
|---|---|---|
| Good prompt, run again | 100.0% to 100.0% | PASS |
| Good prompt to degraded prompt | 100.0% to 31.2% | **REGRESSION** (p = 0.000977) |

11 of 16 cases newly failed and none newly passed. The [full report](sample_report/regression.html)
(download it to view the page) and its [JSON](sample_report/regression.json) are in this repository.

The report also shows restraint: shipping fell from 100% to 0%, but on 3 cases, so it says "more cases
are needed" for that category and does not claim a confirmed drop there.

Reproduce it, with no key and no model: `sentinelqa demo`.

## Experiment 2: a real model that is too weak

On 24 December 2026 I ran the same files on `llama3.2:1b`, a small model running locally with Ollama:
48 answers, temperature 0, one request at a time, no errors.

| Run | Correct | Compared with the first run |
|---|---|---|
| Good prompt | 2 of 16 (12.5%) | |
| Good prompt, run again | 2 of 16 (12.5%) | PASS, no case changed outcome |
| Degraded prompt | 3 of 16 (18.8%) | PASS, no confirmed change (p = 1) |

This is **not** a caught regression. The model is too weak for the task: it answered "account" or
"other" to every message, whichever prompt it was given. With only 2 correct answers to begin with,
there was almost nothing left to break.

- **The format checks were misleading alone.** Every answer was a single, valid category word, so two
  of the three evaluators scored 100%. Only the comparison with the known answer showed the problem.
- **The tool did not overclaim.** The degraded prompt scored one more case. SentinelQA called that not
  significant, and warned that with 16 cases a drop of up to 13.5% could not be ruled out.
- **It found a flaw in SentinelQA.** It had saved a 12.5% run as a baseline without comment. It now
  warns when fewer than half of the cases pass, because such a baseline has little room to get worse.

## Experiment 3: a real model that can do the task

The next run used the same files and settings on `qwen3.5:4b`, a larger local model: another 48
answers, no errors.

| Run | Correct | Compared with the first run |
|---|---|---|
| Good prompt | 16 of 16 (100.0%) | |
| Good prompt, run again | 16 of 16 (100.0%) | PASS, no case changed outcome |
| Degraded prompt | 13 of 16 (81.2%) | **INCONCLUSIVE**, exit code 2 (p = 0.25) |

- **It found the damage and where it was.** The three newly failing cases are exactly the three
  shipping messages. The degraded prompt no longer lists shipping, and the model answered "other" to
  all three.
- **It did not call the drop proven.** Three failures in one direction can happen by chance (p = 0.25),
  so the verdict is INCONCLUSIVE and not REGRESSION. The report says that more cases are needed.
- **The change would still be stopped.** Exit code 2 fails a CI job like exit code 1 does, but the
  reader learns that the evidence is thin.
- **The scripted model overstated the damage.** It lost 11 cases to the same prompt change. The real
  model lost only 3, because it knows what a refund is without being told.

## Experiment 4: enough questions to decide

Experiment 3 ended with "more cases are needed", so I added 24 questions, for 40 in total. Nine are
about shipping: three from before and six new. The questions and the plan were committed (`41de1b0`)
**before** the model saw them, with the promise to publish the result either way. The model, prompts,
settings and policy stayed the same: 120 answers, no errors.

| Run | Correct | Compared with the first run |
|---|---|---|
| Good prompt | 40 of 40 (100.0%) | |
| Good prompt, run again | 40 of 40 (100.0%) | PASS, no case changed outcome |
| Degraded prompt | 30 of 40 (75.0%) | **REGRESSION**, exit code 1 (p = 0.00195) |

- **The regression is confirmed on a real model.** The 95% interval for the change is -40.2 to -11.1
  points. See the [report](sample_report/real_model_regression.html) (download it to view the page) or
  its [JSON](sample_report/real_model_regression.json).
- **All nine shipping questions failed**, each answered "other". The tenth failure is a billing
  question, "Can I pay by bank transfer instead of card?", also answered "other".
- **It is not the earlier result counted twice.** A check I added afterwards, on the 24 new questions
  alone: 7 newly failed and none newly passed (p = 0.016).
- **Shipping on its own stays just short of confirmed.** After correcting for testing five categories,
  its p is 0.0547, above the 0.05 limit, even though every shipping question failed. The verdict rests
  on the overall pass rate.

## What this does and does not show

- It shows that SentinelQA confirms a known degradation on a real model when there are enough
  questions, and says so when there are not.
- The damage was deliberate and large. How well it finds subtle, accidental changes is not measured here.
- The 40 questions are hand-written, and shipping has the most cases on purpose. The 25-point drop
  describes this set, not what real customers would see.
- Each real model was tried on one computer, on one day, with one pair of prompts.
- An exact McNemar test needs at least 6 disagreements in one direction to reach p < 0.05, so small
  drops need far more questions than this.

How verdicts are decided is in the [methodology](evaluation_methodology.md).
