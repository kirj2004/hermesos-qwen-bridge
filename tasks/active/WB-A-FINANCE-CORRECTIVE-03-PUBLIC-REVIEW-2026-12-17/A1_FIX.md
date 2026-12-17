# A1 — critical trust-boundary bypass fix

**Status:** `IMPLEMENTED` + `TESTED` locally (37 targeted tests pass; 170 full WB-A regression tests pass). Independent review is **PENDING**; this is not self-awarded `VERIFIED`.

## Cause

`PaidStorageDownloadTransport.__init__` accepted caller-controlled `client_factory` and `base_url`. A caller could inject a fake HTTP client returning a synthetic HTTP 204 and obtain a `StorageResponseReceipt` that `build_storage_traversal_from_receipt()` treated as trusted, producing `terminal_transport_provenance_verified=true`, `completeness_state=empty_complete`, `traversal_complete=true`, `storage_total=0`.

Removing the module-level `_issue_storage_receipt` helper alone did not close the bypass: the public transport constructor still let ordinary callers replace the HTTP client/URL and mint a production-looking receipt through `fetch_download()`. The trust boundary must not be reachable through public dependency injection.

## Patch

- **`wizards/core/wb_finance.py`** (SHA-256 before `3a01070f5043cadfc0d26ddfee594138519b988550da6a7b036939778fe1f8af` -> after `a408c8ef42d04bb444b926e351fe5a9ac5784741d3de642b5db11b4155433f52`)
  - Production constructor is `PaidStorageDownloadTransport(token, *, timeout=...)`: no `client_factory`, no `base_url`. Production HTTP client is created internally with `follow_redirects=False`.
  - Pinned production base `https://seller-analytics-api.wildberries.ru` and only the three fixed paid-storage endpoints (create/status/download) are accepted by `_http_get`; host and response URL host are checked; redirect refusal and response-URL mismatch fail closed.
  - Process-registry lifecycle binding: `create_task(period_start, period_end)` obtains and validates a task ID, registers the lifecycle; `get_task_status()` / `wait_for_task_done()` require the registered lifecycle/task/period and status `done`; `download_task()` accepts only the registered lifecycle after observed `done`; the receipt records lifecycle ID, task ID, period, create/status response SHA-256 and actual download response SHA-256/length.
  - Receipt issuance is private to the production transport after the observed lifecycle; `fetch_download()` is not a public receipt-minting path and raises `PaidStorageTransportError("storage_download_requires_lifecycle")`.
  - `_verify_storage_receipt()` verifies type, process registry, production `trust_state`, request context, create/status SHA, lifecycle registry binding (transport/task/period/create/status SHA), SHA-256 over actual response bytes, host/redirect evidence; mismatches fail closed to `unavailable`/`partial` with no false completeness.
  - `empty_complete` / `storage_total=0` / `traversal_complete=true` / `terminal_transport_provenance_verified=true` require a valid production lifecycle receipt (204 path included); synthetic 204 or offline fixture can never reach them.
  - Offline fixture branch explicitly returns non-complete states; `storage_validation` populates `terminal_response_sha256` only for verified production production-trust receipts.
  - `UINT64_MAX` and `_storage_api_uint64` added for A2 (see `A2_FIX.md`).
- **`wizards/services/finance_overview.py`** (SHA-256 before `1ecb9fef3188f93a6975823c978aea15311afb50e12276d825424972e1dc9ac5` -> after `78cedc2bcd705a51542487fb319b003ead5e74f17f535da7647331aa8c726148`)
  - `PaidStorageDownloadTransport` wrapper now accepts only `(token, *, timeout=60.0)`; empty token raises `CredentialProviderError("empty_paid_storage_token")`; no client/URL injection.
  - `run_finance_overview()` supports only the trusted lifecycle/transport path, rejects simultaneous `storage_traversal` + lifecycle parameters, validates trust state (`production_http` / `offline_fixture`), and has bounded polling (`paid_storage_max_polls=10`).
- **`wizards/core/wb_finance_offline.py`** (new, SHA-256 `6dd442d7904b46c56832819b15e687ea2072f0dff8b8d45aa349bb87e641e357`)
  - Separated offline/test fixture module: `OfflineStorageResponseReceipt`, `offline_receipt()`, `OfflinePaidStorageLifecycleTransport`; `trust_state="offline_fixture"`; not imported by production graph; cannot enter production registries and never sets production provenance or `empty_complete`.
- **Tests** (new `tests/test_wb_a_kir70_corrective03.py` SHA-256 `c8abddd6c5571aa7b0be189ec689b867fc1d1e7d03fa5542135891eeec96e3a1`; new held-out `tests/test_wb_a_corrective03_heldout.py` SHA-256 `51157b52b868c25a32c91e16b40569d1e7e263d510baafce72fc80bce9a75cb9`; migrated legacy tests listed in `CHANGED_FILES.csv`).

## Why this closes the bypass

The only way to obtain a production-trusted receipt is to call the real production transport, which constructs its own pinned HTTP client and records an observed create -> status(done) -> download lifecycle in process-private registries. An ordinary caller can construct `StorageResponseReceipt(...)` or a fake/offline transport, but registry/trust-state/lifecycle verification rejects it; offline fixtures have a distinct trust state and cannot reach `empty_complete`, `storage_total=0` or verified production provenance. Task IDs, periods and response hashes are bound to the registered lifecycle and cannot be substituted or replayed against another task/period.

## Threat-model limits (stated honestly)

This closes the ordinary public dependency-injection bypass and enforces the production/test boundary in normal Python execution. It is **not** cryptographic remote attestation and does not claim protection from arbitrary malicious code already running in the same Python process with the ability to mutate modules, memory or process registries; stronger isolation requires a separate process/architecture boundary (not added here and not required to close the public bypass). The real network was not called (offline-first); the production happy path is exercised through an offline monkeypatched HTTP harness.

## Mandatory A1 test mapping (23 tests in `tests/test_wb_a_kir70_corrective03.py`)

| Required adversarial case | Test(s) |
|---|---|
| caller cannot pass client_factory | `test_a1_01_caller_cannot_pass_client_factory_to_production_transport` |
| caller cannot pass arbitrary base_url | `test_a1_02_caller_cannot_pass_arbitrary_base_url` |
| third-party host/endpoint rejected | `test_a1_03_production_transport_rejects_non_pinned_endpoint_url`, `test_a1_18_response_url_host_mismatch_and_redirect_are_refused` |
| fake client cannot mint production receipt | `test_a1_04_fake_client_offline_fixture_cannot_produce_production_trust` |
| synthetic 204 not empty_complete | `test_a1_05_synthetic_204_from_fake_client_is_never_empty_complete` |
| receipt without create lifecycle rejected | `test_a1_06_forged_receipt_without_create_lifecycle_is_rejected`, `test_a1_17_manual_lifecycle_handle_cannot_bypass_registry` |
| different task ID rejected | `test_a1_07_receipt_with_different_task_id_is_rejected` |
| substituted period rejected | `test_a1_08_receipt_with_substituted_period_is_rejected` |
| done from another task does not confirm | `test_a1_09_status_done_for_another_task_does_not_confirm_download` |
| download before done rejected | `test_a1_10_download_before_confirmed_done_creates_no_terminal_receipt` |
| receipt replay to another task/period rejected | `test_a1_11_receipt_cannot_be_replayed_for_another_task_or_period` |
| invalid HTTP response not success | `test_a1_12_invalid_http_responses_never_create_successful_confirmation`, `test_a1_19_204_nonempty_body_is_rejected` |
| timeout/transport errors not completed traversal | `test_a1_13_timeout_and_transport_errors_never_produce_completed_traversal` |
| test transport still supports test scenarios | `test_a1_14_offline_test_transport_still_tests_valid_scenarios` |
| production happy path offline harness | `test_a1_15_production_happy_path_offline_http_harness` |
| additional (beyond minimum 15, total 23) | `test_a1_16` (trusted 204 only via lifecycle), `test_a1_17`, `test_a1_18`, `test_a1_19`, `test_a1_20` (status change after done blocks download), `test_a1_21` (receipt SHA tamper), `test_a1_22` (invalid period/task inputs), `test_a1_23` (service supported path) |

Targeted log: `[SOURCE_LOG_NOT_PUBLISHED:test_wb_a_kir70_corrective03.log]` (37 passed, RC=0). Held-out log: `[SOURCE_LOG_NOT_PUBLISHED:test_wb_a_corrective03_heldout.log]` (4 passed, RC=0).
