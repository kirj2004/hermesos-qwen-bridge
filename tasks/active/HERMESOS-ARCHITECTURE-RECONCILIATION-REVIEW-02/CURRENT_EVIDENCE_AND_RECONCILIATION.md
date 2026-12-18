# Current evidence and reconciliation context

**As of:** 2026-12-18  
**Task:** REVIEW-02  
**Authority:** Owner-approved product baseline remains the source of scope. This note is a curated evidence index, not a new canonical specification.

## 1. Controlling product baseline

The following nine documents are already published in REVIEW-01 and must be read directly:
- Owner Decisions, Roadmap M0–M8, Capability Matrix A–R, Implementation Plan;
- G2 Ozon/Yandex specification;
- Agentic Ledger specification;
- Unit Economics Architecture;
- Finance Audit specification;
- Ozon/Yandex Finance specification.

Owner-approved baseline commit: `4b72fdb04d50d47184f27787bfb700a419252253`.

Free/Basic scope: three marketplaces (Wildberries, Ozon, Yandex Market); Free 1 shop/workspace, 10 SKU, 10 AI calls/workspace/month, no marketplace write actions; Basic up to 3 shops, 100 SKU, RUB 2,900/month, 100 AI calls/workspace/month, no marketplace write actions initially. M0–M8 and A–R are the accepted scope; do not replace them with REVIEW-01's proposed S0–S8.

Current owner/project status:
- M0 OPEN / NOT ACCEPTED.
- M1 NOT STARTED.
- Free/Basic readiness NOT ASSESSED.
- WB Finance Block A OPEN / NOT OWNER ACCEPTED.
- WB Block B NOT STARTED. Existing order: WB-A Finance → Owner review → WB-B → Owner review → later blocks. Do not recommend bypassing this gate.

## 2. Previous Qwen review chronology

The previous Qwen Architecture Foundation report (dated 2026-12-18) was based on a limited earlier snapshot and said that M0–M8, owner decisions and product specifications were NOT FOUND in the accessible package. This was an access gap at that time. The owner-approved docs are now published in REVIEW-01. Do not repeat the old NOT FOUND claim.

The previous report's G-01..G-12 and proposed ADRs are summarized in `PRIOR_QWEN_REVIEW_SUMMARY.md`. All ADRs and S0–S8 were proposals only, not owner decisions.

## 3. WB-A CORRECTIVE-03 baseline

CORRECTIVE-03 is the frozen WB-A technical baseline:
- package: `WB-A-FINANCE-CORRECTIVE-03-FINAL-2026-12-15`;
- source/base HEAD: `4c7fa3b8f8e44462ae0874af3bb379e72ebb210e`;
- package manifest: 92 payload entries; PIN `b99a01bea9930feb6437c9f696b717cb51caccff28e35d9bbebc8d7f252fcf1a`;
- reported WB-A regression: 170 passed, 0 failed, 0 skipped, exit 0;
- B3 35/35 reconciled: 20 verified_with_limitations, 13 partially_verified, 2 blocked_with_root_cause;
- B4 35/35 schema-valid in compatible Python/jsonschema environment;
- B5 35 permission rows; no new permissions; forbidden write operation remains prohibited.
- Qwen's earlier static review: PASS FOR OWNER REVIEW, not independent human review, not Owner Acceptance, not production readiness.
- Production UI/runtime integration was not found/verified. WB-A and M0 remain open.

Do not repeat the 170-test run. Treat this as reported historical evidence unless you can inspect the published logs in the prior review branch; no new test execution is requested.

## 4. WB-02 current candidate

WB-FINANCE-TRUST-BOUNDARY-02 is a later local candidate:
- worktree branch: `wb-finance-trust-boundary-02-2026-12-18`;
- base/HEAD: `4c7fa3b8f8e44462ae0874af3bb379e72ebb210e`;
- local dirty candidate, not committed to canonical `market-operations`;
- package manifest contains 32 entries; a read-only SHA-256 verification was previously repeated and returned 32/32 OK;
- focused test report: 153 passed, 2 warnings, 0 skipped/failed; build report: Next.js 14.2.35, compile/type-check/lint passed, static pages 45/45, `/finance/wb` route present;
- these are implementer-reported runs; this review must not claim to have re-executed them;
- full pytest suite, authenticated browser runtime, live WB calls, production credentials, deployment and migrations were not run;
- no Owner Acceptance, no integration into canonical repository, no WB-A closure.

The selected source/test files included in `source_snapshot/` are copied from this local worktree and are identified by their SHA-256 values in `WB02_SOURCE_SNAPSHOT.md`. Their presence here permits static review, not an assertion that they are canonical or deployed.

## 5. Correct status for G-03 / F-01

Earlier Qwen G-03/F-01 identified an asymmetry: ordinary detailed-finance callers could supply a traversal marked complete without a cryptographically/content-bound receipt, unlike paidStorage lifecycle validation.

WB-02 reports that the candidate now:
- requires receipt-capable transport in the service path;
- binds receipt to report, period, method/endpoint, transport, status, raw body hash/length, page row counts and page receipts;
- validates typed traversal before finance view/summary accepts complete;
- rejects low-level unreceipted transports and caller-built complete traversal;
- keeps offline fixtures explicitly opt-in and labelled offline.

The included code must be statically assessed. Current safe status before this review: IMPLEMENTED / TESTED (SELF-REPORTED) — INDEPENDENT REVIEW PENDING. Not production verified. Evaluate process-local registry, trust in issuer, bypasses, restart and multi-worker behavior.

## 6. Explicit exclusions

- No local DPAPI vault implementation or vault path is published. Only the credential-provider contract and its security boundary are described.
- No raw seller data, API payloads, tokens, credentials, private logs, environment files, database contents or production records are included.
- The package does not publish the whole WB-02 dirty worktree or its four copied historical fixture packages.
- No public source publication should be interpreted as canonical source control or integration.
