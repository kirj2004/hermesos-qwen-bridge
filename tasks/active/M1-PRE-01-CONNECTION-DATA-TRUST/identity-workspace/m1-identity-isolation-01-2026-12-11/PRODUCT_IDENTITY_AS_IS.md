# Product Identity — AS-IS

**Revisions:** M0 `700eb1a` (worktree, 162 dirty) · OPS `4c7fa3b` (worktree, 585 dirty)
**Contract sources (local captures):** `docs/session_artifacts/m0-api-capability-2026-12-02/openapi/yandex-market-partner-api/...`, `.../openapi/wildberries/02-items.yaml`, `.../incoming_official_specs/ozon-seller-official.sanitized.json`

Every semantic claim below is taken from the vendor schema or from code — never from a field name.

---

## 1. What exists in the data model

| Entity | Table | Key | Uniqueness | Purpose in code |
|---|---|---|---|---|
| Shop | `shops` (`crm_app/db.py:930`) | `id`; `shop_uid` (unique) | `shop_uid` global | connection + secrets |
| Master product | `master_products` (`db.py:1050`) | `id` | `(user_id, master_sku)` — `db.py:1078` | cross-marketplace cost grouping |
| Product (card) | `products` (`db.py:1082`) | `id` | `(shop_id, external_id)` — `db.py:1127` | marketplace card row |
| Sku (variant) | `skus` (`db.py:1131`) | `id` | `(shop_id, sku_id)` — `db.py:1162` | variant-level analysis |
| Cost history | `cost_history` (`db.py:1166`) | `id` | none | cost audit trail |
| Order | `marketplace_orders` (`db.py:1246`) | `id` | `(shop_uid, order_id)` — `db.py:1291` | order-level analytics |
| Snapshot | `marketplace_snapshots` (`db.py:1199`) | `id` | **non-unique index only** `(shop_uid, snapshot_date)` — `db.py:1223` | daily aggregates |

Relations: `Product.shop_id → shops.id` (CASCADE), `Product.master_id → master_products.id` (SET NULL, nullable), `Sku.product_id → products.id` (CASCADE), `Sku.shop_id → shops.id` (CASCADE). `MarketplaceOrder` has **no FK** — `shop_uid` is a bare string.

Naming trap worth knowing before reading any code: `CostHistory.sku_id` is declared as a foreign key to **`products.id`**, not to `skus` (`db.py:1183`, docstring at `:1166-1178` explains why).

## 2. Wildberries

| Identifier | Contract meaning | Granularity | Where HermesOS stores it |
|---|---|---|---|
| `nmID` | card/article number (`02-items.yaml:2199`, used as card id throughout) | card | `products.external_id` (`sync.py:544-548`) |
| `chrtID` | "Числовой ID размера для данного артикула WB" (`02-items.yaml:2697`) | size | **not stored** |
| `skus[]` | "Баркод товара" (`02-items.yaml:2707`) | size/barcode | `skus.sku_id`, one row per barcode (`sync.py:598-607`) |
| `vendorCode` | seller article | card | `products.vendor_code` (`sync.py:571`) |

Consequence: a WB card with 3 sizes produces **1 product + 3 sku rows** — the only marketplace where variant rows exist. Because `chrtID` is not stored, a size is addressable only by its barcode; if a barcode changes upstream, the old `skus` row becomes unreachable from the new payload (upsert is by `(shop_id, sku_id)`).

## 3. Ozon

| Identifier | Contract meaning | Granularity | Where HermesOS stores it |
|---|---|---|---|
| `product_id` | card id (import/list responses pair it with `offer_id`) | card | `products.external_id` (`sync.py:649-675`) |
| `offer_id` | seller article — mutable | card | `products.vendor_code` (`sync.py:675`, `:684`) |
| `sku` | Ozon numeric variant id (example: `product_id 3397917680`, `sku 987654321`) | variant | **not stored** |
| posting line `products[]` | `sku`, `offer_id`, `quantity` per line | order line | validated (`tools/ozon_api.py:276-280`) then kept **only inside `raw_data`** |

Consequence: Ozon catalog produces `products` rows only — **zero `skus` rows** (the only `Sku(...)` writers are `sync.py:607` and `tools/_stage_prices_only.py:214`, both WB paths). Order persistence writes one row per posting with a **summed** quantity (`tools/ozon_api.py:289-303`) and no line identity.

## 4. Yandex Market

| Identifier | Contract meaning | Granularity | Where HermesOS stores it |
|---|---|---|---|
| `marketSku` | "Идентификатор карточки на Маркете" (`UpdateMappingDTO.yaml:11-14`) | card | **not stored** — but exposed by a different endpoint (`OrdersStatsItemDTO.yaml:43-45`), not ingested today |
| `cardId` | "Идентификатор карточки на Маркете" (`GetMappingDTO.yaml:3-9` description) | card | **not stored** — `grep -r cardId crm_app tools` → **0 occurrences** |
| `offerId` / `shopSku` | seller's own offer | variant | `products.external_id` **and** `products.vendor_code` (`sync.py:716`, `:741`, `:750`) |
| `mapping.*` | card binding payload | card | read only for `marketCategoryId` (`crm_app/xray_yam.py:326-327`) |

Consequence, and this is the single most damaging identity defect: `Product.external_id` = `offerId`, i.e. the **seller's variant key is stored as if it were the card**. `YamCard` (`xray_yam.py:90-111`) has no card field at all. One Yandex card with N offers therefore becomes **N product rows**, and the card cannot be reconstructed from the database afterwards — the card id was never persisted.

The model's own documentation states this conflation as if it were correct: `db.py:1085-1086` ("`external_id` — … ЯМ `offerId`") and `db.py:1132-1133` ("Размер/вариация карточки: barcode (WB) / SKU (Ozon) / offerId (ЯМ)"). For Yandex the same value is declared as both card and variant.

## 5. Cross-marketplace collisions

| Collision | Detected by DB? | Evidence |
|---|---|---|
| Same `external_id` in two shops | **allowed** (correct) | probe P1 ALLOWED |
| Same `external_id` twice in one shop | blocked | probe P2 → `UNIQUE constraint failed: products.shop_id, products.external_id` |
| Same string as `products.external_id` and `skus.sku_id` in one shop | **allowed** | probe P4 ALLOWED |
| Yandex variant promoted to product row | **allowed** | probe P5 ALLOWED (by design of current code) |
| Ozon `product_id 123` vs Yandex `offerId "123"` in the same shop | cannot occur — one shop has one `marketplace`; but in *different shops of one user* the grouping layer has no type discriminator | `shops.marketplace` single-valued; `master_products` has no id-type |
| Duplicate snapshot `(shop_uid, snapshot_date)` | **allowed** | probe P7 ALLOWED → double-counting possible |
| Order with unknown `shop_uid` | **allowed** | probe P10 ALLOWED → no FK on `marketplace_orders` |
| `tenant_id` NULL on any marketplace row | **allowed** | probes P3, P13 ALLOWED |

Probe method: deployed DDL from `crm_app/data/crm.db` (read-only) applied to a temporary DB, synthetic inserts, `PRAGMA foreign_keys=ON`. Status: **SYNTHETIC TESTED (DDL only)** — not application behaviour.

## 6. Order-level identity

`_persist_marketplace_orders` (`sync.py:1087`) extracts `order_id` from `saleID/srid/id/orderId/orderUid/odid` and `nm_id` **only** from `nmId/nmID/nm_id` (`sync.py:1122-1127`), then writes one row per order and skips rows with no key (`sync.py:1119-1120`, silent `continue`).

- WB: `nm_id` populated; sales/returns distinguished by `record_type` prefix (`sync.py:1219-1222`).
- Ozon: `nm_id` stays NULL; quantity = sum over lines; lines only in `raw_data`.
- Yandex: `nm_id` stays NULL; quantity = sum over items (`tools/yam_api.py:277-278`); items only in `raw_data`.

Therefore: **profit per SKU is not derivable from indexed columns** for Ozon and Yandex. JSON1 is available in this SQLite build (verified: `json_extract('{"a":1}','$.a')` → `1`), so an extraction query is technically possible — but it is unindexed, has no join semantics, and would run per row at report time. Order-level sums cannot be decomposed arithmetically.

## 7. What is actually proven vs assumed

| Claim | Status |
|---|---|
| `external_id` holds nmId / product_id / offerId respectively | VERIFIED (code anchors above) |
| Yandex card id never stored | VERIFIED (0 occurrences + dataclass) |
| Ozon/Yandex produce no `skus` rows | VERIFIED (only two `Sku(` writers, both WB) |
| Order lines not persisted as entities | VERIFIED (schema + normalizers) |
| `marketplace_orders` has no FK to shops | VERIFIED (DDL probe) |
| Snapshot duplicates allowed | VERIFIED (DDL probe) |
| Which marketplace payload variants exist in practice | NOT VERIFIED — no live data authorized |
| Barcode/offer-id mutation rates | NOT VERIFIED — no data |