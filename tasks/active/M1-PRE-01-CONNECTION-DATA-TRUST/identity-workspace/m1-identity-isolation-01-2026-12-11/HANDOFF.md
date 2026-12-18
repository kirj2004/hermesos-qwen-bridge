# Handoff — M1-IDENTITY-ISOLATION-01

```
PROJECT:      HermesOS (product), separate from AI Department / Inventory / AI Gateway
PACKAGE:      m1-identity-isolation-01-2026-12-11
MODE:         read-only investigation + architecture + test design + independent review
M0:           OPEN / NOT ACCEPTED
M1:           NOT STARTED
CODE CHANGES: NONE
NEXT ACTION:  Owner decision D1 (branch consolidation) — everything else waits
```

## 1. State of the work

| Item | Status |
|---|---|
| Factory model of identity (WB/Ozon/YM) | `VERIFIED` against vendor schemas + code |
| Target identity model | `PROPOSED` (not approved) |
| Isolation AS-IS | `VERIFIED` for schema and code; `REPORTED` for the endpoint screen (sample) |
| Shop → workspace mapping | `NOT VERIFIED` — no data in authorized scope (local DB has 0 rows) |
| Isolation target architecture | `PROPOSED` |
| Test specifications | 18 identity + 22 tenant scenarios, `0 EXECUTED` |
| Worktree reconciliation | `VERIFIED` (git merge-base, merge-tree, dirty-overlay intersection) |
| Independent review | 3 specialists returned; 1 finding withdrawn after check |
| Package integrity | `SHA256SUMS.txt` + `VERIFY.txt` |

## 2. The five findings that matter

1. **Yandex card identity is not stored.** `offerId` (a seller-mutable variant key) is written as the card id in both `external_id` and `vendor_code`; `cardId`/`marketSku` appear nowhere in code. Every Yandex variant becomes a separate card.
2. **Ozon and Yandex produce no `skus` rows.** The only `Sku` writers are in the WB path, so unit economics for two of three marketplaces runs on card granularity.
3. **Orders have no line entity.** One row per order, one `nm_id` column (WB only); Ozon/Yandex line detail lives only in `raw_data` JSON. Profit per SKU is not derivable from indexed columns.
4. **Marketplace tenancy is a user string, not a workspace.** `shops` has no `workspace_id` in any branch; 23 handlers compare `user_<id>`; the workspace system is real for feed/audit/events and absent for marketplace data.
5. **Three DDL holes.** `marketplace_orders` has no FK (ghost `shop_uid` allowed), `marketplace_snapshots` uniqueness is a non-unique index (duplicates allowed), `tenant_id` is nullable and never compared.

## 3. Scope compliance

| Rule | Result |
|---|---|
| No change to application code | verified: `find -mmin` outside the package → 0 files |
| No schema change / migration | none run |
| No marketplace calls / credentials | none |
| No merge/rebase/cherry-pick/reset/clean | none; `git merge-tree` is read-only |
| No commit/push | package is untracked |
| No M0/M1 status change | untouched |
| No existing file modified outside the package | verified by mtime sweep |
| Side effect disclosed | the read-only open of `crm_app/data/crm.db` (mode=ro) refreshed the gitignored SQLite sidecar `crm.db-shm` (32 KB). `crm.db` itself is unchanged: mtime 2026-11-24 12:56, SHA-256 `cddba5bd8c947ebe31f03dd6c8edf5843387b6d30b1081293470849ff4526f94`. No database content was modified |

## 4. What needs Owner authority now

| # | Decision | Without it |
|---|---|---|
| D1 | Consolidate the two branches (58 M0-only commits + 175 uncommitted code files) | no M1 engineering can start reproducibly |
| D2 | Authorize schema work (workspace binding, order FK, snapshot unique) | P0/P2 blocked |
| D3 | Authorize one marketplace re-read for Yandex card backfill | Yandex cards stay unrecoverable |
| D4 | Orphan/ambiguous shop policy | backfill cannot be completed |
| D5 | Keep or drop `tenant_id` | dead column keeps misleading reviewers |
| D6 | Accept or reject the target identity model | P1 cannot be planned |

## 5. Dependencies on M0

- The Yandex/Ozon scope and privacy findings (KIR-27 children) determine what may be requested in a live re-read.
- PR #6 (`codex/m0-api-capability`) is the base of the API work; it is unmerged.
- No M1 implementation should begin before M0 closes, per the control record.

## 6. How to verify this package

```
cd "C:\ПРОЕКТЫ\HermesOS\operations\docs\session_artifacts\m1-identity-isolation-01-2026-12-11"
sha256sum -c SHA256SUMS.txt | tee VERIFY.txt
```
`SHA256SUMS.txt` excludes itself and `VERIFY.txt`. Every `path:line` citation was checked by a resolver script; unresolved citations: see `_generated/CITATION_CHECK.txt`.

## 7. Read next, in order

`INDEPENDENT_REVIEW.md` (what survived scrutiny) → `IMPLEMENTATION_SEQUENCE.md` (what to do, in what order) → `PRODUCT_IDENTITY_TARGET.md` §9 (migration) → `TENANT_ISOLATION_TEST_SPEC.csv` (what to build first).

## 8. Open questions left deliberately open

- Are there production shops whose `user_id` does not resolve to a user? (needs authorized read)
- Does any un-audited dynamic route expose marketplace data? (needs a route-inventory test, not a grep)
- Is `Yandex OrdersStats` an approved source? If yes, it partially reconstructs card identity for ordered items.
- Should `master_products` be user-scoped or workspace-scoped once shops are bound? (product decision, not technical)