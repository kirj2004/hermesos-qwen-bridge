# M1 Identity & Workspace — prior work summary

**Document ID:** QWB-M1PRE01-IDENTITY-SUMMARY-001  
**Source package:** local `docs/session_artifacts/m1-identity-isolation-01-2026-12-11/`  
**Date of source analysis:** 2026-12-11  
**Status:** HISTORICAL STATIC BASELINE — REVALIDATION REQUIRED

This is a sanitized summary of the existing identity/workspace package. It is included to prevent repeated discovery. The full selected AS-IS/TARGET documents and test specifications are in `identity-workspace/`.

## 1. Marketplace identity findings from the 2026-12-11 source snapshot

| Marketplace | Card identity | Offer / variant identity | Historical implementation finding |
|---|---|---|---|
| Wildberries | `nmID` | `chrtID`, `skus[]` barcode, `vendorCode` | `products` stores card; `skus` rows are created for barcode variants; `chrtID` not persisted |
| Ozon | `product_id` | `sku` numeric variant; `offer_id` seller article | `products` keyed by product_id; offer_id mapped to vendor_code; no first-class SKU rows; order-line detail remains in raw_data |
| Yandex Market | `marketSku` / `cardId` | `offerId` / `shopSku` | historical code stored offerId as product external_id; card identity was not persisted; no separate SKU rows |

Other historical findings:
- Marketplace orders were persisted at order grain, with no first-class order-line entity.
- Ozon/Yandex order item identity remained inside raw payload; per-SKU economics could not be reconstructed from indexed columns.
- Master-product grouping and cost mapping were user-scoped rather than workspace-scoped.
- Snapshot uniqueness and order/shop referential integrity needed explicit checks.

These are 2026-12-11 findings, not claims about the current code. Recheck against the supplied source snapshots and later M0 work.

## 2. Workspace/tenant findings from the 2026-12-11 source snapshot

- Workspace and membership entities existed, but marketplace Shop records were not bound to a workspace in the inspected schema.
- Marketplace access commonly used a user-string owner convention; nullable `tenant_id` fields were not a substitute for enforced workspace scoping.
- A fail-closed `workspace_access.py` resolver existed only as an untracked Operations-worktree candidate; it must not be described as canonical or integrated.
- The previous audit screened 180 routes, including 30 shop-facing routes. It was a static/manual screen, not proof of every dynamic route or runtime path.
- The local development database contained zero shop/user/workspace/product/order rows. Shop-to-workspace mapping was therefore NOT VERIFIED. Production data was not accessed.
- 18 identity and 22 tenant-isolation test scenarios were specified. The test suite was NOT RUN.
- 13 synthetic DDL insert probes were performed; they tested constraint tolerance only, not application behavior.

## 3. Prior review corrections worth preserving

A specialist previously claimed a generic `GET /products/{id}` cross-tenant IDOR. That claim was checked against the route table and withdrawn because the route did not exist in the inspected source. Do not repeat it unless new source evidence proves a corresponding route.

The surviving structural concern was not a proven IDOR: ownership was enforced by repeated handler conventions, with no single enforced marketplace Shop → Workspace invariant.

## 4. Existing target proposals — not decisions

- `PRODUCT_IDENTITY_TARGET.md` proposes explicit card/variant/order-line identity, alias history and collision handling.
- `WORKSPACE_ISOLATION_TARGET.md` proposes workspace-bound shops, fail-closed request context, scoped query enforcement and background-job revalidation.
- `IMPLEMENTATION_SEQUENCE.md` proposes a post-M0 sequence and a baseline-consolidation gate.

All are historical engineering proposals. They are NOT OWNER APPROVED, do not authorize schema changes or migrations, and must be compared with the current owner-approved contracts before reuse.

## 5. Revalidation priorities

1. Verify whether M0 work changed the identity model, order normalization, Shop ownership or workspace resolver.
2. Verify whether KIR-66 or other M0 work has actually been dispatched/completed; Linear task briefs alone are not evidence of implementation.
3. Reconcile the 2026-12-11 mapping status with any later authorized evidence. Do not infer mappings from empty local DBs.
4. Preserve marketplace-specific semantics; do not force one generic identifier across all platforms.
5. Distinguish M1 identity/data trust from M2 finance parity.
