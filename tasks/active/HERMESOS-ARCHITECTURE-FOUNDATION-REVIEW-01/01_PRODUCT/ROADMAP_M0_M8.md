# Roadmap — Trusted Profit Foundation for WB + Ozon + Яндекс Маркет
**Date:** 2026-11-28 | Owner-approved scope. Milestones are plans, not implemented status.

## Positioning
HermesOS — Seller OS for profitability, marketplace operations and decisions.
Core loop: Trusted Data → Financial Model → Detect Problem → Decision → Controlled Action → Verified Outcome.
Finance-first remains; launch dependency is now parity across all three marketplaces rather than WB-only.

## M0 — Product/Finance Contract & duplicate-work reconciliation
Deliver owner decision, capability matrix, source crosswalk per marketplace, formulas, actual/calculated/estimated/unknown states, SKU identity/shop tenancy, tier scope, API/data/UX contracts, acceptance criteria and golden test cases. Gate: each expense has a source or is explicitly unavailable; no missing costs silently become zero.

## M1 — Connection & Data Trust parity (all 3)
Reuse adapters/API clients/onboarding/registry/sync/normalized orders. Build/fix per-shop capabilities/scopes, sync lifecycle, source coverage/freshness, partial/stale/error states, idempotency and mapping/collision behavior; server shop/SKU limits. Gate: all 3 connect/sync contracts and Basic 3-shop workspace; no fake “connected” status; tenant isolation.

## M2 — Finance Integrity / Unified Profit Contract (P0)
Reuse WB/Ozon/YAM calculators, finance APIs/pages, payout tests, finance specs/audits. Existing Finance Audit route is WB-specific; Ozon/Yandex route parity is NOT FOUND/NOT VERIFIED. Build/fix source mapping, expense/return/reversal/correction semantics, identity, Decimal/rounding, provenance, actual-vs-estimated, coverage, per-platform reconciliation and golden fixtures. Gate: independent finance acceptance per platform; comparable metrics only when basis matches.

## M3 — Free first trusted insight (P0)
Any of the three platforms; 1 shop, 10 SKU, cost input, simplified economics, Data Trust labels, first insight and upgrade path; 10 AI calls/month. No marketplace writes. Gate: 3 Free E2E mock journeys plus workspace/quota/data-preservation checks.

## M4 — Basic Profit Engine (P0)
3 shops, 100 SKU, 100 AI calls/month; full SKU economics, cost history, finance coverage/audit, break-even/target/min price, contribution profit/margin, price/discount scenarios, anomaly explanations. No repricing writes. Gate: platform finance acceptance and upgrade/quota/limit/data-preservation E2E.

## M5 — Profit Intelligence (P1)
Profit Leakage Detective; Margin Firewall; anomalies; SKU Health/Portfolio; Daily Feed; Next Best Business Action; Weekly Review; confidence/evidence and feedback. Gate: precision/false alert monitoring, provenance, no recommendation without sufficient data.

## M6 — Business Optimization (P2)
Inventory Capital Optimizer; Cashflow Navigator; profit-based advertising; Product Quality Radar; supplier/procurement intelligence; conversion experiments; verified outcomes (initially read-only). Gate: forecast labels/uncertainty, source coverage, value.

## M7 — Controlled Operations (P2/P3; separate authorization)
Action Gateway; proposals; approvals; policy limits; idempotency; write actions; readback; audit; rollback/compensation; impact measurement; limited low-risk automation. Gate: Security, Finance, tenant, quota, E2E, independent reviews and owner authorization.

## M8 — Seller OS (P3/P4)
Forecast, simulator/digital twin, seller strategy memory, multi-agent orchestration, ERP/1C/WMS, API/plugin ecosystem, more marketplaces/channels, cross-channel capital optimization.

## Indicative effort (not commitments)
M0 1–2 weeks; M1 2–4; M2 3–6; M3 1–3; M4 3–5; M5 2–4; M6 2–3+ months; M7 gated/no fixed date; M8 long-term. Dependencies, source evidence and independent review may change these estimates.

## Release rule
Free/Basic is NO-GO until WB, Ozon and Yandex Market each pass the same trusted-value and financial criteria. Presence of a feature on one platform is not cross-platform readiness.

## Initial implementation baseline — 2026-11-28
- Static inventory: all 3 marketplace adapters/clients/calculators and marketplace-specific test/spec artifacts present; reimplementation prohibited without a fresh path/evidence audit.
- Compileall: PASS for WB/Ozon/Yandex payout calculators plus marketplace adapter base/registry.
- Calculator smoke (standard-library harness, dotenv stub only for package init): WB result 696.70; Ozon legacy/Decimal parity 730; Yandex legacy/Decimal parity 684. These outputs do not validate current tariffs/source formulas.
- Targeted pytest suites: NOT RUN — pytest is absent from both default Windows Python and WSL Python; no dependency installation attempted.
- Finance audit source inspection: GET /api/modules/finance-audit is explicitly WB-only; queries WbFinanceReport and filters incomplete WB periods. Missing numeric values are normalized to 0.0. Ozon/Yandex finance audit route parity not verified. This is a P0 implementation gap, not an accepted financial result.
- First code task remains TRI-MP-01 hermetic parity baseline, followed by TRI-FIN-01 source/expense contract and TRI-FIN-02 cross-platform Finance Audit. Code changes not yet started in this isolated worktree.


### TRI-FIN-02 — Multi-marketplace Finance Audit (confirmed P0 gap)
Static source inspection on base commit 4c7fa3b8f8e44462ae0874af3bb379e72ebb210e:
- GET /api/modules/finance-audit is explicitly a WB-only deductions audit.
- It selects Shop marketplace=wb, reads WbFinanceReport and WbFinanceSyncState; only WB finance models were found in the target commit.
- Incomplete WB sync periods are filtered, but numeric helper maps None/invalid values to 0.0. That behavior must be reviewed before expanding the audit semantics; never label missing/unknown as zero.
- Ozon/Yandex finance calculators and source specs exist; a cross-platform Finance Audit API/data model was NOT FOUND / NOT VERIFIED at this base snapshot.
- Build a marketplace-native source crosswalk and coverage contract before adding schemas/API/UI. Keep existing WB route behavior and tests in scope; do not make unsupported Ozon/Yandex figures appear “actual.”


## Current original-WIP reconciliation (read-only)
The original dirty worktree has extensive finance remediation artifacts; no duplicate finance implementation was started. The existing dated Financial Acceptance Decision Pack reports eight proposed owner decisions and zero approved at its snapshot. The current general product implementation instruction does not implicitly approve those finance-specific decisions or money-path changes. Before TRI-FIN-01 code, reconcile current WIP reports and obtain/confirm the required owner decision, then independent finance review.


## Test baseline status
TRI-MP-01 hermetic subset is TESTED (378 passed, 2 skipped, 12 deselected). Runtime code not changed. Full parity remains NOT VERIFIED because marketplace order/finance DB suites timeout in this Windows environment, app-import tests fail due the agent_core symbol mismatch, and platform live E2E is not accepted. The test-only patch is limited to network mocking; do not treat it as marketplace or financial acceptance.
