# Targeted test results — CORRECTIVE-03

**Environment (pytest):** Python 3.12.12 (`[LOCAL_PATH_REDACTED] pytest 9.1.1, PyYAML 6.0.3; working directory `[LOCAL_PATH_REDACTED] `PYTHONDONTWRITEBYTECODE=1`, `PYTHONPATH='[LOCAL_PATH_REDACTED]'`; `-p no:cacheprovider`. Synthetic/offline tests only; no live WB call.

| Run | Exact command (after env prefix) | Result | Exit | Log |
|---|---|---|---|---|
| A1/A2 targeted | `python -B -m pytest tests/test_wb_a_kir70_corrective03.py -q --tb=short -p no:cacheprovider` | **37 passed**, 1 warning | 0 | `[SOURCE_LOG_NOT_PUBLISHED:test_wb_a_kir70_corrective03.log]` |
| CORRECTIVE-02 regression | `... tests/test_wb_a_kir70_corrective02.py ...` | **19 passed**, 1 warning | 0 | `[SOURCE_LOG_NOT_PUBLISHED:test_wb_a_kir70_corrective02.log]` |
| Sealed held-out | `... tests/test_wb_a_corrective03_heldout.py ...` | **4 passed**, 1 warning | 0 | `[SOURCE_LOG_NOT_PUBLISHED:test_wb_a_corrective03_heldout.log]` |
| Transfer correction retest (run 2) | `... tests/test_wb_a_corrective03_transfer.py ...` | **2 passed**, 1 warning | 0 | `[SOURCE_LOG_NOT_PUBLISHED:test_wb_a_corrective03_transfer.log]` |
| Transfer correction retest (first run, preserved) | same test source before assertion correction | **2 failed** (wrong literal `lastChangeDate` assertion in test, not product defect) | 1 | `[SOURCE_LOG_NOT_PUBLISHED:transfer_retest_corrective03_first_run.log]` |
| B4 schema validation (compatible env) | `python.exe -B validate_schema.py` in historical consolidation dir with Python 3.14.9 / jsonschema 4.26.0 | **35/35 valid**, `actual_jsonschema_executed=true` | 0 | `[SOURCE_LOG_NOT_PUBLISHED:b4_schema_validation_stdout.log]`, `..._stderr.log`, `..._exit_code.txt` |
| B4 missing-dependency fail-closed | same script with Python 3.12.12 (no jsonschema) | FAIL `jsonschema_not_installed`, no false PASS | 2 | `[SOURCE_LOG_NOT_PUBLISHED:b4_missing_dependency_stdout.log]`, `..._exit_code.txt` |

The warning in all pytest runs is the unrelated pre-existing FastAPI/opentelemetry `DeprecationWarning` (`opentelemetry._logs` deprecated), not a WB-A failure. No test was skipped. Full regression is in `REGRESSION_RESULTS.md`.

Held-out and transfer prediction/result reconciliation is in `HELD_OUT_TRANSFER_RECONCILIATION.md`. Self-report only: `TESTED`; independent grade remains `PENDING`.
