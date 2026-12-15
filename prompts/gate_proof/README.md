# Gate proof prompt

A stand-in that the `evaluation-foundation` workflow gates exactly as it gates the real prompt,
so that a pull request can show the gate passing or failing without touching a real prompt.

- To pass: reword a sentence outside the category guide ("Choose" to "Pick").
- To fail: trim the category guide, as `../customer_classifier/degraded.json` does. Close such a
  pull request without merging it.

Tests and the demo must not read `prompt.json`; otherwise they would fail before the gate does.

How the gate works, how to read its result and how the proof pull requests were used are in the
[CI gate guide](../../docs/ci_gates.md).
