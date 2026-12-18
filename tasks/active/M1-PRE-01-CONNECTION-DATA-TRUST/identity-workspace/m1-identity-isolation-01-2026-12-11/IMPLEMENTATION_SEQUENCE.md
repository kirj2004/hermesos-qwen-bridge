# Implementation Sequence (safe order, after M0)

**Premise:** M0 is OPEN / NOT ACCEPTED and M1 is NOT STARTED. Nothing in this file is authorized for execution. Each step names the authority it needs.

---

## 0. Baseline consolidation must precede everything (blocker)

| Step | Action | Why first | Authority |
|---|---|---|---|
| C1 | Merge `codex/m0-api-capability` (`700eb1a`, 58 commits ahead of merge-base) into the chosen line | the API work is not on `main` | Owner act |
| C2 | Port the workspace refactor file by file from `4c7fa3b` working tree (7 modules + 2 untracked) | 175 uncommitted code files, 30 of which collide semantically with M0 work | Owner act + reviewed file list |
| C3 | Run CI on the frozen SHA **including** the ported uncommitted files | a clean `merge-tree` (tree `08f5cf0a…`) proves nothing about the 175 uncommitted files | normal CI |

Order inside C2 (dependency-respecting): `workspace_access.py` + `test_workspace_access.py` → `site_event_context.py` → `api/auth.py` + `auth_helpers.py` → `api/workspaces.py` → `feed.py`/`notifications.py` → `trial_orchestrator.py` (needs a product decision) → `pdn/egress.py` last.

---

## 1. P0 — security and data integrity

| # | Item | Existing code | Required change | Test | Dependency |
|---|---|---|---|---|---|
| P0-1 | Route-level tenant invariant | 23 hand-written filters (`api/modules.py`, `dashboard.py`, …) | one `require_workspace` dependency + repository layer; route-inventory test fails when a shop route lacks it | TI-12 | C1–C3 |
| P0-2 | `shops.workspace_id` | absent in every branch | additive column, backfill report, then NOT NULL + composite FKs | TI-01, TI-06, TI-17 | mapping report |
| P0-3 | `wid` validation at consumption | `api/auth.py:319` trusts the claim | validate through `get_membership_role` on every request; deny on `None` | TI-07, TI-08 | P0-1 |
| P0-4 | Order integrity | `marketplace_orders` has no FK; probe P10 allowed a ghost `shop_uid` | FK `(shop_uid) → shops(shop_uid)` after cleaning orphans | TI-21 | data clean-up |
| P0-5 | `tenant_id` decision | nullable, unused | either implement with a policy or drop it — keeping a decorative column is worse than either | TI-08 | Owner decision |

**Rule:** P0-2/P0-5 touch schema. In SQLite that is a table rebuild; it must be a separate, backed-up, single-purpose release.

## 2. P1 — identity and synchronisation correctness

| # | Item | Existing code | Required change | Test | Dependency |
|---|---|---|---|---|---|
| P1-1 | Yandex card identity | `xray_yam.py:295-347` reads only `offerId` | persist `marketSku`/`cardId` from `mapping`; stop promoting variants to cards | ID-03, ID-17 | authorized catalog re-read |
| P1-2 | Ozon/Yandex variant rows | `Sku` writers exist only for WB (`sync.py:607`) | create `skus` rows for Ozon `sku` and Yandex `offerId` | ID-06, ID-05 | P1-1 |
| P1-3 | Order lines | order-level only (`sync.py:1087-1245`) | `order_lines` + backfill from `raw_data`, verify `sum(qty)==header` | ID-10, ID-11 | none (additive) |
| P1-4 | Key-change history | no alias table | `identity_alias` on barcode/offer-id change | ID-08, ID-15 | P1-2 |
| P1-5 | Silent skip | `sync.py:1119-1120` `continue` with no counter | count and expose skipped rows with reasons | ID-09 | none |
| P1-6 | Mutable identifier discipline | `vendor_code` used as a de-facto key (`sync.py:741`) | vendor_code is an attribute only | ID-05 | P1-2 |

## 3. P2 — compatibility and data quality

| # | Item | Existing code | Required change | Test |
|---|---|---|---|---|
| P2-1 | Snapshot uniqueness | non-unique index (`db.py:1223`), probe P7 allowed duplicates | dedupe, then UNIQUE `(shop_uid, snapshot_date)` | ID-18 |
| P2-2 | `chrtID` persistence | not stored | store WB size id to survive barcode changes | ID-07 |
| P2-3 | Grouping history | `master_id` mutable, no audit | `product_group_history` | ID-13 |
| P2-4 | Read-model grain | reports mix card and variant | declare grain per report (card/variant/line) | ID-12 |
| P2-5 | Empty-string keys | `vendor_code=""` possible | normalise `''` → NULL | ID-15 |

## 4. P3 — deferred

- RLS policies (PostgreSQL only; SQLite has none).
- Cross-marketplace automatic matching (barcode-based) — high false-merge risk, needs a separate design.
- Per-workspace AI quota (separate contract conflict, M1 gap register M1-GAP-10).
- Removal of `shops.user_id` string tenancy — only after P0-2 has run for a full release.

## 5. Gates and decisions reserved to the Owner

| # | Decision | Blocks |
|---|---|---|
| D1 | Consolidation of the two branches | everything |
| D2 | Schema change authorization (P0-2, P0-4, P0-5, P2-1) | P0/P2 |
| D3 | Authorized marketplace re-read for Yandex card backfill | P1-1 |
| D4 | Orphan/ambiguous shop policy from the mapping report | P0-2 backfill |
| D5 | Whether `tenant_id` becomes real or is dropped | P0-5 |
| D6 | Acceptance of the target identity model | P1 |

## 6. What must not be done

- Do not add `shops.workspace_id` and declare isolation without the route invariant (a column is not a control).
- Do not backfill Yandex cards by guessing from `offerId` patterns.
- Do not deduplicate snapshots and add the unique index in the same release as `workspace_id` — two rebuilds in one migration is the highest-risk combination on this schema.
- Do not port the workspace refactor as a single squashed commit: 30 files overlap semantically with M0 work.