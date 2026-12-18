# WB-A CORRECTIVE-03 — baseline and limits

**Package date:** 2026-12-15  
**Task:** KIR-70 (related KIR-67/68/69)  
**Base/HEAD:** `4c7fa3b8f8e44462ae0874af3bb379e72ebb210e`  
**Package PIN:** `b99a01bea9930feb6437c9f696b717cb51caccff28e35d9bbebc8d7f252fcf1a`  
**Status:** READY FOR FINAL INDEPENDENT REVIEW; not Owner Accepted; WB-A/M0 not closed.

## Reported technical results

- A1: paidStorage production transport removed public client_factory/base_url injection; pinned host/endpoints; process-registry create → status done → download lifecycle; receipt bound to task/period/response SHA; synthetic/offline 204 fails closed.
- A2: exact integer uint64 validation for chrtId; rejects bool, negative, overflow, float, string and null.
- B3: 35 records reconciled; 20 verified_with_limitations, 13 partially_verified, 2 blocked_with_root_cause. These are not promoted to full verification.
- B4: 35/35 schema-valid in compatible Python 3.14.9/jsonschema 4.26.0 environment; missing dependency in Python 3.12.12 failed closed.
- B5: 35-row permission matrix; no new owner permissions; getV1AcceptanceReport blocked pending precondition; postV1BudgetDeposit prohibited/not called.
- Regression reported: 170 passed, 0 failed, 0 skipped, exit 0.
- Manifest payload: 92 entries. Qwen's earlier static review: PASS FOR OWNER REVIEW.

## Limitations

- Independent review was pending in the implementer report. Qwen's static review is not an independent human review.
- Owner Acceptance is pending.
- No production UI/application caller was found for run_finance_overview; runtime integration NOT VERIFIED.
- No live WB calls in CORRECTIVE-03; production credentials/runtime not exercised.
- Historical held-out chain had a conflict and remained BLOCKED / NOT VERIFIED; new held-out chain was self-report only.
- B3 is reconciliation of existing evidence, not new live verification.
- B4 is environment-dependent; missing dependency fails closed.
- Same-process malicious memory/module mutation and remote attestation are outside the stated A1 threat model.

Do not rerun the 170 tests or repeat B3/B4/B5. Use existing evidence and focus on architectural reconciliation. The detailed package was not recopied wholesale; REVIEW-01 already contains selected code/tests and Qwen's prior report reviewed this baseline.
