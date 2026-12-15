# Prompts

A prompt is a `.json` file with a `name` and a `template` (both required) and, optionally, `system`,
`version`, `description` and `parameters` (`temperature` and `max_tokens`). `{{name}}` in the
template is replaced by the case input of that name. The format is described in the methodology,
under [Inputs](../docs/evaluation_methodology.md#inputs). A prompt for the mock `keyword_classifier`
must follow the guide format in the [suite guide](../docs/suites.md#mock_behaviour).

`name`, `version` and `description` are labels: they are not part of a prompt's identity, which is a
hash of its content.

- `customer_classifier/` holds the baseline and degraded example prompts used by the demo and the
  README example. See its README.
- `gate_proof/` holds the stand-in that the CI gate uses. See its README.

Prompts are stored in the database in plaintext. Never put credentials or sensitive production data
in a prompt.
