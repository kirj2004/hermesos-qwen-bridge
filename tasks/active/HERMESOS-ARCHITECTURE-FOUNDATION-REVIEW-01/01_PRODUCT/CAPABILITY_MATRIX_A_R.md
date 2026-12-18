# Product Capability Matrix — Tri-Marketplace Free/Basic v1
**Date:** 2026-11-28 | **Status:** scope OWNER-APPROVED; implementation parity/evidence NOT ACCEPTED.

Launch doctrine: each launch capability must be accepted on WB, Ozon and Yandex Market. Shared domain semantics do not erase platform-specific fields, expense definitions or data gaps.

| ID | Capability | Free | Basic | Required cross-platform contract |
|---|---|---|---|---|
| A | Connect & capability awareness | 1 shop, any marketplace; status/errors | 3 shops; coexistence across platforms | account identity, scopes, permissions, token-safe errors |
| B | Sync/Data Trust | freshness, coverage, partial/error | history, source coverage | stale != current; unavailable != zero |
| C | Catalog/SKU identity | max 10 SKU | max 100 SKU | marketplace ID + seller SKU; mapping, duplicate handling |
| D | Cost & cost history | selected manual input | history, bulk/import | provenance, effective date, audit |
| E | Simplified SKU economics | first insight; limited components, labelled | — | deterministic; missing expense disclosed |
| F | Full Unit Economics/SKU P&L | gated | full breakdown by shop/SKU/platform | revenue basis, payout, commissions, logistics, acquiring, storage, ads, returns, COGS, other supported expenses |
| G | Finance Audit/Reconciliation | basic coverage status | reports/statements matching, discrepancy | source mapping, returns/reversals/corrections, tolerance, actual vs estimate |
| H | Margin Control | view/read-only | min/target margin, break-even, target/min price | platform price/discount semantics; no writes |
| I | Price/discount simulator | basic scenario candidate | comparison/history/promotional context | deterministic calculations |
| J | Orders/sales | summary | detailed filters by shop/SKU/platform | statuses, cancellations, returns, pagination, idempotency |
| K | Inventory/supply | basic stock if source exists | coverage, turnover, reorder/overstock signals | source/model/freshness; forecast labelled estimate |
| L | Advertising profitability | excluded or basic spend signal | platform spend + profit metrics where reliable | report coverage, attribution, campaign mapping |
| M | Reviews/product quality | basic status | trends, anomaly signals, draft replies | scopes/coverage; never fabricate data |
| N | Business signals/Daily Feed | few high-confidence alerts | prioritized, deduplicated signals | source, freshness, confidence, impact |
| O | Next Best Business Action | limited read-only insight | multi-domain recommendations | deterministic constraints; AI explains |
| P | Action/Verified Decision Loop | no writes | decision tracking/read-only | proposal, approval, gateway, readback, rollback later |
| Q | Security/quotas/audit/tenant | strict | strict | scopes, audit, rate limits, fail-closed, workspace limits |
| R | Cross-marketplace analytics | excluded | comparable metrics with caveats | normalization and denominator basis explicit |

## Existing baseline (static inventory only)
| Marketplace | Existing artifacts found | Status |
|---|---|---|
| WB | API map, adapter, sync/finance paths, finance audit docs, connect/data tests | implemented/partial reported; live E2E and finance acceptance NOT VERIFIED |
| Ozon | API client/adapters, connect E2E, formulas/calculator, order tests, webhook tests, finance specs | implemented/partial reported; live E2E and finance acceptance NOT VERIFIED |
| Yandex Market | API client/adapters, tariff adapter, calculator/formula docs, order/X-Ray/adapter tests | implemented/partial reported; live E2E and finance acceptance NOT VERIFIED |

Presence is not test pass. A focused hermetic subset passed; overall marketplace parity remains NOT VERIFIED. See checkpoint/baseline.

## Priorities
P0 launch: A–G, H–I read-only, J, Q, and minimum B/N/O on all three.
P1: Profit Leakage Detective, Margin Firewall, SKU Health/Portfolio, Daily Feed, Next Best Business Action, finance anomaly detection, Weekly Review.
P2: Inventory Capital Optimizer, Cashflow Navigator, profit-based advertising, Product Quality Radar, Conversion Experiment Manager, Verified Decision Loop.
P3: forecasting, business simulator, supplier intelligence, cross-market economics, AI discoverability, more channels.
P4: digital twin, business memory, controlled agents, ERP/1C/WMS, plugins/API, cross-channel capital allocation.

## Differentiators
1. Data Trust Center: provenance, freshness, coverage, actual/calculated/estimated/unknown.
2. Reconciled and explainable SKU profit with marketplace-native inputs.
3. Margin Firewall before price/discount decisions.
4. Profit Leakage Detective for unexplained expenses/returns/ads/logistics.
5. Next Best Business Action with data, impact, confidence and constraints.
6. Verified Decision Loop (approved decision → controlled action later → readback → measured outcome).
7. Inventory Capital Optimizer and Cashflow Navigator after trustworthy inputs.

## KPIs
Time to First Value; First Trusted Insight; Data Freshness; Financial Coverage; Reconciliation Error; cost completion; recommendation precision; false-alert rate; action acceptance; outcome verification; Free→Basic conversion; paid retention; AI cost per trusted value; Trusted Value Realization.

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
