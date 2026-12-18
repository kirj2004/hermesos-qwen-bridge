# M1 — Smallest Safe Backlog (post-M0)

**Premise:** M1 implementation and formal start remain gated by M0 closure and Owner approval (KIR-55, Owner direction 2026-12-11). Nothing below is authorized for execution by this document. Each item states exactly which authorization it needs.

**Selection rule:** smallest change that turns a `NOT VERIFIED` cell into a `TESTED` cell with evidence, without touching production, credentials or migrations.

---

## 1. Order

| Seq | Task | Closes | Size | Authorization needed |
|---|---|---|---|---|
| 0 | Consolidate the implementation baseline | M1-GAP-12 | M | Owner act: merge/rebase + port + frozen-SHA CI |
| 1 | Connection status state machine | M1-GAP-01 | S | Normal change after seq 0 |
| 2 | Verified scope at connect | M1-GAP-02 | S–M | Normal change after seq 0 |
| 3 | Freshness/coverage contract + implementation | M1-GAP-06 | M | Normal change after seq 0 |
| 4 | Per-stage isolation and skip counters | M1-GAP-04, -13 | M | Normal change after seq 0 |
| 5 | Yandex identity + Ozon `offer_id` | M1-GAP-07, -08 | M | Normal change; identity decision memo first |
| 6 | SKU cap at catalog ingestion | M1-GAP-09 | S | Product decision (cap scope) |
| 7 | Capability-awareness surface | M1-GAP-03 | M | Product/Free-Basic packaging decision |
| 8 | Workspace binding for shops | M1-GAP-11 | L | **Owner act**: migration authority + mapping review |
| 9 | AI quota alignment | M1-GAP-10 | S | **Owner decision** (basis + period) |
| — | Ozon/Yandex finance ingestion | M1-GAP-05 | XL | **Out of M1** — M2 scope |

Legend: S ≤ 1 day-equivalent of focused engineering, M ≈ 2–3, L ≈ migration project, XL ≈ milestone.

---

## 2. Cards

### Seq 0 — Consolidate the baseline
- **Why first:** without one revision, every later "tested" claim is a claim about one of two branches.
- **Action:** fast-forward/merge `codex/m0-api-capability` (8 commits ahead of `origin/main`, PR #6) into the chosen line, then port the uncommitted workspace resolver (`crm_app/workspace_access.py`, auth/workspaces changes) from the stale operations branch.
- **Acceptance:** one branch, `git status` clean or explicitly enumerated, CI green on the frozen SHA, M0 evidence package still verifies.
- **Risk:** the operations worktree has 585 dirty entries; a broad merge would destroy M0 WIP. Port file-by-file with an explicit list; no reset/clean.

### Seq 1 — Connection status state machine
- **Change:** introduce writers for `expired`, `degraded`, `error`; set `Shop.last_error` on sync failure; clear it on success.
- **Acceptance:** a test per transition (success → error → recovered → expired → disconnected); the business summary reflects the field.
- **Negative test:** a failing sync must make the shop non-healthy within one run.

### Seq 2 — Verified scope at connect
- **Change:** parse WB claims; query Ozon roles; store Yandex access level; persist scope + verification time.
- **Acceptance:** write-capable token rejected for hosted use; capability flags come from verified scope.
- **Negative test:** a read-write WB token labelled "read" must be refused.

### Seq 3 — Freshness/coverage contract
- **Change:** threshold table per domain (catalog/orders/finance) and per marketplace; computed state in the summary; coverage percentage where the denominator is known.
- **Acceptance:** boundary tests at threshold − 1, threshold, threshold + 1; `unavailable` never renders as `0`.
- **Note:** Ozon/YM finance stays `unavailable` until M2 — that is a valid contract outcome, not a failure.

### Seq 4 — Stage isolation and skip counters
- **Change:** evaluate all stages; persist per-stage outcome; count and expose skipped marketplace rows with reasons.
- **Acceptance:** a forced `orders` failure still produces fresh `products` and `finance`; the skip counter equals the planted malformed rows.

### Seq 5 — Identity
- **Decision first (read-only, safe today):** Yandex card vs offer model, and Ozon `offer_id` as seller-SKU key.
- **Change:** store `offer_id`; separate Yandex card id from offer id; keep mapping reversible.
- **Acceptance:** one physical product → one SKU per marketplace; duplicate key fixture fails closed.

### Seq 6 — SKU cap at ingestion
- **Change:** enforce `SKU_LIMITS` at catalog write (the checker exists but has no call site on the M0 branch), or document that the cap applies to analysis scope only.
- **Acceptance:** the (limit+1)-th SKU is refused with a clear error; existing shops are not retro-broken.

### Seq 7 — Capability surface
- **Change:** read-only endpoint over verified scope → available capabilities; reasons for unavailability.
- **Acceptance:** three fixtures (full scope, partial scope, expired credential).

### Seq 8 — Workspace binding
- **Change:** `Shop.workspace_id`, backfill mapping, fail-closed queries, cross-tenant negative tests.
- **Acceptance:** mapping report reviewed; migration applied only under a separate Owner act; cross-workspace read returns not-found/forbidden.
- **Note:** this is the highest-risk item and the only one that touches schema. It must not ride along with seq 1–7.

### Seq 9 — AI quota
- **Decision:** basis (workspace vs shop) and period (month vs day), recorded by the Owner.
- **Change:** one implementation, one boundary test, one UI message.
- **Note:** until decided, no code change — a silent switch would contradict whichever text loses.

---

## 3. Smallest safe action available **today** (still inside read-only)

Two read-only artefacts materially advance the path without touching code:
1. **Yandex identity decision memo** — two options (card id vs offer id as the primary key) with consequences per table and per journey J3.
2. **Shop → workspace mapping report** — count shops per user, identify orphans, no writes.

Both can be produced by a later session under the same read-only boundary and would shorten seq 5 and seq 8.