# Implementation Plan — Tri-Marketplace Free/Basic
**Date:** 2026-11-28 | State: product/roadmap decisions and inventory recorded; implementation code/test files are local WIP, not yet verified (checkpoint 02).

## Baseline/custody
Original local worktree operations: branch work/p0-5-r9-egress-control-2026-11-24, HEAD 4c7fa3b8f8e44462ae0874af3bb379e72ebb210e, 563 dirty status entries. Preserve all; do not stage/overwrite.
Isolated worktree: product/tri-marketplace-free-basic-2026-11-28, base same SHA, clean before this documentation change.
GitHub has the base branch work/p0-5-r9-egress-control-2026-11-24 at that SHA; main is older at 204565b14b14217ecade7e354a9481dd76e92dcf. No merge to main or deploy.

## Reuse — do not recreate
| Existing work | Paths/tests/docs found | Reuse/verify |
|---|---|---|
| Marketplace registry/adapters | wizards/marketplaces/registry.py, base.py and adapters for WB/Ozon/Yandex | contract/normalization/registration |
| API clients | tools/wb_api.py, ozon_api.py, yam_api.py; HTTP clients/tests | scopes, endpoints, pagination, limits, retries |
| Connect/onboarding | test_wb_connect_e2e.py, test_ozon_connect_e2e.py, ONBOARDING_OZON/YAM, OZON_CONNECT | credential checks; verify Yandex connect evidence/UI |
| Products/orders | test_marketplace_orders_ozon_yam.py, test_ozon_yam_orders_e2e.py, test_persist_marketplace_orders_collision.py | identity, order statuses, collision, duplicates |
| Finance calculators | crm_app/services/marketplaces/wb_calc.py, ozon_calc.py, yam_calc.py; tests/test_payout_contract.py, finance_calculation and formula tests | formula, source mapping, expense/Decimal gaps |
| Finance audit | test_finance_audit.py, page E2E, finance API/pages, FINANCE_AUDIT_SPEC, OZON_YAM_FINANCE_SPEC | audit/coverage/reconciliation/source report |
| Tariff/price calculations | wizards/core/tariff_adapters for WB/Ozon/Yandex; tests/test_tariffs_ozon_yam.py | platform pricing/fees |
| X-Ray/reviews | test_xray_marketplace.py, test_xray_ozon.py, test_xray_yam.py | source coverage/gates |
| Architecture/contracts | MARKETPLACE_API_UNIFIED_SPEC_v1, G2_OZON_YAM_SPEC, ADR-010 | normalized model, adapter strategy, API capabilities |
| Backlog | FEATURE_ROADMAP, ROADMAP, IDEA_PORTFOLIO, PRODUCT_SCOPE, FEATURE_ACCESS_MATRIX | existing ideas and scope; reconcile by dated decision |

Inventory is a dated snapshot and must be revalidated at every session and before every material task. Original dirty worktree contains extensive WIP not carried to this branch. Before any code/doc/test task: recheck context docs and Owner Decisions; branch/HEAD/remotes/status/worktrees; search exact capability across code, tests, specs, UI, registries and evidence; classify REUSE/VERIFY/REPAIR/EXTEND/NEW; preserve WIP and patch canonical files only. Follow docs/REUSE_FIRST_RECONCILIATION_PROTOCOL.md. Do not implement from this static inventory without fresh verification.

## First implementation tasks
### TRI-MP-01 — parity baseline
Recheck branch/HEAD/status/owner decision; map platform × P0 capability to source/API/test; classify PRESENT/PARTIAL/NOT FOUND/NOT VERIFIED/BLOCKED; run hermetic marketplace tests on isolated branch (skip live tests); fix only scoped contract defects. Deliver gap list with evidence; no API client or adapter rewrite.

### TRI-FIN-01 — financial truth contract + golden tests (first code slice)
Audit source documents and revenue/payout basis per platform; expense mapping for commission/logistics/storage/acquiring/ads/returns/reversals/corrections/seller adjustments/COGS; no missing data as zero; Decimal/rounding; identity/idempotency/effective dates; actual/estimated; coverage/reconciliation. Reuse existing calculators and ledger paths. Add only proven missing contract/golden tests. Independent finance review required.

### TRI-DATA-01 — capability-aware Data Trust
Per shop/platform: available scopes/capabilities, coverage, freshness, last sync, partial/errors/missing sources. Read-only; shop/tenant scoped. UI only after API/source evidence.

### TRI-FREE-01 — first trusted insight
Any marketplace, 1 shop, 10 SKU, cost, simplified economics, first insight and upgrade; 10 AI calls/month. Server quota; preserve data; no writes.

### TRI-BASIC-01 — Profit Engine
3 shops/100 SKU/100 AI calls; support simultaneous WB/Ozon/Yandex; full Unit Economics/coverage/audit/margin/price scenarios; no writes. Verify billing lifecycle and limits rather than recreate.

### TRI-INTEL-01 — Profit Intelligence
Leakage Detective, Margin Firewall, SKU Health, Daily Feed, Next Best Business Action, Weekly Review. Signals require source/freshness/coverage/impact/confidence/reason/constraints. AI explains; math deterministic.

### TRI-OPT-01 — Optimization
Inventory capital, cashflow, profit-based advertising, Product Quality Radar, supplier intelligence, experiments.

### TRI-ACT-01 — Controlled actions (future)
Proposal, preview, approval, policy/risk limit, idempotency, write, readback, verification, rollback/compensation, audit, measured outcome. Requires separate authorization for activation, writes, deploy/release.

## Ready-to-start code task
TRI-MP-01: Cross-Marketplace Free/Basic Contract Test Baseline.
Deliver platform × capability test map and focused hermetic tests for marketplace identity, capability/permission state, data-source status and unknown-vs-zero semantics plus evidence report.
Acceptance: no live calls; each platform mapped; findings traceable; existing tests preserved. Not a new API client/adapter, no finance formula changes before contract audit, no writes/deploy/gate promotion.

## Gates
Targeted hermetic tests per platform + combined 3-shop workspace; tenant isolation negative tests; scopes/token redaction/rate limits/idempotency; finance golden fixtures/reconciliation/source coverage and independent review; Free/Basic quotas/paywall/reset/upgrade/downgrade/grace/data preservation; 3 individual E2Es + combined workspace; Security/Finance/Quota/E2E/Release gates separately verified. No production migration, activation, marketplace write or release without explicit owner authorization.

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

## Mandatory reuse-first reconciliation rule
Before every new implementation task, revalidate the inventory against current repository state and other sessions/worktrees. Review context/Owner Decisions, branch and dirty state, current paths/tests/specs/evidence; explicitly record reuse/verify/repair/extend/new. Existing work must be checked and reused; do not rebuild or create shadow docs. Fresh inventory and evidence are required before deciding `NEW`. See `docs/REUSE_FIRST_RECONCILIATION_PROTOCOL.md`. Update canonical roadmap/spec, capability baseline, checkpoint and handoff after task closure.
