# M1 — Free/Basic Release Dependency Map

**Purpose:** show which M1 criterion blocks which user journey, per marketplace, and what "done" would have to mean. Derived from the Product Capability Matrix (`docs/PRODUCT_CAPABILITY_MATRIX_TRI_MARKETPLACE_v1.md`, branch `product/tri-marketplace-free-basic-2026-11-28` @ `4b72fdb04d50d47184f27787bfb700a419252253`; read via GitHub API — **not present in either local worktree**) and the KIR-55 criteria.

**Doctrine:** each launch capability is accepted per marketplace. Shared domain semantics do not erase platform-specific fields or gaps.

---

## 1. Journeys

| # | Journey | Tier | Capability rows | M1 criteria | WB | Ozon | Yandex | Verdict | Blocking gaps |
|---|---|---|---|---|---|---|---|---|---|
| J1 | Connect a shop and see truthful status | Free | A | C1, C2 | PARTIAL | PARTIAL | PARTIAL | **PARTIAL** | M1-GAP-01, -02 |
| J2 | First sync completes; data appears with provenance | Free | B, J | C3, C4 | PARTIAL | PARTIAL | PARTIAL | **PARTIAL** | M1-GAP-04, -06, -13 |
| J3 | First trusted insight (economics with cost input) | Free | C, D, E | C4, C5 | PARTIAL | PARTIAL | BLOCKED | **PARTIAL** | M1-GAP-07, -08 |
| J4 | Orders/sales summary across a shop | Free | J | C3, C5 | PARTIAL | PARTIAL | PARTIAL | **PARTIAL** | M1-GAP-13 |
| J5 | Three shops, any mix of marketplaces | Basic | A, B | C1, C3, C6 | PARTIAL | PARTIAL | PARTIAL | **PARTIAL** | M1-GAP-09, -12 |
| J6 | Team access to a workspace; data isolation | Basic | Q | C6 | BLOCKED | BLOCKED | BLOCKED | **BLOCKED** | M1-GAP-11 |
| J7 | AI quota consumed per contract | Free/Basic | Q | C6 | CONFLICT | — | — | **CONFLICT** | M1-GAP-10 |
| J8 | Finance reconciliation / profit audit | Basic | F, G | (M2) | NOT READY | NO SOURCE | NO SOURCE | **OUT OF M1** | M1-GAP-05 |

`PARTIAL` = implementation exists and is unit-tested by report, but freshness/status/identity is not provably correct. `BLOCKED` = an unmet requirement prevents the journey. `CONFLICT` = two authoritative texts disagree.

---

## 2. What each journey needs before it can be called accepted

### J1 — Connect and truthful status
- **Today:** authenticated ping, encryption at rest, soft-delete, disconnect. No error/expired transition.
- **To accept:** every degraded state is produced and visible; the UI never shows "active" for a failing shop.
- **Evidence required:** one test per transition, plus one live connect per marketplace on a current revision.

### J2 — First sync with provenance
- **Today:** 7-stage pipeline; WB finance completeness; honest "missing" labels for Ozon/YM finance; no stale threshold; one failing stage stops the rest.
- **To accept:** per-domain freshness state, partial-state preservation, visible skipped-record counts.
- **Evidence required:** a sync with a forced stage failure that still delivers the other domains; a boundary test for each freshness state.

### J3 — First trusted insight
- **Today:** WB has nmId/barcode identity; Ozon keys on product_id without offer_id; Yandex card and variant share `offerId`.
- **To accept:** one physical product maps to exactly one SKU per marketplace, and the mapping is reversible.
- **Evidence required:** identity decision record for Yandex, `offer_id` stored for Ozon, a negative test for a duplicate key.

### J4 — Orders/sales summary
- **Today:** orders normalised per marketplace, unique `(shop_uid, order_id)`, collision test exists; rows without a known id are dropped silently.
- **To accept:** zero silent drops; a reported skip reason.
- **Evidence required:** a test with a malformed order row asserting the skip counter.

### J5 — Three shops (Basic)
- **Today:** `SHOP_LIMITS` 3 enforced at connect; SKU cap defined but not called on the M0 branch and only on manual import elsewhere; no unified baseline across worktrees.
- **To accept:** cap enforced at catalog ingestion; one revision contains both API and workspace work.
- **Evidence required:** frozen-SHA CI on the consolidated branch; a test proving the 11th/101st SKU is refused (or the documented analysis-scope rule).

### J6 — Workspace isolation (Basic)
- **Today:** `Shop` has no workspace binding; `tenant_id` nullable; the resolver is untracked.
- **To accept:** a shop belongs to exactly one workspace; cross-workspace reads fail closed.
- **Evidence required:** mapping report, Owner-authorized migration, negative cross-tenant test.

### J7 — AI quota
- **Today:** per-shop/day in code; per-workspace/month in the contract.
- **To accept:** one basis, decided by the Owner, implemented once.
- **Evidence required:** decision record + boundary tests at 10/100.

### J8 — Finance (explicitly M2)
- **Today:** WB only. Ozon/YM have no finance ingestion.
- **M1 obligation:** state the coverage limitation; do not imply parity.
- **M2 entry condition:** Ozon/Yandex finance contracts pinned and ingested, reconciliation criteria from FIN-GAP-13 family.

---

## 3. What M1 would have to prove (acceptance shape, not yet accepted)

1. For WB, Ozon and Yandex: connection, sync, identity and freshness each have a criterion, a test and a live or explicitly-`NOT VERIFIED` status — no cell silently missing.
2. No cell claims parity from schema capability alone.
3. Every "unknown/unavailable" state is distinguishable from zero in the API response and the UI.
4. The M0 blockers that gate these journeys (KIR-27 children) are closed or explicitly carried with residual risk.

This map does not accept M1 and does not change M0.