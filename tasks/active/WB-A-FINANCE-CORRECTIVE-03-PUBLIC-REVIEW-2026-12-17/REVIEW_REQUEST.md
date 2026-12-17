# Final independent review request — WB-A CORRECTIVE-03 (stage 6)

**Package:** `[LOCAL_PATH_REDACTED]
**Repo / working dir:** `[LOCAL_PATH_REDACTED] / `[LOCAL_PATH_REDACTED]
**Baseline review:** `WB-A-KIR70-INDEPENDENT-REVIEW-2026-12-15` (FAIL; PIN `41d3dd65526e2830be67ae8eba34b3868a1cddb3a9c1e42d03ffac7392b4653f`)
**Mode:** independent review; offline-first; read-only external; no new live API calls; no credentials/secrets; no historical package modification; no self-review by implementer.

## Reviewer access required
Real filesystem, terminal, and pytest access. Re-run commands rather than trusting implementer summaries. Use `HANDOFF_EXE001.md` and `FINAL_REPORT.md` as orientation, not as acceptance.

## Review focus (exactly the CORRECTIVE-03 stage 6 areas)
1. **A1:** verify production trust-boundary bypass is actually closed in source and adversarial tests: no caller `client_factory`/`base_url`; pinned host/endpoints; lifecycle create->status done->download binding; task/period/SHA substitution/replay rejection; synthetic 204 never `empty_complete`; offline trust separation; threat-model statement accurate. Files: `wizards/core/wb_finance.py`, `wizards/services/finance_overview.py`, `wizards/core/wb_finance_offline.py`, `tests/test_wb_a_kir70_corrective03.py`, `A1_FIX.md`.
2. **A2:** verify uint64 contract for `chrtId` against pinned schema (`12-reports.yaml` SHA-256 `8af947e163cedb27eacc081d3c4a7186eb22f8415cf7cb8ce8d0e12c611be004`): boundaries, negative, overflow, bool, float, string, None, neighbor fields. Files: `A2_FIX.md`, tests a2_*.
3. **B3:** independently reconcile the 35 existing method records against `B3_STATUS_DIFF.csv` and evidence references; confirm 9 empty-2xx reclassifications, 20/13/2 dispositions, no duplicate/lost methods, limitations not promoted. Files: `B3_RECONCILIATION.md`/`.csv`.
4. **B4:** reproduce 35/35 schema validation in compatible environment, verify schema/records identity and fail-closed behavior without `jsonschema`; do not install packages. Files: `B4_SCHEMA_VALIDATION.md`, `[SOURCE_LOG_NOT_PUBLISHED:b4_]*`.
5. **B5:** verify 35-row permission matrix against `B5_OWNER_PERMISSION_LEDGER.json`: no new permission/scope expansion; six exact; paidStorage bounded 3; `getV1AcceptanceReport` blocked precondition; `postV1BudgetDeposit` prohibited/not called; no secret/raw body. Files: `B5_PERMISSION_MATRIX.md`/`.csv`.
6. **Held-out/transfer:** verify old conflict is preserved (not rewritten); verify new sealed prediction precedes source, hash matches test copy, log matches source, run result self-report not independently accepted; verify transfer 001 FAIL/003 PARTIAL preserved and new correction/retest evidence (including unfamiliar SupplierOrders). Files: `HELD_OUT_TRANSFER_RECONCILIATION.md`, `held_out/`, `transfer/`, logs.
7. **Regression:** re-run `tests/test_wb_a_*.py` on the final source version and verify 170 passed/0 failed/0 skipped or report discrepancies. Files: `REGRESSION_RESULTS.md`, `[SOURCE_LOG_NOT_PUBLISHED:wb_a_full_regression.log]`.
8. **KIR-67/68/69/70:** verify against frozen acceptance criteria matrix and `SOURCE_TO_EVIDENCE_MATRIX.csv`; exercise KIR-69 service-level entrypoint; verify no production caller/UI/runtime claim is made without evidence. Files: `KIR67_68_69_70_ACCEPTANCE_MATRIX.md`, `[SOURCE_LOG_NOT_PUBLISHED:service_callsite_search.log]`.
9. **Evidence package:** verify `MANIFEST.sha256`, `MANIFEST_PIN.txt`, `VERIFY_RESULTS.json`, `PACKAGE_INTEGRITY.csv`, changed-file before/after hashes, secret scan, no historical package edits, no Git stage/commit/push/merge. Keep package immutable after review.

## Must not do
Do not make new live WB API calls; do not read/copy credentials/tokens/passwords; do not call `postV1BudgetDeposit` or any write/financial operation; do not modify historical packages or frozen scope; do not create Linear issues; do not commit/push/merge/deploy; do not self-grade or accept implementer claims without running checks.

## Expected output
Independent findings by area with PASS/FAIL, exact evidence (path/line/hash/command/exit code), limitations, and final independent verdict on whether the package is ready for Owner Review. If any A1/A2 bypass remains, report FAIL with reproduction; do not approve readiness.
