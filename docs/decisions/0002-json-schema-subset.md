# 0002: A built-in JSON Schema subset

**Context.** A schema evaluator is needed. `jsonschema` is not installed and depends on a
compiled extension, which Windows Smart App Control may block.

**Decision.** Implement a small documented subset and reject every other keyword, so a schema is
never silently half-applied.

**Alternatives.** Add `jsonschema`; accept unknown keywords and ignore them.

**Consequences.** Schemas using `$ref`, `anyOf`, `format` and similar fail with a clear error.
Revisit if users need them.
