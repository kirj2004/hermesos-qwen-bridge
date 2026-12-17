# B4 — pinned OpenAPI/method-record schema validation reproduction

**Result:** 35/35 valid in the compatible existing validator environment; exit code 0. The main Python 3.12.12 environment fails closed when `jsonschema` is absent (exit code 2), with no false PASS.

## Identity

- Validator script: `WB-A-FINANCE-FINAL-CONSOLIDATION-2026-12-15/validate_schema.py` SHA-256 `60dc5b0b6721a38edaa683bef35afdb309beccf7ab8412b7186bb34924d6ba23`
- Schema: `sources/schema.json` SHA-256 `d64f26dd79fa8c8cd3835bfba5640cf708b8565852dbdaea1c3a7f2098f1eccb`
- Pinned OpenAPI YAML: `sources/wb_openapi_2026-12-15/12-reports.yaml` SHA-256 `8af947e163cedb27eacc081d3c4a7186eb22f8415cf7cb8ce8d0e12c611be004`
- Records glob: `methods/WB-M-*.json`; total `35`; valid `35`; invalid `0`; errors `[]`
- Per-record SHA-256 entries in result: `35`

## Reproduction — Python 3.14.9 / jsonschema 4.26.0

- Command: `[LOCAL_PATH_REDACTED] [LOCAL_PATH_REDACTED]
- Working directory: `[LOCAL_PATH_REDACTED]
- Interpreter: `3.14.9 (main, Oct 21 2026, 17:48:58) [MSC v.1944 64 bit (AMD64)]` / `[LOCAL_PATH_REDACTED]
- Platform: `Windows-11-10.0.26300-SP0`; jsonschema: `4.26.0`
- Validator: `jsonschema.Draft202012Validator`; actual_jsonschema_executed=`True`; result=`PASS`; exit_code=`0`
- Saved in this package: `[SOURCE_LOG_NOT_PUBLISHED:b4_schema_validation_stdout.log]`, `[SOURCE_LOG_NOT_PUBLISHED:b4_schema_validation_stderr.log]`, `[SOURCE_LOG_NOT_PUBLISHED:b4_schema_validation_exit_code.txt]`.

## Fail-closed check — Python 3.12.12 without jsonschema

- Command executed the same `validate_schema.py` with the pytest venv Python 3.12.12; result: `{"result": "FAIL", "error": "jsonschema_not_installed", "detail": "No module named 'jsonschema'", "actual_jsonschema_executed": false, "exit_code": 2}`; saved exit code: `2`.
- No package was installed or changed; the verifier did not fall back to permissive validation.

B4 is reproducible in the compatible environment; the missing optional dependency in the other environment is documented and remains fail-closed. No live API calls or historical package modifications were made.
