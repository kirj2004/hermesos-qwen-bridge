# WB-02 — storage_quote contract gap

**Status:** CAUSE ESTABLISHED — TEST/CONTRACT GAP; NO API-BACKED IMPLEMENTATION; OWNER DECISION REQUIRED.

- `WildberriesAdapter` has no `storage_quote` method.
- The real implementation is `WildberriesTariffs.calc_storage(days, volume_l, scheme, warehouse=None, date=None)`, a deterministic documented fallback of 0.08 RUB per liter per day.
- The pinned WB contract in the reviewed package contains no public storage-tariff endpoint/source.
- An older test expected provider-aware API behavior and `source="api"`, but that method/contract does not exist.
- The candidate replaces that stale expectation with a regression test confirming no adapter-level method and the typed fallback result (30 days × 10 L × 0.08 = RUB 24.00).
- No API source is invented; no production storage quote is claimed.

**Owner decision still open:**
A. Fallback-only (recommended on present evidence): keep the documented fallback and do not claim API source.
B. API-backed: only if an official endpoint/source, schema, auth, limits and semantics are supplied and the owner confirms scope.

Qwen should assess the architecture/contract implication, not choose or implement the Owner decision.
