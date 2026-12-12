# 0001: `src/` package, ports for storage, one provider wrapper

**Context.** Flat packages named `core`, `security` and `storage` pollute the import namespace.
Retry, budget and cache logic repeated per provider would drift.

**Decision.** One installable `sentinelqa` package under `src/`. Services depend on repository
protocols. Adapters make single calls; `ResilientProvider` owns every cross-cutting control,
including retries (the Groq SDK's own retries are disabled).

**Alternatives.** Keeping the flat layout; provider-specific retry logic; async providers.
Synchronous calls with a thread-safe wrapper are enough for the expected dataset sizes.

**Consequences.** Every import path changed. Async execution would need a second contract.

The former `registry/` package is replaced by `domain/` (versioned concepts) and
`services/catalog.py` (registration and lookup).
