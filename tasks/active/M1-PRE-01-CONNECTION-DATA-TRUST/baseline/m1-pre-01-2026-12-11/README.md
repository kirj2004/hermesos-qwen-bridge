# M1-PRE-01 — HermesOS M1 Readiness Baseline (read-only)

**Package ID:** M1-PRE-01
**Linear:** [KIR-55](https://linear.app/kirj2004/issue/KIR-55) — «M1-PRE-01 — Connection & Data Trust parity baseline (read-only)», status Todo, created 2026-12-11
**Owner direction:** Notion page `433887da-46f2-81f6-9138-eb2ed3a96524` — «Owner Direction — Product-first Practical Learning & M1 Readiness — 2026-12-11»
**M0 control:** Notion `429887da-46f2-81d3-991b-e7748c96cee3` and Linear [KIR-27](https://linear.app/kirj2004/issue/KIR-27)
**Package location:** `C:\ПРОЕКТЫ\HermesOS\operations\docs\session_artifacts\m1-pre-01-2026-12-11\`
**Created:** 2026-12-11 (UTC, see `_generated/SUMMARY.json` for the generation timestamp)
**Status:** `M0 OPEN / NOT ACCEPTED · M1 NOT STARTED · READINESS BASELINE ONLY`

---

## 1. What this package is

A read-only baseline for **M1 — Connection & Data Trust parity across Wildberries, Ozon and Yandex Market**. It records, for seven criteria and three marketplaces, what exists, what is tested, what is live-proven, and what is missing — with a repository path, a test file and a pinned revision for every cell.

It is **not** an M1 start, not an M0 closeout, and not an acceptance of any implementation. Nothing here changes an M0 finding or relabels an M0 blocker as M1.

## 2. Authority and boundaries actually observed

| Item | State |
|---|---|
| Task authorization | KIR-55 (read-only) + Owner direction 2026-12-11 |
| Code/config writes | NONE |
| Commits / pushes / merges | NONE |
| Migrations / deployment / runtime activation | NONE |
| Marketplace calls / credential reads | NONE |
| Files created | This package only (6 documents + 2 CSVs + 1 manifest + `_generated/`) |
| Git publication | Package is **untracked**; nothing staged or committed |

## 3. Reference revisions (two divergent worktrees — see gap M1-GAP-12)

| Worktree | Branch · HEAD | Dirty entries | Used for |
|---|---|---|---|
| M0 API worktree `C:\Users\kirj2\.codex\worktrees\m0-summary-pr\m0-seller-summary-2026-12-02` | `codex/m0-api-capability` · `700eb1a0b61d1781e64f100e0940433f67a95acf` | 161 | API inventory, multi-market sync code, M0 evidence docs |
| Operations worktree `C:\ПРОЕКТЫ\HermesOS\operations` | `work/p0-5-r9-egress-control-2026-11-24` · `4c7fa3b8f8e44462ae0874af3bb379e72ebb210e` | 585 | workspace/auth resolver (uncommitted), current dirty product WIP |

Divergence measured: M0 worktree is **8 ahead / 0 behind** `origin/main` (`bf9c1af`, merge of PR #5). Operations worktree is **26 ahead / 24 behind** `origin/main`. Neither is merged into `main`; neither is a frozen revision. Every claim in the matrix therefore carries the worktree key (`M0:` or `OPS:`) in `impl_refs`.

## 4. Deliverables (all in this folder)

| # | File | Content |
|---|---|---|
| 1 | `M1_ACCEPTANCE_EVIDENCE_MATRIX.csv` | 23 cells: criterion × marketplace, contract, implementation anchor, tests, evidence, status, gap, dependency, next action |
| 2 | `M1_IMPLEMENTATION_TEST_CROSSWALK.csv` | 28 rows: every cited implementation/test path with SHA-256, line count, git state and HEAD blob |
| 3 | `M1_EVIDENCE_GAP_AND_RISK_REGISTER.md` | 13 gaps with severity, M0 dependency, closure criterion and owner |
| 4 | `M1_FREE_BASIC_RELEASE_DEPENDENCY_MAP.md` | Free/Basic user journeys → criteria → marketplace readiness |
| 5 | `M1_SMALLEST_SAFE_BACKLOG.md` | Ordered, post-M0 engineering backlog with acceptance evidence and required authorization |
| 6 | `M1_DIRECTOR_LEARNING_LOG.md` | Methods, specialist use, review findings, Skill gaps, cost/rework honesty |
| 7 | `HANDOFF.md` | Read order, statuses, blockers, next action |
| — | `SHA256SUMS.txt` | Manifest of this package; verify with `sha256sum -c SHA256SUMS.txt` |

## 5. How the package was verified

| Check | Method | Result |
|---|---|---|
| Every implementation anchor resolves | generator fails on a missing substring; each becomes `path:line` | 23/23 cells resolved, 0 unresolved |
| Every cited test file exists | filesystem check in the named worktree | 21/21 cells with tests resolved |
| Counts are generated, not typed | test-function counts and hashes produced by `build_m1_package.py` | see `_generated/SUMMARY.json` |
| Package integrity | SHA-256 manifest + `sha256sum -c` | see `HANDOFF.md` §Verification |

**Not verified:** the tests were not re-executed (read-only mandate, dirty worktrees, no isolated environment). `TESTED(REPORTED)` means the test file exists and earlier runs are recorded in M0 evidence; it is not a result produced by this session.

## 6. Headline result

- **21 of 23 cells** have implementation code and at least one test file; **8 cells** have no evidence document behind them at all, which is why so much is `IMPLEMENTED · NOT VERIFIED`.
- **Only one cell** (Yandex connection scope) is `LIVE VERIFIED`, and only in the M0 audit harness — never in the product runtime.
- **Three cells are hard blockers** for a parity claim: tenant binding (`C6-TEN`), Yandex offer identity (`C5-YM`), and the AI quota contract conflict (`C6-AI`).
- **One package-level blocker:** there is no single implementation baseline — the API work and the workspace work live in two divergent dirty worktrees.

Read `HANDOFF.md` first if you only have one minute.