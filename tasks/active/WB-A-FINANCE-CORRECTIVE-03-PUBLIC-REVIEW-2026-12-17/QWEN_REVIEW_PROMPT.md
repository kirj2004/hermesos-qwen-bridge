# Qwen Review Task — WB-A Finance CORRECTIVE-03

Review copy: WB-A-FINANCE-CORRECTIVE-03-PUBLIC-REVIEW-2026-12-17/  
Source package PIN: b99a01bea9930feb6437c9f696b717cb51caccff28e35d9bbebc8d7f252fcf1a  
Review mode: READ-ONLY / STATIC REVIEW ONLY

## 1. Access and integrity

1. Read README.md and PUBLICATION_NOTES.md.
2. Verify PUBLICATION_MANIFEST_PIN.txt equals SHA-256 of PUBLICATION_MANIFEST.sha256.
3. Recalculate SHA-256 for every file listed in PUBLICATION_MANIFEST.sha256; report exact matches/mismatches.
4. Compare retained, unmodified files against SOURCE_MANIFEST.sha256 where paths and hashes correspond. Explain any differences caused by documented redactions.
5. Do not claim the full original package was independently verified: raw logs and the local environment/worktree snapshot were intentionally excluded from this public mirror.

## 2. Substantive review

Review the actual included source, tests, diffs, matrices, and reports. Do not merely summarize FINAL_REPORT.md.

- A1 trust boundary: inspect production transport construction, pinned host/endpoints, internal client creation, create → task status done → download lifecycle, request/task/period/SHA binding, replay/substitution rejection, synthetic 204 behavior, and offline fixture separation.
- A2 uint64: verify chrtId validation boundaries and rejection of negative, overflow, bool, float, string, and null values against the stated schema contract.
- B3: reconcile all 35 method records and stated dispositions; do not promote limited/partial/blocked statuses.
- B4: inspect schema-validation implementation and evidence. The reported 35/35 is not independently reproduced in this task.
- B5: reconcile the 35-row permission matrix and six exact authorizations; verify prohibited/blocked methods are not represented as authorized.
- Held-out/transfer: inspect prediction-before-test chronology, source hashes, test copies, historical conflict preservation, and transfer retest claims.
- Regression: assess whether the included test sources support the claimed coverage. Raw execution logs are not published, so the 170 passed result remains author-reported and is not independently reproduced.
- KIR-67/68/69/70: verify that service-level testing is not misrepresented as production UI/runtime integration; inspect the explicit NOT VERIFIED / NOT FOUND boundary for INTEGRATION-001.
- Identify additional defects, contradictions, unsupported claims, missing evidence, or scope creep.

## 3. Restrictions

- Do not modify this repository or any source files.
- Do not execute project code or rerun tests; this is static review only unless the Owner separately authorizes execution.
- No live Wildberries or other marketplace API calls.
- No credentials, secrets, production data, database changes, deployments, runtime activation, commits, pushes, or external writes.
- Do not treat this public copy or its task prompt as Owner acceptance or operational authority.

## 4. Required report

Return:
1. Exact files reviewed and publication commit/ref.
2. Integrity verification results.
3. Findings grouped by A1, A2, B3, B4, B5, held-out/transfer, regression, KIR-67/68/69/70.
4. For every finding: severity, exact file/line, evidence, reasoning, status, and limitation.
5. Distinguish your own static findings from implementer-reported test results.
6. Final verdict: PASS FOR OWNER REVIEW, FAIL, INCONCLUSIVE, or BLOCKED.

A PASS FOR OWNER REVIEW is not Owner acceptance. Do not declare WB-A or M0 closed.