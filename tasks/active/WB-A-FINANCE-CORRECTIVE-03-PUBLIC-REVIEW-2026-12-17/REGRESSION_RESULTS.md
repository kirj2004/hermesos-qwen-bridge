# WB-A full regression results

- **Command:** `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH='[LOCAL_PATH_REDACTED]' [LOCAL_PATH_REDACTED] -B -m pytest tests/test_wb_a_*.py -q --tb=short -p no:cacheprovider`
- **Working directory:** `[LOCAL_PATH_REDACTED]
- **Python:** 3.12.12; pytest 9.1.1; PyYAML 6.0.3.
- **Test files included:** 12 (`tests/test_wb_a_close04.py`, `test_wb_a_corrective03_heldout.py`, `test_wb_a_corrective03_transfer.py`, `test_wb_a_e2e_finance.py`, `test_wb_a_engineering.py`, `test_wb_a_final_closure.py`, `test_wb_a_final_consolidation.py`, `test_wb_a_kir70_adversarial.py`, `test_wb_a_kir70_corrective01.py`, `test_wb_a_kir70_corrective02.py`, `test_wb_a_kir70_corrective03.py`, `test_wb_a_tariff_api_contract.py`).
- **Result:** **170 passed, 0 failed, 0 skipped, 1 warning**; **exit code 0** (`[SOURCE_LOG_NOT_PUBLISHED:wb_a_full_regression_exit_code.txt]`); log `[SOURCE_LOG_NOT_PUBLISHED:wb_a_full_regression.log]` SHA-256 `59685aeff1ebf3df0d48b78b96a6aa1a296cbb9c8de37d7ef6faf94c1d3255f4`.
- **Warning:** pre-existing FastAPI/opentelemetry `DeprecationWarning` (`opentelemetry._logs` deprecated), unrelated to WB-A.
- **Historical context:** independent review previously recorded `127 passed`; this run is on the corrected final file version and yields 170 passed because 37 CORRECTIVE-03 A1/A2 tests, 4 new held-out tests and 2 new transfer tests were added (plus corrective-sequence changes). Historical result was not treated as automatic PASS.
- **Other suites:** pre-existing unrelated environment failures noted earlier (`tests/test_finance_audit.py` collection error `RuntimeError: JWT_SECRET не задан`; `regression_finite.log` 2 failed + 5 errors with `sqlalchemy.exc.IllegalStateChangeError`) were not modified in this narrow WB-A corrective scope; they are not part of `tests/test_wb_a_*.py`.
