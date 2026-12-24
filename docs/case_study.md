# Case study: does the tool tell the truth?

SentinelQA answers one question: *did this prompt change make the answers worse?* A useful answer
needs two things. It must notice real damage, and it must not raise an alarm, or claim success,
without evidence. This page shows one example of each, including a real-model result that did not go
the way I hoped.

## The task

A model reads a customer message and replies with one category: billing, technical, account, shipping
or other. The [dataset](../datasets/golden/customer_support.json) has 16 messages with known answers.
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

## Experiment 2: a real model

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

## What this does and does not show

- It shows that the detector finds a large, known degradation, and that the local model path works from
  end to end.
- It does not show a regression caught on a real model. That needs a model that can do the task.
- 16 hand-written cases are few. An exact McNemar test needs at least 6 disagreements in one direction
  to reach p < 0.05, so small drops cannot be confirmed on this dataset.

How verdicts are decided is in the [methodology](evaluation_methodology.md).
