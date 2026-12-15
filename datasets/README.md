# Datasets

A dataset is a `.json` file (`{"name", "cases": [...]}`) or a `.jsonl` file (one case per line).
Each case needs a `case_id` and `inputs`. `expected`, `category`, `tags` and `metadata` are
optional. Unknown fields, repeated keys and repeated case ids are rejected. The formats are
described in the methodology, under [Inputs](../docs/evaluation_methodology.md#inputs), and the
[suite guide](../docs/suites.md) shows how a suite uses a dataset.

- `golden/` holds the example dataset `customer_support.json`: synthetic support messages, no real
  customer data.
- `generated/` is for generated or private data. Its contents are ignored by Git.
- `schemas/` is an empty placeholder. There are no schema files, and nothing in SentinelQA reads or
  validates against one: the loader checks a dataset itself.

A dataset is stored in the database in plaintext, so keep sensitive data out of it (see
[Privacy](../docs/evaluation_methodology.md#privacy)).
