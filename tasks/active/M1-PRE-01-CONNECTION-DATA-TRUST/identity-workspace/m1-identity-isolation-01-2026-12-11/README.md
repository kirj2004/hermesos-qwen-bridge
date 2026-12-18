# M1-IDENTITY-ISOLATION-01 — Product Identity and Workspace Data Integrity

**Package:** `m1-identity-isolation-01-2026-12-11`
**Linear:** KIR-55 (M1 preparation) — this package is a sub-package of the M1 readiness baseline
**Owner direction:** Notion `433887da-46f2-81f6-9138-eb2ed3a96524` (2026-12-11)
**Mode:** READ-ONLY INVESTIGATION → ARCHITECTURE → TEST DESIGN → INDEPENDENT REVIEW
**M0:** OPEN / NOT ACCEPTED · **M1:** NOT STARTED

---

## 1. Purpose

Answer one question with code, contract and test evidence: **can a reliable multi-user Seller OS be built on the current data model** — products identified correctly, workspace data fully isolated?

The answer in one paragraph: the *containers* exist (products/skus/master_products, workspaces/memberships), but three structural facts prevent a "yes" today. (1) Yandex card identity is not stored at all, so variants are promoted to cards. (2) Ozon/Yandex variants produce no `skus` rows and orders are stored order-level only, so profit-per-SKU cannot be computed from columns. (3) Marketplace tenancy is a `user_<id>` string, not a workspace; the workspace system exists in parallel and never touches marketplace data, and `tenant_id` is a decorative nullable column never used in a predicate.

## 2. Scope

**In scope:** identity of product / card / offer / SKU / barcode on WB, Ozon, Yandex; the `products` / `skus` / `master_products` / `marketplace_orders` model; the User → Workspace → Shop → Data path; endpoint enforcement; background tasks; DDL constraints; worktree divergence; Free/Basic impact; independent review.

**Out of scope:** code changes, migrations, API contract changes, marketplace calls, credentials, production data, merge/rebase/cherry-pick/reset/clean, commit/push, deployment, M0/M1 status changes.

## 3. Read order

1. `PRODUCT_IDENTITY_AS_IS.md` — what the identifiers actually mean, with vendor contract + code anchors.
2. `PRODUCT_IDENTITY_TARGET.md` — target model, uniqueness rules, conflict handling, migration path.
3. `WORKSPACE_ISOLATION_AS_IS.md` — the real isolation chain and where it is enforced.
4. `WORKSPACE_ISOLATION_TARGET.md` — fail-closed architecture and enforcement points.
5. `SHOP_WORKSPACE_MAPPING_REPORT.md` — what can and cannot be proven about existing bindings.
6. `THREAT_MODEL.md` — STRIDE, ranked escape paths, what actually fails closed.
7. `IDENTITY_TEST_SPEC.csv` (18) and `TENANT_ISOLATION_TEST_SPEC.csv` (22) — executable specifications.
8. `WORKTREE_RECONCILIATION_MAP.csv` — 37 rows: 30 overlap files + 7 workspace-refactor modules.
9. `FREE_BASIC_IMPACT_MATRIX.csv` — capability → identity/workspace dependency → acceptance evidence.
10. `IMPLEMENTATION_SEQUENCE.md` — safe order after M0, with P0–P3.
11. `INDEPENDENT_REVIEW.md` — two Agency specialists, what they found, what I withdrew after checking.
12. `M1_DIRECTOR_LEARNING_LOG.md` — the LEARN→APPLY→TEST→FIX→RETEST cycle.
13. `ACCEPTANCE_EVIDENCE_MATRIX.csv` — 14 acceptance criteria with honest status.
14. `HANDOFF.md` — next actions, dependencies, what needs Owner authority.

## 4. Revision pins

| Copy | Branch · HEAD | Dirty |
|---|---|---|
| M0 worktree | `codex/m0-api-capability` · `700eb1a0b61d1781e64f100e0940433f67a95acf` | 162 |
| Operations worktree | `work/p0-5-r9-egress-control-2026-11-24` · `4c7fa3b8f8e44462ae0874af3bb379e72ebb210e` | 585 |
| Merge base | `204565b14b14217ecade7e354a9481dd76e92dcf` | — |

Both copies share one Git dir (`C:/ПРОЕКТЫ/HermesOS/operations/.git`). `git merge-tree --write-tree` between the two commits reports **no textual conflict** (tree `08f5cf0a98cc2a6c415e3e912c550be81a0aee95`) — the risk is the 175 uncommitted code files on the operations side, not a commit conflict.

## 5. What was actually executed

| Method | Result |
|---|---|
| Vendor contract reading | Yandex `marketSku`/`cardId` vs `offerId`; Ozon `product_id`/`sku`/`offer_id`; WB `nmID`/`chrtID`/`skus` — from local OpenAPI captures |
| Code reading | Both worktrees, targeted `path:line` anchors |
| Route screen | 180 routes enumerated programmatically, 30 shop-facing, all verified by body inspection |
| DDL smoke | `_probe/ddl_probe.py` copies the deployed DDL from the local DB (read-only) to a temp DB and runs 13 insert probes (P1–P13) — reproducible, output in `_generated/ddl_probe_output.txt`. **SYNTHETIC DDL SMOKE (constraint tolerance only, no application behaviour)** |
| Aggregate data check | Local dev DB `crm_app/data/crm.db` is **schema-only, 0 rows** — no mapping evidence available |
| Test execution | **NOT RUN** — no Python env with app dependencies; no test suite executed |
| Marketplace calls | NONE |

## 6. Honesty statements

- No test in this package was executed against the application. Every test row is a specification, status `NOT RUN` or `FAIL (model gap)` where the model itself cannot satisfy it.
- The DDL probes prove constraint behaviour, not application behaviour.
- The mapping report is `NOT VERIFIED`: the local database contains no rows and production data access is not authorized.
- The security specialist's highest-ranked finding (IDOR on `/products/{id}`) was checked against the route table and **withdrawn** — see `INDEPENDENT_REVIEW.md` §4.