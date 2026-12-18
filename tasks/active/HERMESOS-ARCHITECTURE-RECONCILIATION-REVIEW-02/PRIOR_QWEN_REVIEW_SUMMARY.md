# Prior Qwen Architecture Foundation Review — finding summary

**Source:** owner-supplied Qwen report dated 2026-12-18, reviewed in the preceding conversation.  
**Purpose:** preserve the previous review's findings for explicit reconciliation. This is a curated summary, not a verbatim copy of the full report.

## Executive position from REVIEW-01

Qwen considered the presented WB-A finance foundation suitable for continued incremental development, but not production-ready. It recommended preserving the modular-monolith direction, financial semantics, typed traversals/completeness, receipt/provenance controls, credential-provider boundary and evidence governance. It recommended deferring microservices, event brokers, Redis, ClickHouse and Kubernetes absent demonstrated need.

The report's scope was incomplete at the time: it did not have the canonical M0–M8, Owner Decisions, Free/Basic and A–R package. Those documents are now in REVIEW-01 and control over the prior report's inferred roadmap.

## Gap register G-01..G-12

| ID | Prior finding | Prior evidence / suggested response | Reconciliation focus |
|---|---|---|---|
| G-01 P1 | No persistent financial ledger/event store; finance path appeared stateless | service path did not persist; proposed canonical FinancialEvent + PostgreSQL ledger | Check accepted Ledger/Unit Economics docs and actual DB/models/migrations; do not assume event sourcing is required |
| G-02 P1 | UI/runtime integration not evidenced | no app caller found in earlier snapshot; proposed UI callsite + E2E | Review WB-02 offline UI slice; determine precisely what is still not proven |
| G-03 P2 | Trust-boundary asymmetry in ordinary finance API | public client_factory/base_url and caller-controlled FinanceTraversal completeness; proposed receipt/lifecycle symmetry | Review WB-02 code snapshot; classify implementation and residual process-local risks |
| G-04 P2 | Multi-tenancy / entitlements / quotas not found in prior snapshot | proposed workspace/RLS/entitlements | Compare with accepted owner docs and source package; distinguish product requirements from actual enforcement |
| G-05 P2 | No background ingestion/scheduler found | detailed report rate limit 1 req/min; proposed workers/scheduler | Verify current source and accepted roadmap; avoid premature queue architecture |
| G-06 P2 | COGS versioning/history absent | proposed versioned COGS and profitability projections | Compare with accepted Unit Economics docs, current models/migrations and M2 scope |
| G-07 P2 | Ozon/Yandex adapters absent in prior snapshot | proposed provider-neutral integration and adapters | REVIEW-01 now includes adapter source/specs; check actual completeness rather than repeating NOT FOUND |
| G-08 P3 | paidStorage lacks stable row identity | potential double-count in observed sum | Preserve as provider-contract limitation unless new official evidence exists |
| G-09 P3 | Logistics uses benchmark estimate, not actual SKU logistics | estimate could distort profit | Keep actual vs estimate distinct; check roadmap and source evidence |
| G-10 P3 | Environment fragmentation / adjacent suite failures | missing jsonschema in one environment; JWT_SECRET and SQLAlchemy suite issues | Establish whether historical, current or resolved; do not rerun broad suites |
| G-11 P3 | No canonical ledger document | contract semantics distributed across code and frozen criteria | Compare accepted Agentic Ledger, Unit Economics and Finance Audit specs; fragmentation is not automatically semantic conflict |
| G-12 P3 | Primitive rate/retry/backoff | service pause and timeout observations | Check current provider-specific controls and trigger-based need |

## Proposed ADRs (all PROPOSED, none owner accepted)

1. Consolidate existing finance contract into one FinancialEvent + Completeness + Provenance reference.
2. Append-only PostgreSQL ledger and replayable projections.
3. Modular monolith + Ports & Adapters / bounded contexts.
4. Workspace isolation and RLS.
5. Background ingestion workers / scheduler / outbox.
6. Deterministic profitability and versioned COGS; AI read-only recommendations.
7. Action Gateway default-deny with owner approval and outcome verification.
8. Close or explicitly document finance API trust-boundary asymmetry.
9. Unified environment and CI.

Do not treat these as decisions. For each, recommend ACCEPT AS PROPOSAL / AMEND / DEFER / REJECT only with evidence and rationale; final authority stays with the owner.

## Proposed sequence S0–S8 (not canonical)

S0 independent WB-A review + Owner decision; S1 contract/ledger design; S2 WB-A producer integration; S3 UI/runtime; S4 tenancy/entitlements; S5 COGS/profitability; S6 Ozon/Yandex; S7 analytics/AI; S8 controlled actions. This sequence is merely Qwen's earlier proposal and must not supersede owner-approved M0–M8 or A–R.

## Prior fitness criteria

The prior report suggested checks for dependency direction, finance null/zero semantics, actual/estimated separation, transport trust, idempotency, tenant isolation, entitlement enforcement, provenance, COGS replay, AI non-mutation, owner approval, evidence governance, capability honesty and migration safety. Reassess and retain only those tied to a confirmed requirement or risk.
