# M1-PRE-01 — Handoff

```
PROJECT:            HermesOS (separate from AI Department, Inventory, AI Gateway)
MILESTONE:          M1 — Connection & Data Trust parity (WB / Ozon / Yandex Market)
M0 STATUS:          OPEN / NOT ACCEPTED  (KIR-27, Notion control 2026-12-09)
M1 STATUS:          NOT STARTED          (readiness baseline only)
PACKAGE STATUS:     READ-ONLY BASELINE · UNTRACKED · NOT ACCEPTED
CODE/CONFIG CHANGE: NONE
NEXT ACTION:        Owner decides on baseline consolidation (M1-GAP-12); until then no M1 engineering starts
```

## 1. Read in this order

1. `README.md` — scope, authority, reference revisions, verification method.
2. `M1_ACCEPTANCE_EVIDENCE_MATRIX.csv` — the object: 23 cells, one row per criterion × marketplace.
3. `M1_EVIDENCE_GAP_AND_RISK_REGISTER.md` — 13 gaps, severity, closure criteria, owners.
4. `M1_FREE_BASIC_RELEASE_DEPENDENCY_MAP.md` — which gap blocks which user journey.
5. `M1_SMALLEST_SAFE_BACKLOG.md` — ordered post-M0 work with required authorizations.
6. `M1_DIRECTOR_LEARNING_LOG.md` — methods, specialist use, what review changed.
7. `M1_IMPLEMENTATION_TEST_CROSSWALK.csv` — hashes and git state for every cited path.

## 2. Exact sources

| Source | Identifier | Read how | Currency |
|---|---|---|---|
| Owner direction (M1 definition) | Notion page `433887da-46f2-81f6-9138-eb2ed3a96524`, «Owner Direction — Product-first Practical Learning & M1 Readiness — 2026-12-11» | Notion API, blocks read | Current (last edited 2026-12-11) |
| M1 mandate | Linear `KIR-55` «M1-PRE-01 — Connection & Data Trust parity baseline (read-only)», Todo | Linear connector | Current |
| M0 control | Notion `429887da-46f2-81d3-991b-e7748c96cee3`; Linear `KIR-27` | Notion API / Linear | Control snapshot 2026-12-09 |
| Product capability matrix | `docs/PRODUCT_CAPABILITY_MATRIX_TRI_MARKETPLACE_v1.md` on branch `product/tri-marketplace-free-basic-2026-11-28` @ `4b72fdb04d50d47184f27787bfb700a419252253` | GitHub API (raw) | **NOT present in either local worktree**; branch only |
| M0 API evidence | `docs/session_artifacts/m0-api-capability-2026-12-02/` in M0 worktree | local files | Worktree @ `700eb1a…`, dirty (161) |
| Product code (multi-market) | M0 worktree `C:\Users\kirj2\.codex\worktrees\m0-summary-pr\m0-seller-summary-2026-12-02` | local files + `git` | branch `codex/m0-api-capability`, 8 ahead / 0 behind `origin/main` |
| Product code (workspace/auth) | Operations worktree `C:\ПРОЕКТЫ\HermesOS\operations` | local files + `git` | branch `work/p0-5-r9-…`, 26 ahead / 24 behind `origin/main`, 585 dirty |

No Notion or Linear write was performed. No repository, issue status, blocker or project relation was changed.

## 3. Status of this work

| Claim | Status |
|---|---|
| M1 criteria, matrix, crosswalk, gap register, dependency map, backlog produced | `IMPLEMENTED` (files exist, listed in manifest) |
| Every citation resolves to a path and line | `VERIFIED` (generator, 0 unresolved) |
| Tables generated from disk, not typed | `VERIFIED` (`_generated/SUMMARY.json`) |
| Package integrity | `VERIFIED` (`sha256sum -c`, see `VERIFY.txt`) |
| Tests re-executed | `NOT DONE` — read-only mandate |
| Live marketplace calls | `NONE` |
| M1 formally started | `NO` |
| M0 affected | `NO` |

## 4. What needs authorization

1. **Baseline consolidation** (`M1-GAP-12`): merge/rebase `codex/m0-api-capability` and port the untracked workspace work. Owner act; requires a named file list, no reset/clean, and a frozen-SHA CI run.
2. **Workspace binding migration** (`M1-GAP-11`): schema change + backfill; separate Owner act with a mapping report first.
3. **AI quota decision** (`M1-GAP-10`): Owner decision on basis and period.
4. **Any M1 engineering**: gated by M0 closure and an explicit goal change (KIR-27 control text; Owner direction 2026-12-11 keeps implementation gated).
5. **Publication of this package**: currently untracked; committing/pushing is a separate decision.

## 5. Residual risk if nothing is decided

- Two divergent worktrees keep accumulating work; the cost of consolidation grows with every session.
- Free/Basic cannot be claimed on Ozon/Yandex beyond orders/catalog, because finance has no source there.
- Workspace isolation remains unassertable, which keeps the Basic tier's team access and the security gate open.

## 6. Verification of this package

```
cd "C:\ПРОЕКТЫ\HermesOS\operations\docs\session_artifacts\m1-pre-01-2026-12-11"
sha256sum -c SHA256SUMS.txt | tee VERIFY.txt
```

`SHA256SUMS.txt` covers every delivered file and excludes itself and `VERIFY.txt` (the verifier's own output). The exit code and `OK` count are recorded in `VERIFY.txt`.