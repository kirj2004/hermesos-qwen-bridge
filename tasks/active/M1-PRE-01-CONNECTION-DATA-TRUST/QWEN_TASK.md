# QWEN TASK — M1-PRE-01: CONNECTION & DATA TRUST PARITY BASELINE

**Task ID:** Existing Linear issue KIR-55  
**Project:** HermesOS only  
**Role:** Principal Engineer / Product Architecture Reviewer / Evidence Reconciler  
**Mode:** STRICT READ-ONLY  
**Task type:** Revalidation and completion of an existing M1 readiness baseline — NOT greenfield architecture design.

## 1. Mission

Independently revalidate the existing KIR-55 M1 readiness baseline across Wildberries, Ozon and Yandex Market. Reuse the existing matrix, identity investigation, code/test snapshots, owner-approved product contracts and M0 evidence. Identify what remains true, what has changed, what is already addressed elsewhere, and the smallest safe post-M0 engineering backlog.

The previous work already contains substantial findings. Do not start over. Do not create a second product capability matrix, API inventory, marketplace registry, architecture or onboarding design.

## 2. Mandatory first step — verify access

1. Confirm you can read this branch and the complete task package.
2. Report the exact branch name and commit SHA you inspected.
3. Confirm access to the 28 source/test snapshots and list any missing or unreadable files.
4. If any file is unavailable, mark the affected finding NOT VERIFIED / BLOCKED. Do not infer its contents.

## 3. Controlling authority and status

- Owner direction: [Notion — Product-first Practical Learning & M1 Readiness](https://app.notion.com/p/433887da46f281f69138eb2ed3a96524).
- Latest operating checkpoint: [Notion — HermesOS Operating Direction, Roadmap & Checkpoint, 2026-12-17](https://app.notion.com/p/439887da46f281e98f54dfb54cf26b7a).
- Existing task: [Linear KIR-55](https://linear.app/kirj2004/issue/KIR-55).
- M0 control: [Linear KIR-27](https://linear.app/kirj2004/issue/KIR-27).

M0 is OPEN / NOT ACCEPTED. M1 is NOT STARTED. Free/Basic readiness is NOT ASSESSED. This assignment is readiness preparation only and does not bypass M0 or authorize M1 implementation.

## 4. Required scope — preserve the existing seven criteria

For each criterion, compare all three marketplaces and the shared contract:

1. **Connection lifecycle and truthful status** — connect/ping, credential validation, connected/expired/error/disconnected states.
2. **Identity, scopes, permissions and capability awareness** — marketplace/account identity, credential-derived scopes, permissions, capability visibility.
3. **Sync lifecycle, retries, idempotency and duplicates** — stage isolation, pagination, retries/backoff, cursors/resume, duplicate prevention, silent drops.
4. **Freshness, coverage and partial/stale/error/unavailable states** — source and data-through date, per-domain freshness, completeness and explicit unknown/unavailable.
5. **Product/SKU identity, mapping, collisions and fulfilment applicability** — card vs offer vs SKU/barcode, order-line grain, cross-marketplace grouping and fulfilment.
6. **Server-side shop/SKU limits and workspace/tenant isolation** — tier enforcement, workspace binding, ownership and background-job scope.
7. **Free/Basic release dependencies** — map each material gap to the approved user journeys and milestone dependencies.

Do not turn M1 into finance parity. Ozon/Yandex finance-source gaps belong to the approved M2 finance scope; M1 must state coverage honestly.

## 5. Reuse-first source order

Use the supplied artifacts in this package first:
- 2026-12-11 M1-PRE-01 matrix, crosswalk, gap register, release dependency map and backlog;
- identity/workspace AS-IS and TARGET analyses, mapping report and 18 + 22 test specifications;
- exact 28 source/test snapshots and their hashes;
- current M0 dependency context.

Then consult the existing Qwen Bridge REVIEW-01 package for the accepted M0–M8 roadmap, Product Capability Matrix A–R and architecture/finance contracts. REVIEW-02 is only a supplementary current-state reconciliation; do not let its WB-A work distract from KIR-55.

Do not repeat:
- the 3-marketplace official API census or create another API inventory;
- existing marketplace client/adapter discovery;
- prior identity and tenant route census without a specific evidence delta;
- tests already reported in historical evidence;
- full WB-A finance review or current Hermes Agent tasks.

## 6. Required evidence method

For every material matrix cell record:
- expected contract and authoritative source;
- exact source snapshot path and SHA-256;
- current implementation anchor (path/line within the snapshot);
- test source and exact scenario covered;
- execution evidence, if it already exists; otherwise TEST FILE PRESENT / NOT RUN;
- live evidence and its date/scope, if already available; otherwise NOT VERIFIED;
- owner acceptance, if any; otherwise NOT ACCEPTED;
- M0 dependency, gap, consequence and smallest next action.

Use these distinctions strictly:
- IMPLEMENTED = static code presence only;
- TEST FILE PRESENT = test source exists;
- TESTED = execution evidence exists and is tied to the exact source revision;
- LIVE VERIFIED = an existing authorized live evidence record proves the stated behavior;
- INDEPENDENTLY REVIEWED = an actual review was performed, with its limits;
- OWNER ACCEPTED = explicit Owner acceptance exists;
- NOT VERIFIED / NOT FOUND / BLOCKED / CONFLICT = use where evidence requires.

Do not promote old reported results to current verification. Do not run tests or make live calls. The package's source snapshots include dirty working-tree content; use the snapshot hashes, not just the Git HEAD commit.

## 7. Mandatory reconciliation

### A. Existing M1-PRE-01 baseline
Reconcile every one of the 23 existing cells. Preserve cell IDs where possible. Do not discard prior gaps without a concrete source/evidence delta.

### B. Identity and workspace work
Reconcile the 2026-12-11 identity package:
- WB: nmID / chrtID / barcode semantics;
- Ozon: product_id / sku / offer_id semantics;
- Yandex: marketSku/cardId vs offerId/shopSku;
- order-line grain and per-SKU economics;
- Shop → Workspace binding and use of tenant_id;
- workspace resolver candidate and its untracked status;
- route/test coverage and the unverified legacy shop mapping.

Treat PRODUCT_IDENTITY_TARGET.md and WORKSPACE_ISOLATION_TARGET.md as PROPOSALS only. They are not Owner Decisions.

### C. Current M0 dependencies
Use CURRENT_CONTROL_CONTEXT.md and verify relevant Linear issue states where available. In particular:
- KIR-27 controls M0;
- KIR-35 API census and KIR-40 field semantics are still M0 work — reuse their outputs, do not repeat them;
- KIR-43 freshness/source-to-dashboard proof is an M0 dependency;
- KIR-65 is an integrated M0 acceptance campaign;
- KIR-66 is a bounded tenant-isolation remediation task, still Backlog / not dispatched in the last checked state;
- KIR-73 is Yandex authorization-scope reconciliation, still Backlog / not dispatched in the last checked state.
Do not assume these tasks have completed merely because their briefs exist.

### D. Worktree divergence and source custody
The two source worktrees are dirty and divergent. Reconcile only the 28 supplied files. Do not recommend merge/rebase/port as an automatic action. Identify any code paths whose meaning depends on branch or uncommitted changes. Do not claim a single canonical implementation baseline.

### E. Prior review corrections
A previous specialist claim of a generic `GET /products/{id}` IDOR was withdrawn after the route was not found. Do not repeat that claim. Preserve only findings that can be supported by the supplied source and evidence.

## 8. Deliverables

Return the complete report in your response only:

1. Executive verdict, scope and confidence.
2. Updated 23-cell M1 evidence matrix (add rows only when a genuine uncovered criterion exists).
3. Updated implementation/test/evidence crosswalk with exact source SHA and origin.
4. Gap and risk register: retained, narrowed, closed, superseded or new, with proof.
5. Free/Basic dependency map tied to A–R and actual release journeys.
6. Minimal post-M0 backlog, ordered by dependency and impact; reuse existing modules before proposing new ones.
7. Owner decisions required — only decisions reserved for the Owner.
8. Director learning log: actual methods, Skill use, review corrections, uncertainty and rework. Do not self-award competency.
9. Handoff: exact evidence paths, unresolved questions, blockers and next safe action.

For each recommendation state whether it is:
- REQUIRED BY EXISTING OWNER CONTRACT;
- ENGINEERING RECOMMENDATION;
- OWNER DECISION REQUIRED;
- DEFERRED TO M2 OR LATER.

## 9. Hard boundaries

- READ ONLY. Do not edit any files or create additional artifacts.
- No code/test/config/schema changes, migrations, commits, pushes, PRs or issue updates.
- No production/Sandbox API calls, credentials, cookies, DPAPI, secrets or seller data.
- No DB/runtime/deployment/build/test execution.
- Do not merge worktrees or clean/reset anything.
- Do not start M1, close M0, accept any Owner Decision, change M0–M8/A–R or authorize marketplace writes.
- If a specialist/subagent or Skill is unavailable, record that fact; do not simulate its use.

**Final question:** What is the smallest, evidence-supported next engineering step after the relevant M0 gates are satisfied, and what exact acceptance evidence would prove it?
