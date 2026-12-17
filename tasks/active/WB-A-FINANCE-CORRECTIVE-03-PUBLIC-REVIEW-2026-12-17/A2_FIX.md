# A2 — uint64 validation for `chrtId`

**Status:** `IMPLEMENTED` + `TESTED` locally (targeted A2 tests and full regression pass). Independent review is **PENDING**.

## Cause

Pinned OpenAPI `sources/wb_openapi_2026-12-15/12-reports.yaml` declares `ResponsePaidStorage.chrtId` as `type: integer`, `format: uint64`. The previous normalizer used `_storage_api_integer`, which rejected bool/non-int but accepted negative Python integers such as `-1`. JSON Schema uint64 is in `[0, 2**64 - 1]`; Python `int` is signed and unbounded, and `bool` is a subclass of `int`, so explicit unsigned-range and exact-type checks are required.

## Patch

- **`wizards/core/wb_finance.py`** (SHA-256 `a408c8ef42d04bb444b926e351fe5a9ac5784741d3de642b5db11b4155433f52`; before `3a01070f5043cadfc0d26ddfee594138519b988550da6a7b036939778fe1f8af`)
  - Added `UINT64_MAX = (1 << 64) - 1` and `_storage_api_uint64(value, field_name)`.
  - `_storage_api_uint64` rejects `bool`, non-`int` (float, Decimal, str, None, containers), negative values and values `> UINT64_MAX`, with `storage_api_field_not_integer:<field>` / `storage_api_field_out_of_uint64_range:<field>`.
  - `normalize_paid_storage_row` now validates `chrtId` with `_storage_api_uint64`; no implicit float/string conversion.
  - Neighbor fields (`officeId`, `giId`, `nmId`, `barcodesCount`, `palletPlaceCode`) keep `_storage_api_integer` (exact int, bool rejected; no range narrowing added beyond existing schema contract).
- **`tests/test_wb_a_kir70_corrective03.py`** includes A2 tests; held-out test adds unseen interior/overflow values.

## Contract behavior verified

| Input | Expected / actual |
|---|---|
| `0` | ACCEPT |
| `1` | ACCEPT |
| `2**64 - 1` | ACCEPT |
| `2**64 - 2`, `12345678901234567890` (held-out unseen) | ACCEPT |
| `-1`, `-2` | REJECT |
| `2**64`, `2**64 + 1` | REJECT |
| `True`, `False` | REJECT (bool subclass of int explicitly rejected) |
| `1.0`, `1.5` | REJECT (no implicit float->int) |
| `"1"`, `"18446744073709551615"` | REJECT (no implicit string coercion) |
| `None` / missing | REJECT under required/non-nullable `chrtId` contract |

Tests: `test_a2_01_chrtid_accepts_uint64_boundaries` (parametrized), `test_a2_02_chrtid_rejects_invalid_uint64_and_types`, `test_a2_03_neighbor_integer_fields_still_reject_bool_and_float`, `test_a2_04_int_is_not_unsigned_integer_and_bool_is_int_subclass`; held-out `test_c03_heldout_uint64_unseen_interior_and_overflow`.

Readback: Python `int` is an arbitrary-precision signed type, not an unsigned 64-bit integer, so range enforcement must be explicit; `bool` is a subclass of `int` (`isinstance(True, int) is True`), so `type(value) is int` or explicit `isinstance(value, bool)` rejection is mandatory. The implementation uses exact-type rejection plus range check and preserves the existing normalization of all other fields.

Log: `[SOURCE_LOG_NOT_PUBLISHED:test_wb_a_kir70_corrective03.log]` (37 passed).
