# Product Identity — TARGET model

**Principle:** reuse `products`, `skus`, `master_products`; add only what cannot be expressed today. Nothing here is approved for implementation; this is a design proposal for Owner decision.

---

## 1. Target model (textual ER)

```
users 1──n master_products            (user_id FK; master_sku unique per user)
              │ 1
              │ n
shops 1──n products ──────────────────┐  (external_id = marketplace CARD key)
  │            │ 1                    │
  │            │ n                    ├─1 identity_alias (key history)
  │          skus ─────────────────────┘
  │            │ 1
  │            │ n
  │        order_lines ──n──1 marketplace_orders (shop_uid, order_id)
  │                               │
  └───────────────────────────────┘  (both carry shop_uid; FK added on lines)
```

## 2. Entity responsibilities (after target)

| Entity | Holds | Does NOT hold |
|---|---|---|
| `products` | one marketplace **card**: WB `nmID`, Ozon `product_id`, Yandex `marketSku`/`cardId` | variant keys, prices per variant |
| `skus` | one sellable **variant/offer**: WB barcode + `chrtID`, Ozon `sku` (numeric) + `offer_id`, Yandex `offerId` (shopSku) | card identity |
| `order_lines` (new) | one order line: marketplace variant key, offer id, quantity, price basis, resolved `sku` row | aggregates |
| `marketplace_orders` | order header: order id, status, dates, totals | line detail (only as denormalized cache) |
| `identity_alias` (new) | mapping of a **changed** upstream key: `(shop_id, entity_type, old_key) → (new_key, valid_from, valid_to)` | current keys |
| `product_group_history` (new, small) | `product_id`, `old_master_id`, `new_master_id`, `changed_at`, `changed_by` | grouping state |
| `master_products` | grouping + shared cost | marketplace identity |

## 3. Columns to add (minimum set)

| Table | Column | Type | Rule |
|---|---|---|---|
| `products` | `card_key` | text nullable | Yandex `marketSku`; for WB/Ozon equals `external_id` after backfill (or keep NULL and treat external_id as card) |
| `products` | `key_type` | text NOT NULL default `card` | guards future ambiguity |
| `skus` | `variant_key` | text NOT NULL | WB barcode, Ozon `sku`, Yandex `offerId` — replaces overloaded `sku_id` semantics |
| `skus` | `offer_id` | text nullable | seller article at variant level (Ozon `offer_id`, Yandex `offerId`, WB `vendorCode`) |
| `skus` | `platform_variant_id` | text nullable | Ozon `sku`, WB `chrtID`, Yandex `shopSku` |
| `order_lines` | see §5 | — | new table |
| `marketplace_orders` | `lines_count`, `lines_complete` | int/bool | honest partial flag when payload was not expanded |

Migration note: `sku_id` must **not** be renamed in place — keep it as a compatibility column, populate `variant_key` from it, and switch readers behind a flag. Renaming a column in SQLite forces a table rebuild, which is the highest-risk operation on this schema.

## 4. Identifier taxonomy and uniqueness

| Identifier | Stable? | Mutable upstream? | Uniqueness scope | Role |
|---|---|---|---|---|
| WB `nmID` | card-level, platform-assigned | yes (card re-created) | per marketplace | card key |
| WB `chrtID` | size, platform | rarely | per card | variant technical id |
| WB barcode | size | **yes** (seller can edit) | per shop | variant key (with alias on change) |
| Ozon `product_id` | card, platform | yes (re-created) | per marketplace | card key |
| Ozon `sku` | variant, platform | yes (variant re-created) | per marketplace | variant key |
| Ozon `offer_id` | seller article | **yes, freely** | per shop | offer reference only — never a primary key |
| Yandex `marketSku`/`cardId` | card, platform | rarely | per marketplace | card key (currently missing) |
| Yandex `offerId`/`shopSku` | variant, seller | **yes** | per shop | variant key |
| order id | immutable | no | per shop | order key |
| `master_sku` | internal, user-controlled | yes | per user | grouping key (needs history table) |

**Rule:** a seller-mutable identifier is never used as a primary key. It is stored as an attribute plus an alias row when it changes.

## 5. Order lines

```
order_lines(
  id, shop_uid, order_id, line_no,
  UNIQUE(shop_uid, order_id, line_no),
  marketplace_variant_key,  -- Ozon sku / YM offerId / WB nmID+barcode
  offer_id, nm_id, barcode,
  quantity, price_basis, price_basis_status,
  sku_row_id FK skus(NULL allowed),
  resolution_status,        -- resolved | unresolved | ambiguous
  raw_line_json
)
```

Mandatory because: profit-per-SKU is (line revenue − line cost − line commission); order-level quantity sums cannot be decomposed, and JSON in `raw_data` cannot be joined or indexed deterministically (independent review, §3 of `INDEPENDENT_REVIEW.md`).

## 6. Normalisation rules

1. Trim whitespace; empty string → NULL (never `''` as a key).
2. Numeric platform ids (Ozon `product_id`/`sku`, WB `nmID`, YM `marketSku`) stored as decimal strings with no leading zeros.
3. Seller offer ids: case-sensitive, no case folding, no unicode normalisation beyond NFC — vendors treat them as opaque.
4. Barcodes: digits only; reject non-numeric with a recorded reason (do not silently convert).
5. Never derive one identifier from another (no `external_id = vendor_code` fallback as in `sync.py:741`).

## 7. Conflict, merge, split rules

| Situation | Rule |
|---|---|
| Same key, different attributes | update mutable attributes; key immutable |
| Same key, different entity (e.g. variant key equal to another card key) | **conflict record**, no overwrite; surfaced to the seller |
| Key changed upstream | write `identity_alias` row, keep entity id, relink children |
| Two cards of one product | merge only on explicit seller action or identical barcode across shops; never on name similarity |
| Split | allowed with `product_group_history` entry; order lines keep `sku_row_id` if still valid |
| Unresolvable line | store with `resolution_status='unresolved'`; never drop silently |

## 8. Reuse / fix / create

| Decision | Item | Why |
|---|---|---|
| **Reuse** | `products`, `skus`, `master_products`, `cost_history` | structure is sound; keys are right, only Yandex card is missing |
| **Fix** | Yandex catalog parser (`xray_yam.py:295-347`), `Product.external_id` semantics, `vendor_code` overload (`sync.py:741`), snapshot uniqueness (`db.py:1223`), order skip (`sync.py:1119`) | wrong data or silent loss |
| **Extend** | `skus` for Ozon/YM; `products.card_key`; order lines; alias history | missing entities |
| **Create new** | `order_lines`, `identity_alias`, `product_group_history` | cannot be expressed today |

## 9. Migration path (no destructive step in M1)

1. **Additive DDL only**: new nullable columns + new tables. No renames, no drops.
2. **Yandex card backfill requires a live re-read.** For catalog rows the database cannot supply it: catalog payloads are not persisted and `cardId` never entered the code. Recovery path 1: re-read `offer-mappings` and take `mapping.marketSku`. Recovery path 2 (partial): if the Yandex **OrdersStats** source is added, each line carries `marketSku` + `shopSku` (`OrdersStatsItemDTO.yaml:43-47`), which reconstructs the card for ordered items only. Without one of these, Yandex cards stay unrecoverable — state this explicitly in the M1 report.
3. **Ozon/Yandex skus**: re-sync catalog; delisted variants remain absent (acceptable, recorded as unresolved).
4. **order_lines**: replay from `raw_data` with a bounded, idempotent parser keyed by `(shop_uid, order_id, line_no)`; verify `sum(qty) == header.qty` before enabling reads.
5. **Snapshots**: delete/deduplicate duplicates *before* adding the unique index — this is the only step that may need a data decision by the Owner.
6. **Flip readers** table by table behind a feature flag; keep old reads until the new ones are proven.

## 10. What this proposal deliberately does not do

- It does not introduce a new "SKU registry" service or a canonical product catalogue — `master_products` already plays that role.
- It does not require a new identity engine: the marketplace keys are authoritative, and this is deterministic key management, not probabilistic matching.
- It does not change the Free/Basic limits or the pricing model.