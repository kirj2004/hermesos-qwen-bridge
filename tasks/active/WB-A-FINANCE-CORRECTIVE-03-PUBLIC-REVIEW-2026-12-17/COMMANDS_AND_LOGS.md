# Commands and logs — CORRECTIVE-03

All pytest commands ran from `[LOCAL_PATH_REDACTED] with `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH='[LOCAL_PATH_REDACTED]'` and pytest venv `[LOCAL_PATH_REDACTED] (Python 3.12.12, pytest 9.1.1, PyYAML 6.0.3), `-B -m pytest ... -q --tb=short -p no:cacheprovider`.

| Step | Command | Result | Log |
|---|---|---|---|
| A1/A2 targeted | `python -B -m pytest tests/test_wb_a_kir70_corrective03.py -q --tb=short -p no:cacheprovider` | 37 passed, RC 0 | `[SOURCE_LOG_NOT_PUBLISHED:test_wb_a_kir70_corrective03.log]` |
| C02 regression | `... tests/test_wb_a_kir70_corrective02.py ...` | 19 passed, RC 0 | `[SOURCE_LOG_NOT_PUBLISHED:test_wb_a_kir70_corrective02.log]` |
| Held-out | `... tests/test_wb_a_corrective03_heldout.py ...` | 4 passed, RC 0 | `[SOURCE_LOG_NOT_PUBLISHED:test_wb_a_corrective03_heldout.log]` |
| Transfer retest | `... tests/test_wb_a_corrective03_transfer.py ...` | run2 2 passed RC 0; first run 2 failed RC 1 (test assertion error preserved) | `[SOURCE_LOG_NOT_PUBLISHED:test_wb_a_corrective03_transfer.log]`; `[SOURCE_LOG_NOT_PUBLISHED:transfer_retest_corrective03_first_run.log]`; `[SOURCE_LOG_NOT_PUBLISHED:transfer_retest_corrective03_run2.log]` |
| Full WB-A | `... tests/test_wb_a_*.py ...` | 170 passed, RC 0 | `[SOURCE_LOG_NOT_PUBLISHED:wb_a_full_regression.log]`; `[SOURCE_LOG_NOT_PUBLISHED:wb_a_full_regression_exit_code.txt]` |
| B4 validation | `[LOCAL_PATH_REDACTED] -B validate_schema.py` in `.../WB-A-FINANCE-FINAL-CONSOLIDATION-2026-12-15` | 35/35 valid, RC 0 | `[SOURCE_LOG_NOT_PUBLISHED:b4_schema_validation_stdout.log]`; `..._stderr.log`; `..._exit_code.txt` |
| B4 fail-closed | `.../scratch/kir66/venv312/Scripts/python.exe -B validate_schema.py` same cwd | FAIL jsonschema_not_installed, RC 2 | `[SOURCE_LOG_NOT_PUBLISHED:b4_missing_dependency_stdout.log]`; `..._stderr.log`; `..._exit_code.txt` |
| Callsite search | `grep -R "run_finance_overview\|paid_storage_task_id\|paid_storage_transport\|paid_storage_period" -n --include='*.py' wizards tools crm_app` | service definition/internal only; no app caller | `[SOURCE_LOG_NOT_PUBLISHED:service_callsite_search.log]` |
| Historical integrity | Python SHA-256 verifier over historical manifests | 12/12, 41/41, 51/51, 5/5, 87/87 all ok; PIN files match | `[SOURCE_LOG_NOT_PUBLISHED:historical_package_integrity_check.log]` |
| New package verify | `python verify_package.py` | see `VERIFY_RESULTS.json`, `[SOURCE_LOG_NOT_PUBLISHED:verify_package.log]` | `[SOURCE_LOG_NOT_PUBLISHED:verify_package.log]` |
| Secret scan | `python verify_package.py` integrated scan | see `[SOURCE_LOG_NOT_PUBLISHED:secret_scan.log]` | `[SOURCE_LOG_NOT_PUBLISHED:secret_scan.log]` |

B4 environment details and exact command string are also in `B4_SCHEMA_VALIDATION.md` and `B4_VALIDATION_SUMMARY.json`. No live WB API call, credential read/copy, financial operation, commit/push/merge or historical package modification occurred.
