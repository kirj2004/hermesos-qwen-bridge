# M1-PRE-01 — Director Learning Log

**Purpose (KIR-55 deliverable 6):** record the methods applied, the specialist contribution, what review changed, which Skill gap appeared, and what it cost — without turning this into a second report.

---

## 1. Methods applied

| Method | Source skill | How it changed the work |
|---|---|---|
| Context recovery before acting | SOUL §8.1 + `director-intake-scope` | Project, decision records, current gate state and prior runs were recovered **before** any matrix work; M0 open / M1 not started was taken from the current control record, not from older checkpoints. |
| Frame, scope, authority | `director-intake-scope` | KIR-55 read as the authorization; read-only boundary explicit; the report separates "deliverable documents" (authorized) from "code/config" (prohibited). |
| Estate mapping | `documentation-estate-map` | Two worktrees, one API branch, an untracked workspace module and a branch-only product matrix were separated by class before citing anything; publication state recorded per path. |
| Claim verification | `execution-claim-verification` | Every cited path is resolved to `path:line` by a generator that fails on a missing anchor; every test count and hash is produced, not typed; `TESTED` was downgraded to `TESTED(REPORTED)` because no test was re-executed. |
| Specialist method | `agency-agents-specialists` | See §2. |

## 2. Agency specialist: selection and application

**Search 1** — "API integration data freshness reliability audit multi-marketplace sync" (`count: 247`).
**Search 2** — "product readiness milestone acceptance criteria evidence matrix" (`count: 175`).

| Candidate | Decision | Reason |
|---|---|---|
| `reality-checker` (testing, `risk_flags: []`) | **Selected**, `load` | Its rule set (default NEEDS WORK, evidence over claims, cross-check every claim against artefacts, treat a perfect score as a red flag) is exactly the failure mode a readiness matrix invites. |
| `api-tester` | Rejected | `credential_path_access` risk flag, and executing API tests is outside the read-only mandate. |
| `evidence-collector` | Rejected | Screenshot-oriented; this baseline is documentary, not visual. |
| `data-engineer` | Rejected | Pipeline redesign would expand the task into re-architecture; KIR-55 forbids it. |
| `product-manager` | Rejected | Would imply product decisions the Owner reserves. |

**Rules → decision → check**

| Specialist rule | Decision it produced | Where applied | Check that shows it |
|---|---|---|---|
| "Default to NEEDS WORK unless proven otherwise" | No cell is `PASS`; the package headline is "readiness baseline", not "ready" | README §6, matrix statuses | 23 cells, 0 `ACCEPTED`; 4 `NOT VERIFIED`, 2 `NOT FOUND`, 2 `BLOCKED` |
| "Cross-check every claim against actual files" | Status derived from code anchors, not from M0 narrative | Matrix `impl_refs` | Generator fails on a missing anchor (0 unresolved after fix) |
| "A perfect score from a prior agent is a red flag" | M0's "249/0" and prior green runs were **not** reused as current evidence | README §5, matrix `status` | Only `TESTED(REPORTED)`, never `TESTED` |
| "Specification vs implementation" | Quota and status claims compared against the Owner contract | M1-GAP-01, M1-GAP-10 | Both recorded as conflicts, not silently resolved |

**What the specialist cannot know:** every number here is measured locally; the specialist supplied standards, not facts.

## 3. What review changed

1. **Status inflation removed.** First draft used `TESTED`; changed to `TESTED(REPORTED)` everywhere, and `LIVE VERIFIED` only where an M0 audit record exists (Yandex scope).
2. **A silent-loss gap added** (`M1-GAP-13`): reading `_persist_marketplace_orders` showed rows skipped with `continue` and no counter — invisible in any summary count.
3. **A contract conflict surfaced instead of a bug fix** (`M1-GAP-10`): the AI quota differs in both basis and period; the honest output is an Owner decision, not a unilateral edit.
4. **Worktree divergence promoted to a package blocker** (`M1-GAP-12`): 8 commits ahead/0 behind vs 26 ahead/24 behind `origin/main`, 161 vs 585 dirty entries. Any "implemented" claim is branch-relative.
5. **Evidence-free cells made explicit:** 8 of 23 cells have no evidence document behind them, which is why they read `IMPLEMENTED · NOT VERIFIED`.

## 4. Skill gaps

- `documentation-estate-map` maps an estate but has no procedure for a **criterion × platform readiness matrix** with per-cell status vocabulary. This package invented the shape; if repeated, it belongs in a new skill (`milestone-readiness-matrix`) rather than a second bespoke script.
- `director-intake-scope` covers iterated programs but not the case "readiness for milestone N+1 while milestone N is open". The distinction (preparation vs start) was handled from the Owner direction text, not from a skill rule.
- No skill covers "two divergent dirty worktrees as a single evidence object". `execution-claim-verification` addresses one worktree; the multi-worktree baseline was handled ad hoc.

## 5. Cost, rework, retests

- **Model/agent cost:** not measured in this session. `NOT VERIFIED` — no usage baseline was read before the work. No paid delegation was made.
- **Rework:** one generator run failed on three unresolved anchors (`posting_number`, `test_free_no_trial.py`, `test_workspace_access.py`), all fixed by pointing at the correct worktree/anchor; the second run resolved 23/23 cells and 28/28 crosswalk rows.
- **Retests:** none. No test suite was executed, so no retest claim exists.
- **Time spent on the delivery shape vs the object:** roughly half the effort went into proving that citations resolve; that ratio is appropriate for a baseline whose only value is that its claims are checkable.

## 6. Applied competence (LEARN → VERIFY → OPERATIONALIZE)

- **LEARN:** milestone semantics, product capability matrix, M0 control state, M1 criteria.
- **VERIFY:** each criterion against code, tests and prior evidence; conflicts kept as conflicts.
- **OPERATIONALIZE:** the matrix is usable as a working register — each row names the next action and the evidence needed, so the next session extends rows instead of re-inventorying.