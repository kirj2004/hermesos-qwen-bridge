# QWEN — HERMESOS ARCHITECTURE FOUNDATION DESIGN & REVIEW 01

**Role:** Principal Software Architect / SaaS Platform Architect / Independent Engineering Reviewer  
**Project:** HermesOS  
**Task type:** Architecture discovery, evidence-based AS-IS review, TO-BE design and incremental migration roadmap  
**Access:** Read-only to this public package. No source changes, commits, PRs, external writes or production actions.

## 1. Mission

Assess the existing HermesOS architecture and propose a robust, modern, evolvable technical foundation for a multi-marketplace Seller OS supporting Wildberries, Ozon and Yandex Market.

Do not greenfield redesign. Reconstruct what already exists, preserve valid owner-approved decisions and working components, identify genuine gaps, and recommend the smallest reliable evolution path. The objective is to avoid future redesign while not introducing speculative complexity today.

Core product loop:
**Trusted Data → Financial Model → Detect Problem → Decision → Controlled Action → Verified Outcome.**

AI must not become the source of financial truth. Financial calculations and evidence must remain deterministic, reproducible and explainable.

## 2. Source package and access

You have the complete curated review material in this folder:
`tasks/active/HERMESOS-ARCHITECTURE-FOUNDATION-REVIEW-01/`

Read the package README, current-state note and source manifest first. The package is a public derivative, not canonical. Record the exact branch HEAD commit you inspected and the exact source commits in the manifest.

Source snapshots:
- Owner-approved product baseline: `kirj2004/market-operations` commit `4b72fdb04d50d47184f27787bfb700a419252253`.
- Selected code and test snapshot: `kirj2004/market-operations` commit `4c7fa3b8f8e44462ae0874af3bb379e72ebb210e`.

The canonical local worktree was dirty during preparation; uncommitted changes were not copied. Therefore, distinguish this pinned code snapshot from current WIP and list the resulting blind spots. Do not claim that the package fully represents the live working tree.

## 3. Product and governance constraints

Owner-approved Free/Basic launch supports all three marketplaces:
- Free: 1 shop/workspace, up to 10 SKU, 10 AI calls/workspace/month, no marketplace write actions.
- Basic: up to 3 shops, 100 SKU/workspace, 2,900 RUB/month, 100 AI calls/workspace/month, no marketplace write actions initially.
- M0–M8 roadmap and A–R capabilities are owner-approved scope. Do not change them or invent new tiers.
- Cross-marketplace semantics should be shared only where equivalent. Preserve platform-specific fields, calculations, source limitations and provenance.
- Financial rules: accruals, payouts and bank receipts are distinct; actual, derived, estimated and forecast values are distinct; unknown is not zero; incomplete data must remain partial/unavailable; COGS history and provenance matter; returns/reversals/corrections must retain traceability and historic reproducibility.
- All marketplace write actions, production activation, deployments, migrations and external actions require separate owner authorization. They are outside this task.

## 4. Evidence rules

For every material conclusion, provide:
1. Package file path.
2. Original source path.
3. Source commit/version.
4. Evidence type: document, static source, test source, test execution evidence (if any), or owner decision.
5. Confidence and limitations.

Use statuses exactly and carefully:
- DOCUMENTED
- IMPLEMENTED (static source presence only unless behavior is otherwise demonstrated)
- TEST FILE PRESENT
- TESTED (only with execution evidence)
- VERIFIED
- OWNER ACCEPTED
- PARTIAL
- NOT FOUND
- NOT VERIFIED
- BLOCKED

A test file is not proof of test execution. A passing test is not financial or production acceptance. Documentation is not proof of implementation. Do not state that code in this package is deployed or current if the evidence does not establish that.

## 5. Required investigation

### A. AS-IS application architecture
- Identify actual backend/frontend stacks, entry points, dependency direction, module boundaries and current coupling.
- Determine whether the current system is best described as a modular monolith, layered monolith, service-oriented application or another pattern. Explain from code, not preference.
- Trace a few real vertical slices: workspace/shop context; marketplace connection/sync; finance audit; action gateway.
- Identify duplicate/legacy paths and places where the same concept is implemented in parallel.

### B. Domain and bounded contexts
Map at least:
- Workspace / Tenant / Shop / Identity / Entitlements
- Marketplace Connections and Credentials
- Catalog / Product / SKU Identity
- Orders / Sales / Returns / Inventory
- Financial Events / Unified Ledger / Reconciliation
- Cost / COGS / Unit Economics
- Analytics / Signals
- Recommendations / Decisions
- Controlled Actions / Approvals / Outcomes
- Billing / Subscription / Quotas
- Audit / Security / Data Trust

For each context identify ownership, authoritative data, invariants, interfaces, dependencies and unresolved boundaries. Distinguish shared domain concepts from marketplace-native semantics.

### C. Marketplace integration architecture
Evaluate:
- Provider-neutral ports and marketplace-specific adapters.
- API versioning, scopes, credential lifecycle and safe error handling.
- Rate limits, pagination, retries/backoff, idempotency, partial responses and freshness.
- Sync lifecycle, source coverage, data provenance and replay.
- Contract tests and per-marketplace acceptance.
Recommend how to keep integrations replaceable without over-generalizing their differences.

### D. Finance and domain contracts
Reconcile the existing Unified Ledger, Unit Economics and Finance Audit documents with selected source code.
Evaluate:
- Financial event model and immutable source evidence.
- Accrual vs payout vs bank receipt.
- Revenue, commissions, logistics, storage, acquiring, ads, returns, corrections and other expenses.
- COGS versioning/effective dates/history.
- Actual / derived / estimated / forecast / unknown.
- NULL vs ZERO vs PARTIAL vs UNAVAILABLE.
- Decimal precision, currency and rounding.
- Reconciliation, idempotency, provenance and historical reproducibility.
Do not replace an existing contract unless you demonstrate a concrete contradiction or missing invariant.

### E. Data architecture
Assess transactional persistence, schema ownership, migrations, raw snapshots/evidence, normalized records, derived projections, analytics, cache, background jobs/events, retention, backup/recovery and schema evolution.

Recommend a data architecture that can evolve from the current product. Evaluate PostgreSQL, Redis, object storage, event brokers and analytical databases only against demonstrated needs and trigger conditions.

### F. Multi-tenancy and security
Assess workspace/shop isolation, authorization, roles/scopes, entitlement enforcement, quotas, credential handling, audit, privacy, fail-closed behavior and cross-tenant access risks. Identify which conclusions are static only and what runtime evidence is missing.

### G. Product intelligence and AI
Evaluate a safe boundary:
Trusted Data → deterministic financial/domain calculations → analytics → AI explanation/recommendation → owner approval → controlled execution → readback → measured outcome.
AI must not silently mutate financial truth, invent missing data, bypass quotas or execute marketplace writes without authorization.

### H. Reliability and operations
Evaluate timeouts, retries, rate limiting, partial/stale states, failure isolation, job orchestration, observability, tracing, auditability, disaster recovery and operational ownership.

### I. Infrastructure and scaling
Identify current deployment/storage assumptions from available evidence. Recommend only justified changes. For every proposed technology or pattern, state:
- the concrete problem;
- current limitation;
- alternatives considered;
- operational and cost complexity;
- migration path;
- measurable trigger for adoption.
Avoid premature microservices, Kafka, Redis, ClickHouse or Kubernetes unless the evidence justifies them.

## 6. Required deliverables

1. **Executive architecture assessment** — suitability of current foundation, confidence and biggest risks.
2. **AS-IS Architecture Map** — components, dependencies, data flow and real vertical slices.
3. **TO-BE Reference Architecture** — target boundaries and interfaces, with rationale.
4. **Domain / Bounded Context Map** — ownership, invariants and integration contracts.
5. **Contract Inventory & Reconciliation** — existing contracts, conflicts, gaps and reuse decisions.
6. **Data Architecture Blueprint** — authoritative records, evidence, projections, events and lifecycle.
7. **Security & Multi-Tenancy Blueprint** — tenant boundary, authorization and security controls.
8. **Marketplace Integration Blueprint** — ports, adapters, sync lifecycle, errors, tests and provenance.
9. **Architecture Gap Register** — severity, evidence, impact, recommended action, dependency and acceptance test.
10. **Proposed ADRs** — only for real unresolved decisions; do not rewrite accepted decisions.
11. **Incremental Foundation Roadmap** — aligned to M0–M8, reuse-first, dependencies and smallest safe next engineering step.
12. **Architecture Fitness Criteria** — automated/reviewable checks that prevent regressions.
13. **AI Director learning plan** — practical skills, HermesOS exercises, evaluation criteria and status.

## 7. AI Director learning

Include learning in:
- System architecture and modular design.
- DDD / bounded contexts.
- Contract-first and ports/adapters.
- Financial data engineering and provenance.
- Multi-tenant SaaS security.
- Data architecture and schema evolution.
- Reliability and observability.
- ADRs and incremental migration.
- Agent orchestration and safe tool boundaries.

For each skill: short learning plan, application in HermesOS, practical exercise, evaluation rubric and status NOT STARTED / IN PROGRESS / PRACTICED / VERIFIED. Do not mark VERIFIED without objective evidence. Focus on applied learning, not abstract coursework.

## 8. Quality bar

- Preserve valid existing architecture and owner decisions.
- Avoid duplicate implementations and unnecessary rewrites.
- Be explicit about marketplace-specific differences.
- Prefer deterministic finance and auditable data flows.
- Design for testability, security, observability and gradual evolution.
- Separate current facts, hypotheses, recommendations and open decisions.
- Research current authoritative engineering documentation when external research is available. Cite exact sources and dates. Distinguish established practices from emerging trends.
- Do not optimize for hypothetical millions of users at the expense of current delivery.

## 9. Final questions that must be answered

1. Is the current architecture foundation suitable for the approved HermesOS direction? Under what conditions?
2. Which existing parts should be preserved without redesign?
3. Which gaps must be strengthened before wider implementation?
4. Which technologies and architectural changes should explicitly be deferred?
5. What is the smallest reliable next engineering step, and what evidence will prove it complete?

All recommendations remain **PROPOSED** until reviewed by the AI Director and confirmed by the owner. Do not write to GitHub or any other system. Return the complete report and any proposed ADR/diagram content in your response only.
