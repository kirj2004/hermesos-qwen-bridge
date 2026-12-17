# Held-out and transfer reconciliation

**Historical records are preserved without rewriting.** This file reconciles the 2026-12-15 independent review conflict and creates a new, separate, sealed held-out chain and a new transfer retest. No self-grade beyond `TESTED`; independent grade remains **PENDING**.

## 1. Historical held-out conflict (not rewritten, not declared PASS)

Independent review package `WB-A-KIR70-INDEPENDENT-REVIEW-2026-12-15/` (manifest verified 12/12; PIN `41d3dd65526e2830be67ae8eba34b3868a1cddb3a9c1e42d03ffac7392b4653f`; `FINAL_INDEPENDENT_REVIEW.md` SHA-256 `e40b5064c2894195fbc0819c30bfc06ef4fc1d131f874c878508e2775696d221`) recorded:

- Historical `EXE001_HELD_OUT_TEST.md` SHA-256 `26308cf87e8a1293f1a7508a5ae23182e22e6fba881bac1ef65e3972b0a706ae` and `[SOURCE_LOG_NOT_PUBLISHED:test_heldout.log]` SHA-256 `cfa30d0836433530b03894aca8eabd398bf3d802577db1718e9c0f07fb628856` reference `test_heldout_multiday_seven_daily_rows_complete_and_summed` (self-reported 6 passed).
- Current `tests/test_wb_a_kir70_adversarial.py` (start snapshot SHA-256 `367647d3e8f8c3b1abcecee42c0f9108a7695fbb409cbb335e79ca55bef28892`) contains `test_heldout_multiday_seven_daily_rows_partial_not_complete`.
- The historical prediction/test-source/execution-log identity at execution time cannot be established from the preserved artifacts (the test content differs); the historical held-out result remains **BLOCKED / NOT VERIFIED**, and no convenient test was selected to claim PASS. Historical files were not modified.
- `HELD_OUT_TRANSFER_REVIEW.md` SHA-256 `c9fc4c795e7fea409bec8c61cd794b355bfc9e4c58547d549e82bbc1a1b98855` is retained as the independent review reference.

## 2. New CORRECTIVE-03 held-out chain (separate; sealed prediction before test source)

- Prediction: `held_out/EXE001_CORRECTIVE03_HELDOUT_PREDICTION.json`, written **2026-12-15T20:51:14Z** before the test source file was created; SHA-256 `229efa3ccb23fbde927ff1702a1c5c80e738bc695935944a63505bbd94fd06e5`.
- Test source: `tests/test_wb_a_corrective03_heldout.py` (copy `held_out/test_wb_a_corrective03_heldout.py`), SHA-256 `51157b52b868c25a32c91e16b40569d1e7e263d510baafce72fc80bce9a75cb9` (sealed in `held_out/EXE001_CORRECTIVE03_HELDOUT_TEST_SHA256.txt`).
- Execution: Python 3.12.12 venv (`.../cache/scratch/kir66/venv312/Scripts/python.exe`), command `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH='[LOCAL_PATH_REDACTED]' python -B -m pytest tests/test_wb_a_corrective03_heldout.py -q --tb=short -p no:cacheprovider`, working directory `[LOCAL_PATH_REDACTED]
- Execution log: `[SOURCE_LOG_NOT_PUBLISHED:test_wb_a_corrective03_heldout.log]` SHA-256 `b5897b0918cec8b36fef2232ec5d78106973cfeee268738977a25d8c83dd874d`; exit code 0; result **4 passed** (1 unrelated opentelemetry deprecation warning).
- Prediction vs observed (implementer comparison, **not an independent grade**):

| Predicted test | Predicted outcome | Observed | Match |
|---|---|---|---|
| production lifecycle polling new -> processing -> done, partial rows | lifecycle polling succeeds; partial; observed sum 61.00; total None; provenance true | passed; 5 HTTP calls; partial; 61.00; total None; provenance true | Yes |
| offline fixture 204 never empty_complete | unavailable; provenance false; storage_total None; finance_overview not actual/zero | passed; exact fail-closed behavior | Yes |
| unseen uint64 interior/overflow | 0, 2**64-2, 12345678901234567890 accepted; 2**64, 2**64+1, string, True rejected | passed | Yes |
| production receipt status SHA tamper | fail closed; non-complete; total None; provenance false | passed | Yes |

**Status:** `EXECUTED_SELF_REPORT_ONLY / INDEPENDENT_GRADE=PENDING`. This new chain is separate from the historical chain and does not erase its BLOCKED/NOT VERIFIED disposition.

## 3. Historical transfer 001/003 (preserved unchanged)

- Transfer 001 `getV1WarehouseRemains`: historical result **FAIL** (wrong `dateFrom`/`dateTo` assumption, wrong 8-day paidStorage-like ledger assumption). Preserved; not rewritten. Correction evidence: official contract does not support a paidStorage-like 8-day ledger; source `sources/wb_openapi_2026-12-15/12-reports.yaml` and historical comparison files (`EXE001_TRANSFER_PREDICTION.md` SHA-256 `528b5cb01dc68fb580119ebb25f88dbe742d9c5eca95156830b9f29f7701dafe`, `EXE001_TRANSFER_COMPARISON.md` SHA-256 `0c7cac471dc05d1067557cbfcf085eb33b16c0d9d1a7025e062426786f82170c`, sealed reference `0017d2026e4f093d3e63f51e1ed64b6978cd74681e105b96ca920d2bf918f294`). No new live call was made.
- Transfer 003 `getV1SupplierSales`: historical result **PARTIAL**. Strengths preserved: correct GET path, no request body, read-only, Authorization, `dateFrom`, array/`$ref`, no established currency, no basis to confirm total from HTTP 200 and row count. Errors corrected from pinned contract:
  - `dateTo` is **not** a parameter of `getV1SupplierSales`;
  - `page`/`limit` are **not** parameters;
  - `flag` semantics: `flag=0` returns last changed orders; `flag=1` returns orders changed since `dateFrom`, up to **80 000** rows per request; response is an array and there is no page/limit cursor; an empty array is exhaustion guidance, not proof of financial total;
  - no `currency` property in `SalesItem`.
- Skill statuses are kept separate: historical 001 `FAIL`, historical 003 `PARTIAL`; current self-reported state after correction/retest: **EVIDENCED** (not `ACCEPTED`; `INTEGRATED` and `RUNTIME VERIFIED` not assigned).

## 4. New transfer correction / retest

- Prediction/record: `transfer/EXE001_CORRECTIVE03_TRANSFER_RETEST_PREDICTION.json`, written **2026-12-15T20:51:33Z** before retest execution; SHA-256 `2bbb20a60321091cef28be4d7bf426f7dbe00349e2caef25340b3fc626b629c8`. Honest note: the unfamiliar method contract facts were inspected while designing the retest; this is a correction/retest, not a blinded first attempt.
- Test source: `tests/test_wb_a_corrective03_transfer.py` (copy `transfer/test_wb_a_corrective03_transfer.py`), final SHA-256 `4acec9d496e62cddd8a76f1e210eb9426d4c7a3a90eb165890092e9e16d73e8c`; first-run source is preserved in `transfer/test_wb_a_corrective03_transfer_first_run.py` (see SHA list).
- First retest run failed **2 failed** because the test asserted a literal `lastChangeDate` string in the `dateFrom` description; observed contract states the date of last change in RFC3339 format. That was a test-assertion defect (not an API-history rewrite); the test was corrected to assert the actual contract wording, and both results are preserved: `[SOURCE_LOG_NOT_PUBLISHED:transfer_retest_corrective03_first_run.log]` (RC=1) and `[SOURCE_LOG_NOT_PUBLISHED:transfer_retest_corrective03_run2.log]` (RC=0, **2 passed**; copy also in `[SOURCE_LOG_NOT_PUBLISHED:test_wb_a_corrective03_transfer.log]` from final regression-targeted run).
- New tests:
  - `test_c03_transfer_supplier_sales_corrections_from_sealed_003` — verifies corrected SupplierSales facts (GET, required `dateFrom`, optional `flag`, no `dateTo`/`page`/`limit`, 80 000 cap, array `SalesItem`, no currency, response codes).
  - `test_c03_transfer_unfamiliar_supplier_orders_contract` — applies the learned contract-reading method to **unfamiliar `getV1SupplierOrders`** (not in the 35 WB-A method records): GET `/api/v1/supplier/orders`, required `dateFrom` last-change semantics with UTC+3, optional `flag` default 0 with 80 000 cap and `flag=1` lastChangeDate semantics, no `dateTo`/`page`/`limit`, no requestBody, HeaderApiKey, 200 array `OrdersItem`, no `currency`, 400/401/402/403/429, 90-day retention, 30-minute preliminary data, empty `[]` exhaustion + lastChangeDate cursor advice.
- **Status:** `TESTED` (self-report), independent grade **PENDING**; no `ACCEPTED` claim.

