# CORRECTIVE-03 — FINAL WB-A CLOSURE REPORT

**Project:** HermesOS · **Contour:** M0 -> Wildberries Finance -> Block A (WB-A) · **Canonical task:** KIR-70 · **Related:** KIR-67, KIR-68, KIR-69 · **Mode:** OFFLINE-FIRST / READ-ONLY external / OWNER-SUPERVISED · **Date:** 2026-12-15 (UTC).

## A. Final verdict

`READY FOR FINAL INDEPENDENT REVIEW`

Technical work is locally implemented, tested and evidenced. **Independent review is PENDING and Owner acceptance is PENDING**; WB-A and M0 are not declared closed, and no `VERIFIED` / `OWNER_ACCEPTED` claim is made by self-assessment.

## B. What was fixed

| Defect | Cause | Changed file(s) | Patch essence / why it closes the defect | Before SHA-256 | After SHA-256 |
|---|---|---|---|---|---|
| A1-001 / A1-002 | Public `PaidStorageDownloadTransport.__init__` accepted caller `client_factory` / `base_url`; `fetch_download()` minted a production-looking receipt from synthetic 204; task/period were caller arguments without trusted lifecycle binding. Prior removal of `_issue_storage_receipt` was insufficient because the public transport itself remained injectable. | `wizards/core/wb_finance.py`; `wizards/services/finance_overview.py`; new `wizards/core/wb_finance_offline.py` | Production transport accepts only token/timeout, pins host/endpoints, builds internal httpx client with no redirects; process-registry lifecycle binds create -> task ID -> status done -> download -> actual response SHA; receipt validates trust state, registry, request context, task/period/replay; synthetic/offline 204 fails closed (`unavailable`, no `empty_complete`/zero); offline fixtures isolated with `trust_state=offline_fixture`. | `wizards/core/wb_finance.py` `3a01070f5043cadfc0d26ddfee594138519b988550da6a7b036939778fe1f8af`; `finance_overview.py` `1ecb9fef3188f93a6975823c978aea15311afb50e12276d825424972e1dc9ac5` | `wizards/core/wb_finance.py` `a408c8ef42d04bb444b926e351fe5a9ac5784741d3de642b5db11b4155433f52`; `finance_overview.py` `78cedc2bcd705a51542487fb319b003ead5e74f17f535da7647331aa8c726148`; new offline `6dd442d7904b46c56832819b15e687ea2072f0dff8b8d45aa349bb87e641e357` |
| A2-001 | `chrtId` is OpenAPI `integer/uint64`; prior integer validator accepted `-1` and Python `bool` is an `int` subclass. | `wizards/core/wb_finance.py` | `_storage_api_uint64`: exact int, `0 <= value <= 2**64 - 1`; rejects negative, overflow, bool, float, string, None; neighbor integer fields preserved. | see above | `a408c8ef42d04bb444b926e351fe5a9ac5784741d3de642b5db11b4155433f52` |

New test files: `tests/test_wb_a_kir70_corrective03.py` (37 tests: 23 A1 adversarial + 4 A2 + 10 migrated/extra) SHA-256 `c8abddd6c5571aa7b0be189ec689b867fc1d1e7d03fa5542135891eeec96e3a1`; held-out `tests/test_wb_a_corrective03_heldout.py` SHA-256 `51157b52b868c25a32c91e16b40569d1e7e263d510baafce72fc80bce9a75cb9`; transfer `tests/test_wb_a_corrective03_transfer.py` SHA-256 `4acec9d496e62cddd8a76f1e210eb9426d4c7a3a90eb165890092e9e16d73e8c`. Five existing tests were migrated to offline trust-state fixtures; all 11 changed/added files and before/after hashes are in `CHANGED_FILES.csv`, diffs in `patches/`, copies in `final_files/`.

Technical readback:
- **A1:** a caller can still construct a `StorageResponseReceipt` or an offline fixture, but it is not in the process registry / has wrong production trust state and is rejected; `empty_complete` requires a real registered create -> status `done` -> download lifecycle with matching task/period and actual response SHA. Offline 204 returns `unavailable`, `storage_total=None`, provenance `false`. Threat model is explicitly limited: no remote attestation; malicious code already running in the same Python process and able to mutate modules/memory/registries is out of scope and would require process isolation.
- **A2:** `type(True) is bool`, although `isinstance(True, int)` is true; Python `int` is signed/unbounded. The new validator requires exact int and unsigned 64-bit range; `-1`, `2**64`, bools, floats, numeric strings and `None` are rejected; `0`, `1`, `2**64-1`, unseen interior values accepted.

## C. What was tested

All commands ran from `[LOCAL_PATH_REDACTED] with Python 3.12.12 pytest venv (`.../cache/scratch/kir66/venv312/Scripts/python.exe`, pytest 9.1.1, PyYAML 6.0.3), `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH='[LOCAL_PATH_REDACTED]'`, `-B -m pytest -q --tb=short -p no:cacheprovider`. No live API call was made.

| Test set | Result | Exit | Evidence |
|---|---|---|---|
| A1/A2 targeted (`tests/test_wb_a_kir70_corrective03.py`) | **37 passed**, 1 pre-existing opentelemetry warning | 0 | `[SOURCE_LOG_NOT_PUBLISHED:test_wb_a_kir70_corrective03.log]` |
| CORRECTIVE-02 regression | **19 passed**, 1 warning | 0 | `[SOURCE_LOG_NOT_PUBLISHED:test_wb_a_kir70_corrective02.log]` |
| New sealed held-out | **4 passed**, 1 warning | 0 | `[SOURCE_LOG_NOT_PUBLISHED:test_wb_a_corrective03_heldout.log]` |
| Transfer retest (`SupplierSales` + unfamiliar `SupplierOrders`) | **2 passed**, 1 warning; first run 2 failed due to test assertion wording and preserved | 0 (run2); 1 (first run) | `[SOURCE_LOG_NOT_PUBLISHED:test_wb_a_corrective03_transfer.log]`; `[SOURCE_LOG_NOT_PUBLISHED:transfer_retest_corrective03_first_run.log]`; `[SOURCE_LOG_NOT_PUBLISHED:transfer_retest_corrective03_run2.log]` |
| B4 schema validation (Python 3.14.9 / jsonschema 4.26.0) | **35/35 valid**, exit 0, schema SHA `d64f26dd79fa8c8cd3835bfba5640cf708b8565852dbdaea1c3a7f2098f1eccb` | 0 | `[SOURCE_LOG_NOT_PUBLISHED:b4_schema_validation_stdout.log]`, `[SOURCE_LOG_NOT_PUBLISHED:b4_schema_validation_exit_code.txt]` |
| B4 missing-dependency fail-closed (Python 3.12.12) | FAIL `jsonschema_not_installed`, no false PASS | 2 | `[SOURCE_LOG_NOT_PUBLISHED:b4_missing_dependency_stdout.log]`, `[SOURCE_LOG_NOT_PUBLISHED:b4_missing_dependency_exit_code.txt]` |
| Historical package integrity | review 12/12; C01 41/41; C02 51/51; A1-FOLLOWUP 5/5; CLOSE-04 87/87; all PINs match | 0 | `[SOURCE_LOG_NOT_PUBLISHED:historical_package_integrity_check.log]` |

Detailed test evidence and first-run explanation: `TEST_RESULTS.md`; held-out/transfer chain: `HELD_OUT_TRANSFER_RECONCILIATION.md`.

## D. Regression

- **Command:** `python -B -m pytest tests/test_wb_a_*.py -q --tb=short -p no:cacheprovider` (12 files).
- **Result:** **170 passed; 0 failed; 0 skipped; 1 warning; exit code 0** (`[SOURCE_LOG_NOT_PUBLISHED:wb_a_full_regression.log]`, `[SOURCE_LOG_NOT_PUBLISHED:wb_a_full_regression_exit_code.txt]`).
- **Skipped:** 0. **Warning:** pre-existing FastAPI/opentelemetry `DeprecationWarning` (`opentelemetry._logs`), unrelated.
- Historical independent review had 127 passed on the earlier version; the final corrected version yields 170 passed including 43 new CORRECTIVE-03/held-out/transfer tests. See `REGRESSION_RESULTS.md`.

## E. B3 / B4 / B5 final reconciliation

### B3 — API evidence reconciliation (35 existing records; no new inventory / no live calls)

- Sources: `methods/WB-M-*.json` (35) and `B3_STATUS_DIFF.csv` (35 unique rows); 0 missing/duplicate records; 0 mismatches in live status/final disposition/verification levels.
- Reported values verified: **9** empty-2xx reclassifications (changed rows), **20** `verified_with_limitations`, **13** `partially_verified`, **2** `blocked_with_root_cause`; B2 paidStorage refresh overlay **3** rows separately documented; audit before/after counts preserved.
- Full 35-row table (Method | Existing status | Evidence reference | Limitation | Reconciliation result) in `B3_RECONCILIATION.md`; hashes in `B3_RECONCILIATION.csv`. `verified_with_limitations` is not promoted to full unconditional verification; partial/blocked remain unpromoted. Status: `TESTED` locally.

### B4 — OpenAPI validation

- Pinned schema `sources/schema.json` SHA-256 `d64f26dd79fa8c8cd3835bfba5640cf708b8565852dbdaea1c3a7f2098f1eccb`; OpenAPI `12-reports.yaml` SHA-256 `8af947e163cedb27eacc081d3c4a7186eb22f8415cf7cb8ce8d0e12c611be004`; validator `validate_schema.py` SHA-256 `60dc5b0b6721a38edaa683bef35afdb309beccf7ab8412b7186bb34924d6ba23`.
- 35/35 records valid in compatible environment Python 3.14.9 / jsonschema 4.26.0, `actual_jsonschema_executed=true`, exit 0; 3.12.12 missing dependency fails closed exit 2. Full command/versions/logs in `B4_SCHEMA_VALIDATION.md` and `B4_VALIDATION_SUMMARY.json`. Status: `TESTED` locally.

### B5 — permissions / Owner boundaries

- 35-row matrix reconciled against `B5_OWNER_PERMISSION_LEDGER.json`: no new Owner permissions; six exact authorizations preserved; paidStorage bounded lifecycle (3 recorded calls in historical KIR-70 evidence; no new live call in CORRECTIVE-03); `getV1AcceptanceReport` `BLOCKED_PENDING_PRECONDITION` (not called); `postV1BudgetDeposit` prohibited (`D-WB-A-08`) and not called; no credentials/tokens/passwords/raw bodies recorded.
- Full 7-column matrix in `B5_PERMISSION_MATRIX.md` / `.csv`. Status: `TESTED` locally.

## F. Held-out / Transfer

- **Historical held-out:** old report/log names `test_heldout_multiday_seven_daily_rows_complete_and_summed`, current adversarial source names `...partial_not_complete`; evidence chain inconsistent -> preserved as **BLOCKED / NOT VERIFIED**; historical files not rewritten.
- **New held-out:** sealed prediction `held_out/EXE001_CORRECTIVE03_HELDOUT_PREDICTION.json` written `2026-12-15T20:51:14Z` **before** test source creation; source SHA-256 `51157b52b868c25a32c91e16b40569d1e7e263d510baafce72fc80bce9a75cb9`; execution log `[SOURCE_LOG_NOT_PUBLISHED:test_wb_a_corrective03_heldout.log]` shows **4 passed**, exit 0; all four predictions matched (self-comparison, not independent grade). Status: `EXECUTED_SELF_REPORT_ONLY / INDEPENDENT_GRADE=PENDING`.
- **Transfer 001 `getV1WarehouseRemains`:** historical **FAIL** preserved (wrong `dateFrom`/`dateTo` and 8-day paidStorage-ledger assumptions); correction evidence documented, no rewrite.
- **Transfer 003 `getV1SupplierSales`:** historical **PARTIAL** preserved; corrected from pinned contract: no `dateTo`/`page`/`limit`, `flag` semantics with **80 000** cap, array/SalesItem, no currency, no basis to claim total from HTTP 200/row count.
- **New transfer retest:** `transfer/EXE001_CORRECTIVE03_TRANSFER_RETEST_PREDICTION.json`; test SHA-256 `4acec9d496e62cddd8a76f1e210eb9426d4c7a3a90eb165890092e9e16d73e8c`; SupplierSales correction assertions and unfamiliar `getV1SupplierOrders` contract assertions; run2 **2 passed**, exit 0; first-run assertion mismatch preserved. Skill state self-reported `EVIDENCED`, not `ACCEPTED`; `INTEGRATED`/`RUNTIME VERIFIED` not assigned. Details in `HELD_OUT_TRANSFER_RECONCILIATION.md`.

## G. KIR-67/68/69/70

Full task matrix and all frozen criteria from `SOURCE_TO_EVIDENCE_MATRIX.csv` are in `KIR67_68_69_70_ACCEPTANCE_MATRIX.md` (statuses limited to the allowed set). Summary:
- **KIR-67 (capability closure):** frozen scope/35-operation boundary preserved; capability criteria locally covered by evidence (`TESTED`); Owner acceptance `PENDING`.
- **KIR-68 (certification standard):** 35 method records reconciled and schema-valid 35/35; evidence/provenance documented (`TESTED`); independent certification `PENDING`.
- **KIR-69 (supported path):** service-level entrypoint `run_finance_overview` tested through trusted lifecycle (`test_a1_23`); repository callsite search finds only service definition/internal branch, no production app/menu/UI caller (`[SOURCE_LOG_NOT_PUBLISHED:service_callsite_search.log]`); INTEGRATION-001 remains `NOT VERIFIED`/`NOT FOUND` for app/UI/runtime; no UI task created. Service-level entrypoint is the only supported path evidence; does not prove UI/runtime.
- **KIR-70 (final closure):** technical WB-A criteria locally implemented/tested/evidenced; final closure remains `PENDING` pending independent review and Owner decision. WB-A remains not closed / M0 not accepted.

## H. Git and files

- Repo `[LOCAL_PATH_REDACTED] working dir `[LOCAL_PATH_REDACTED] branch `[PRIVATE_BRANCH_REDACTED]`; HEAD `4c7fa3b8f8e44462ae0874af3bb379e72ebb210e`; worktrees 35.
- Dirty state: start `652` entries at `2026-12-15T20:44:17Z`; end `656` entries at `2026-12-15T20:53:56Z` (see `ENVIRONMENT_AND_GIT_STATE.txt`).
- Changed existing paths (7): `wizards/core/wb_finance.py`, `wizards/services/finance_overview.py`, `tests/test_wb_a_kir70_corrective02.py`, `tests/test_wb_a_kir70_corrective01.py`, `tests/test_wb_a_kir70_adversarial.py`, `tests/test_wb_a_close04.py`, `tests/test_wb_a_final_consolidation.py`.
- Added paths (4): `wizards/core/wb_finance_offline.py`, `tests/test_wb_a_kir70_corrective03.py`, `tests/test_wb_a_corrective03_heldout.py`, `tests/test_wb_a_corrective03_transfer.py`.
- Exact before/after SHA-256 and package copies: `CHANGED_FILES.csv`; diffs: `patches/`.
- **No** Git stage, commit, push, merge, reset, clean, checkout, restore, prune; no deployment/runtime activation; no historical package modification; no files outside necessary scope changed; unrelated existing dirty work preserved.

## I. Evidence package

- Path: `[LOCAL_PATH_REDACTED]
- Payload files tracked by manifest: **92** (plus excluded verifier outputs `MANIFEST.sha256`, `MANIFEST_PIN.txt`, `VERIFY_RESULTS.json`, `PACKAGE_INTEGRITY.csv`, `[SOURCE_LOG_NOT_PUBLISHED:verify_package.log]`, `[SOURCE_LOG_NOT_PUBLISHED:secret_scan.log]`, `[SOURCE_LOG_NOT_PUBLISHED:manifest_check.log]`; `PACKAGE_INTEGRITY.csv` lists every file).
- Composition: required reports/CSV/state files (section 12 list), `A1_FIX.md`, `A2_FIX.md`, B3/B4/B5 reports+CSV, held-out/transfer sealed prediction/source/log copies, `before_code/` (11 start snapshots), `final_files/` (11 final copies), `patches/` (7 unified diffs), logs, `build_manifest.py`, `verify_package.py`, `REVIEW_REQUEST.md`.
- `MANIFEST.sha256` covers all payload files; `MANIFEST_PIN.txt` is SHA-256 of `MANIFEST.sha256` (value intentionally referenced via file rather than hard-coded inside a manifest-covered report to avoid self-referential hash instability). Final verification result is in `VERIFY_RESULTS.json` (produced by `verify_package.py`; expected `PASS`, exit 0; `terminal_result=READY_FOR_FINAL_INDEPENDENT_REVIEW`) and `[SOURCE_LOG_NOT_PUBLISHED:verify_package.log]`; `PACKAGE_INTEGRITY.csv` maps every file/hash/manifest membership/result.
- **PKG-001 resolution:** the two files in `WB-A-FINANCE-KIR70-CORRECTIVE-02-2026-12-15/a1-followup-prechange/` are historical backups (`wb_finance.py` SHA `88360cd6...`, test SHA `a0395e81...`). They were **not** included silently in this package and historical package was not modified; new package excludes them as historical backups, records their hashes in `[SOURCE_LOG_NOT_PUBLISHED:historical_package_integrity_check.log]`, and documents the exclusion here / in `FINDINGS_DISPOSITION.csv`.
- Source-to-evidence mapping: `SOURCE_TO_EVIDENCE.csv`; findings disposition: `FINDINGS_DISPOSITION.csv`.

## J. Residual limitations (not hidden)

- **Independent review:** `PENDING`; not executed by implementer; Agency Router tool interface is present in the session, but no authorized independent reviewer with filesystem/terminal/pytest access was invoked in this task; do not treat this report as review. Stage 6 remains the next external gate.
- **Owner acceptance / WB-A/M0 closure:** `PENDING`; technical readiness is not Owner acceptance.
- **External/live activity:** no live WB API calls in CORRECTIVE-03; keep prior `WB_A_FINANCE_BLOCKED_EXTERNAL` / external conditions as applicable; raw body for historical paidStorage evidence not available for independent rehash.
- **`getV1AcceptanceReport`:** `BLOCKED` pending precondition (not called); **`postV1BudgetDeposit`:** `NOT AUTHORIZED` / prohibited (`D-WB-A-08`), not called.
- **Production caller / UI / runtime:** `NOT VERIFIED`; application/menu/UI caller for `run_finance_overview` `NOT FOUND`; service-level entrypoint is tested, no UI task created; INTEGRATION-001 remains `NOT VERIFIED`.
- **B4 environment:** compatible Python 3.14.9 with jsonschema 4.26.0; main Python 3.12.12 lacks jsonschema and fails closed (exit 2); no package installed.
- **Threat model:** A1 closes ordinary public DI bypass and enforces production/test trust separation; no remote attestation and no protection against arbitrary malicious same-process code/memory/module mutation; process isolation would be a separate architectural boundary.
- **Historical held-out conflict:** preserved as `BLOCKED / NOT VERIFIED`; new held-out chain is separate and self-report only; transfer 001 FAIL/003 PARTIAL preserved; no self-awarded `VERIFIED`/`ACCEPTED`.
- **Pre-existing unrelated test environment issues:** `tests/test_finance_audit.py` collection error `RuntimeError: JWT_SECRET не задан`; `regression_finite.log` 2 failed + 5 errors `sqlalchemy.exc.IllegalStateChangeError`; outside `tests/test_wb_a_*.py` and not repaired in this narrow scope.
- **B3 limitations:** reconciliation is of existing evidence, not new live verification; `verified_with_limitations` remains limited; `partially_verified`/`blocked_with_root_cause` not promoted.
- **PKG-001:** historical unmanifested backup files remain in frozen CORRECTIVE-02 package; not altered; explicitly excluded/documented in this new package.

## K. Next step

`READY FOR FINAL INDEPENDENT REVIEW` — hand this package and `REVIEW_REQUEST.md` to one independent authorized reviewer with real filesystem/terminal/pytest access (offline-first, no new live calls, no credentials, no historical edits). Only after actual independent PASS and separate Owner decision may WB-A/M0 closure be discussed. Do not ask the Owner to repeat engineering actions already completed here.
