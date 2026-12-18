# M1 — Evidence Gap and Risk Register

**Scope:** M1 (Connection & Data Trust parity), read-only baseline of 2026-12-11.
**Rule applied:** a gap is recorded only where a concrete unmet requirement blocks the stated objective. Severity reflects impact on the Free/Basic release path, not on code aesthetics.
**Status of every item:** `OPEN` unless a closure criterion below is met and its evidence is filed.

---

## 1. Register

| ID | Severity | Cell(s) | Gap | M0 dependency | Owner of closure |
|---|---|---|---|---|---|
| M1-GAP-01 | HIGH | C1-SH | Connection status cannot represent failure | none | Engineering |
| M1-GAP-02 | HIGH | C2-WB, C2-OZ, C2-YM | Scope is declared by the operator, not verified from the credential | KIR-37 (Ozon roles) | Engineering |
| M1-GAP-03 | MEDIUM | C2-SH | No capability-awareness surface | Free/Basic packaging decision | Product + Engineering |
| M1-GAP-04 | HIGH | C3-WB, C3-OZ, C3-YM | One failing stage aborts the whole sync; no per-stage resume | none | Engineering |
| M1-GAP-05 | HIGH (scope) | C4-OZ, C4-YM | No Ozon/Yandex finance source; parity cannot be claimed in M1 | M2 finance scope | Product (scope) |
| M1-GAP-06 | HIGH | C4-SH | No freshness thresholds, per-domain freshness or coverage contract | KIR-43 | Engineering |
| M1-GAP-07 | HIGH | C5-YM | Yandex `offerId` is used as both card id and SKU id | none | Engineering |
| M1-GAP-08 | MEDIUM | C5-OZ | Ozon `offer_id` (seller SKU) is not stored as a first-class identity | none | Engineering |
| M1-GAP-09 | MEDIUM | C6-LIM | SKU cap not enforced on marketplace catalog sync | none | Engineering |
| M1-GAP-10 | HIGH (contract) | C6-AI | AI quota basis: per-shop/day in code vs per-workspace/month in the release contract | Owner decision | Owner |
| M1-GAP-11 | CRITICAL | C6-TEN | Marketplace data is not bound to a workspace | Migration authority; mapping of legacy shops | Owner + Engineering |
| M1-GAP-12 | HIGH (process) | package | No single implementation baseline: two divergent dirty worktrees | M0 closeout | Owner + Engineering |
| M1-GAP-13 | MEDIUM | C3-SH | Orders with an unrecognised id key are dropped silently | none | Engineering |

---

## 2. Cards

### M1-GAP-01 — Connection status is not truthful
- **Requirement:** a shop shown as connected must be connected; degraded states must have a producer.
- **Observed:** `ShopStatus.ERROR` is defined (`crm_app/db.py:920`) but no code path writes it; `Shop.last_error` is read by `api/integrations.py` and `api/dashboard.py` but never assigned. Only `ACTIVE` (`shop_store.py:234`, `:432`) and `DISCONNECTED`/`DELETED` (`shop_store.py:339`, `:379`) are written. Sync failure lives in the `SyncJob` state, not in the shop connection field.
- **Impact:** the UI can display a healthy connection while every sync fails; the Free/Basic promise "status/errors" (Product Capability Matrix row A) is not met.
- **Closure criterion:** a status state machine with writers for expired/degraded/error, and a test per transition proving the field changes on a simulated failure.

### M1-GAP-02 — Scope is client-declared
- **Requirement:** the platform knows what the credential can do before it acts.
- **Observed:** WB `access_level` and `categories` come from the request body (`crm_app/api/onboarding.py:121`, `:159`); no JWT claim parsing in product code. Ozon role set is not queried at all. Yandex access level is verified only in the M0 audit harness (`CREDENTIAL_SCOPE_CHECK.md`), not stored.
- **Impact:** capability claims are unverified; a write-capable WB token would be accepted as "read", which the M0 audit already demonstrated as a real risk class.
- **Closure criterion:** scope derived from the credential, stored with a verification timestamp, and a negative test with a write-capable token.

### M1-GAP-03 — No capability-awareness surface
- **Requirement:** per shop, state which launch capabilities are available and why not.
- **Observed:** no endpoint maps verified scope → capability. Free/Basic packaging is explicitly unassigned in the M0 README.
- **Closure criterion:** a read-only capability response built over the existing shop payload (no new registry), plus a test for "scope absent → capability unavailable".

### M1-GAP-04 — Stage failure aborts the pipeline
- **Requirement:** a failure in one domain must not destroy the other domains' freshness.
- **Observed:** `run_sync` raises on a failed stage (`crm_app/sync.py:1998-2014`), so `analytics/xray/advert/finance` do not run when `orders` fails. Only finance has a durable cursor (`rrdId`); products and orders refetch the full window each run.
- **Closure criterion:** per-stage failure recorded with partial state, later stages still evaluated, and one test asserting `orders` failure does not block `products`.

### M1-GAP-05 — Ozon/Yandex finance absent
- **Requirement (M1):** Connection & Data Trust parity — not finance parity.
- **Observed:** `_stage_finance` returns `skipped` for any non-WB marketplace (`crm_app/sync.py`, "Finance API only supports WB"). The business summary therefore reports payable/cash receipts as missing for Ozon/YM (honest, per M0 audit).
- **Impact:** M1 can accept "orders/catalog trust" for Ozon/YM, but must not claim financial parity; the release contract (Product Capability Matrix rows F/G) requires finance on all three, which is **M2** scope.
- **Closure criterion (M1):** the summary contract explicitly states per-marketplace coverage. Finance parity is tracked in M2, not here.

### M1-GAP-06 — No freshness contract
- **Requirement:** "stale ≠ current; unavailable ≠ zero" with numeric thresholds.
- **Observed:** `last_sync_at`, `sync_has_error`, `coverage_complete` exist; there are no threshold constants (`grep FRESH|STALE_AFTER|max_age` → none) and no per-domain (catalog/orders/finance) freshness.
- **Closure criterion:** a written threshold table + computed state (`fresh/stale/delayed/unavailable`) + boundary tests.

### M1-GAP-07 — Yandex identity collision
- **Requirement:** card identity and variant identity are different keys.
- **Observed:** `Product.external_id` is documented as "WB nmId / Ozon product_id / ЯМ offerId" (`crm_app/db.py:1085`) and `Sku.sku_id` as "barcode (WB) / SKU (Ozon) / offerId (ЯМ)" (`crm_app/db.py:1132`, `:1147-1148`). For Yandex, the same `offerId` value can therefore occupy both rows; `uq_sku_shop_sku` does not prevent the cross-table ambiguity.
- **Closure criterion:** a decided Yandex identity model (card id vs offer id) and a migration/test proving no two logical entities share a key.

### M1-GAP-08 — Ozon offer_id not stored
- **Requirement:** seller SKU preserved for cross-marketplace mapping.
- **Observed:** Ozon catalog persistence keys on `product_id`; `offer_id` is not a first-class column, so cross-marketplace mapping cannot be automatic.
- **Closure criterion:** `offer_id` stored and used by the mapping candidate report.

### M1-GAP-09 — SKU cap not enforced on sync
- **Requirement:** "server-side shop/SKU limits" (KIR-55 criterion 6).
- **Observed:** `SHOP_LIMITS` = 1/3/10 (`crm_app/subscription.py:709-716`) and `SKU_LIMITS` = 10/100/1000 (`:718-725`). `check_shop_limit` runs at connect. `check_sku_limit` is **defined but never called** on the M0 branch (`grep check_sku_limit` → definition at `:780` only); on the operations branch it is called only from master-product import. No marketplace catalog path enforces a tier cap in either worktree.
- **Closure criterion:** the cap applied (and tested) at the catalog ingestion boundary, or an explicit product decision that analysis scope, not catalog size, is capped.

### M1-GAP-10 — Quota contract conflict (Owner decision required)
- **Requirement (Owner direction 2026-12-11):** 10 AI calls/workspace/month on Free, 100 on Basic.
- **Observed:** `AI_DAILY_LIMITS` = 10/100 **per shop per day**, reset on UTC calendar day (`crm_app/subscription.py:731-738`; counter keyed by `AiUsageDaily.shop_id`+`day`, `:809-821`).
- **Impact:** both the period (day vs month) and the scope (shop vs workspace) differ. This is a product-contract conflict, not a bug to pick a side on.
- **Closure criterion:** an Owner decision recording basis and period; then one implementation and one boundary test.

### M1-GAP-11 — Tenant binding absent (CRITICAL)
- **Requirement:** every marketplace row is bound to a workspace and unreachable across tenants (Product Capability Matrix row Q).
- **Observed:** `Shop` has no `workspace_id` column (`crm_app/db.py`, class `Shop`). `Product.tenant_id` and `MarketplaceOrder.tenant_id` are nullable with the comment "NULL для старых записей". Scoping is `user_id = user_<id>`. The fail-closed workspace resolver exists only as an **untracked** file on the operations worktree (`crm_app/workspace_access.py`, `tests/test_workspace_access.py`).
- **Impact:** multi-user workspace isolation cannot be asserted for marketplace data. This blocks the Basic "3 shops, team access" journey and any security-gate claim.
- **Closure criterion:** a non-destructive mapping report (shop → workspace), an Owner-authorized migration adding the column and backfill, and a test proving cross-workspace reads fail closed.

### M1-GAP-12 — No single implementation baseline
- **Requirement:** M1 readiness must be assessed against one reproducible revision.
- **Observed:** M0 API work is on `codex/m0-api-capability` @ `700eb1a` (8 ahead / 0 behind `origin/main`), while workspace/auth work is uncommitted in `operations` @ `4c7fa3b` (26 ahead / 24 behind `origin/main`, 585 dirty entries). Neither contains the other's changes.
- **Impact:** "implemented" today can mean "implemented in one of two branches". Any M1 parity claim built on this state is not reproducible.
- **Closure criterion:** an Owner-authorized consolidation (merge/rebase of the API branch onto `main`, then port of the workspace work) followed by a frozen-SHA CI run.

### M1-GAP-13 — Silent order drops
- **Requirement:** no silent data loss; every skipped record has a reason.
- **Observed:** `_persist_marketplace_orders` skips a row when no recognised id key is present (`crm_app/sync.py:1119-1120`, `continue`) and returns only a `saved` count; the count of dropped rows is not reported.
- **Closure criterion:** a per-sync `skipped` counter with reason codes, asserted by a test.

---

## 3. What is deliberately not in this register

- Ozon Performance OAuth/VPN, FIN-GAP-13, bank settlement reconciliation — M0/M2 items, not M1.
- UI aesthetics, pricing, marketing — outside the Connection & Data Trust baseline.
- Missing finance for Ozon/YM is recorded as a **scope** gap (M1-GAP-05), not as an M1 engineering defect.