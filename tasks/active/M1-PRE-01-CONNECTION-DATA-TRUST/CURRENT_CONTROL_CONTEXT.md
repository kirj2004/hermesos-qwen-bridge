# HermesOS — M1-PRE-01 current control context

**Document ID:** QWB-M1PRE01-CONTEXT-001  
**Snapshot:** 2026-12-18  
**Purpose:** current control and dependency context for KIR-55; not a new canonical roadmap.

## Owner-approved product direction

- Product objective: release-ready Free and Basic across Wildberries, Ozon and Yandex Market.
- Roadmap: M0 → M1 → M2 → M3/M4 → M5–M8.
- Free: 1 shop, up to 10 SKU, 10 AI calls/workspace/month, no marketplace write actions.
- Basic: up to 3 shops, 100 SKU, RUB 2,900/month, 100 AI calls/workspace/month, no marketplace write actions initially.
- M0 remains OPEN / NOT ACCEPTED; M1 remains NOT STARTED; Free/Basic readiness is NOT ASSESSED.
- Owner retains all product, finance, legal, security-exception and release decisions.
- Strict read-only / patch hold applies unless a separate precise authorization exists.

Source: [Owner Direction — Product-first Practical Learning & M1 Readiness](https://app.notion.com/p/433887da46f281f69138eb2ed3a96524) and [Operating Direction & Checkpoint — 2026-12-17](https://app.notion.com/p/439887da46f281e98f54dfb54cf26b7a).

## Linear control snapshot (read 2026-12-18)

| Issue | Title / role | Status at read | Relevance to KIR-55 |
|---|---|---|---|
| KIR-27 | M0 master scope, backlog and closure control | In Progress | M0 control; explicit verdict remains OPEN / NOT ACCEPTED |
| KIR-55 | M1-PRE-01 Connection & Data Trust parity baseline | Todo | This exact task already exists; do not create a duplicate |
| KIR-35 | M0 official marketplace API family census/source pinning | In Progress | Reuse existing inventories; do not repeat API census |
| KIR-40 | M0 cross-marketplace field semantics | In Progress | Reuse existing semantic crosswalk; do not recreate it |
| KIR-43 | M0 live source-to-dashboard freshness proof | In Progress | M0 dependency; static M1 work cannot close it |
| KIR-65 | M0 integrated acceptance campaign | Backlog | M0 acceptance coordination; not an M1 task |
| KIR-66 | M0 tenant-isolation remediation | Backlog | Bounded remediation brief exists; last checked state was PREPARED / NOT DISPATCHED |
| KIR-73 | M0 Yandex authorization-scope reconciliation | Backlog | Bounded read-only brief exists; last checked state was PREPARED / NOT DISPATCHED |

Issue statuses are a snapshot, not an assertion that work has been dispatched or completed. Recheck before making any current-status claim.

## API inventory — context only

The latest supplied three-marketplace inventory is `MA-API-FINAL-INVENTORY-01`, dated 2026-12-17, status FINAL CANDIDATE / ADDENDUM READY — NOT OWNER ACCEPTED:
- Wildberries: 334 records = 314 Seller API baseline + 20 supplemental records; keep supplemental separate.
- Ozon: 685 records = 500 pinned Seller API methods + 185 outside-spec candidates; candidates are not confirmed Seller API methods.
- Yandex Market: 177 identities = 176 Partner API methods + 1 inbound callback.
- Unified: 994 confirmed API methods = WB 318 + Ozon 500 + Yandex 176.
- Structural checks 87/87 and mutation harness 6/6 were reported for the package; these do not prove semantic correctness, runtime operation or product capability.
- Source limitations remain, including absent raw Ozon OpenAPI JSON and incomplete Yandex archive/reference files.

This inventory is not an M1 deliverable. Do not repeat it or create a competing capability registry.

## M0 execution dependencies

- KIR-35 / KIR-40 / KIR-43 remain M0 work in progress in the KIR-27 control snapshot.
- KIR-66 and KIR-73 have task briefs, but the last checked Linear state is Backlog. Do not infer remediation or live authorization from a brief.
- KIR-65 is an integrated M0 acceptance campaign, not an M1 architecture project.
- Latest 2026-12-17 roadmap checkpoint places WB Block A Finance as the immediate product execution priority; this Qwen assignment must not interfere with the Hermes Agent WB-A workstream.
- WB-A remains OPEN / NOT OWNER ACCEPTED; WB-B is not started. M1 preparation must not relabel or bypass these gates.

## Interpretation rules

1. M0 evidence may be reused, but an M0 issue remains open until its own acceptance criteria are met.
2. A marketplace API method existing in a schema does not prove a product capability.
3. A test file is not proof of test execution; a reported run is not an independent rerun.
4. A source snapshot from a dirty worktree is not a canonical merged implementation.
5. Finance-source gaps for Ozon/Yandex are M2 scope; M1 must represent unavailable coverage honestly.
6. Unknown, stale, partial or unavailable values must never be silently represented as actual or zero.
