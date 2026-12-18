# Workspace / Tenant Isolation — TARGET architecture

**Goal:** every marketplace row is reachable only through a proven workspace, and a missing workspace means denial — not a fallback to a user string.

---

## 1. Target invariant (one sentence)

> Every row in `shops`, `products`, `skus`, `marketplace_orders`, `order_lines`, `cost_history`, `marketplace_snapshots` is owned by exactly one `workspace_id`, and every read path starts from that workspace id — never from a user-supplied shop id.

## 2. Structural changes

| Step | Change | Why it is required |
|---|---|---|
| S1 | `shops.workspace_id INTEGER NOT NULL` FK `workspaces.id` | the missing join key |
| S2 | backfill from `shops.user_id = 'user_<id>'` → the user's single workspace | deterministic for single-workspace users |
| S3 | `products.workspace_id`, `skus.workspace_id`, `marketplace_orders.workspace_id`, `order_lines.workspace_id` — denormalised, NOT NULL | makes a scoped query a single predicate and allows composite FK |
| S4 | composite FK `(shop_id, workspace_id) REFERENCES shops(id, workspace_id)` on children | prevents a child row from claiming another workspace's shop |
| S5 | `tenant_id` deprecated → dropped after the switch | it is currently decorative and misleads reviewers |
| S6 | unique indexes reviewed: `marketplace_snapshots (shop_uid, snapshot_date)` becomes UNIQUE after dedupe | prevents double counting |

S1–S4 are one migration. In SQLite this is a table rebuild for each affected table — the highest-risk operation on this schema, and the reason it must not ride along with any other change.

## 3. Enforcement layers (defence in depth, each independently sufficient to fail closed)

| Layer | Mechanism | Fails closed when |
|---|---|---|
| L1 request | FastAPI dependency `require_workspace(...)` resolves `wid` → membership role, raises 403 if unresolved; injects `TenantContext(workspace_id, role)` | claim absent, ambiguous, revoked |
| L2 query | repository layer — every marketplace query is built by `repo.shops(ctx)` / `repo.orders(ctx)`; no raw `select(Shop)` in handlers | repository not used (lint rule / import test) |
| L3 database | `workspace_id NOT NULL` + composite FKs + (PostgreSQL only) RLS policy `USING (workspace_id = current_setting('app.workspace_id')::int)` | application forgets a predicate |
| L4 background jobs | job payload carries `TenantContext`; worker re-resolves membership before the first write and aborts on failure | membership changed since enqueue |
| L5 tests | route-inventory test: every route with `shop_id`/`shop_uid`/`order_id` in path or signature must declare a workspace dependency | a new handler is added without scoping |
| L6 audit | every cross-workspace access attempt logged with `workspace_id`, `actor`, `resource` | after the fact detection |

RLS is only meaningful on PostgreSQL; the product runs on SQLite today, so L3's real value is the NOT NULL + composite FK, and RLS is a later hardening step tied to the database decision.

## 4. Token and claim model

1. `wid` remains the workspace context, but it is validated on **every request** (L1), not only at issuance.
2. A workspace switch is a token re-issue, never a request parameter.
3. Revocation takes effect at the next request (L1) and at refresh — the 15-minute access TTL bounds nothing if L1 validates.
4. `admin_tokens` carry `workspace_id`; admin routes must be scoped by it, or explicitly marked `global-admin` with a separate, audited permission.
5. Any body/query field named `workspace_id`/`tenant_id` is ignored — only the context decides.

## 5. Migration strategy (staged, reversible at every step)

| Stage | Action | Reversible? | Gate |
|---|---|---|---|
| M-a | Add `workspace_id` nullable to `shops` + backfill + report of unmapped rows | yes | Owner act (schema) |
| M-b | Dual-read: handlers read by user as today, and additionally compute workspace scope in shadow mode, logging mismatches | yes | 1 week of clean shadow logs |
| M-c | Backfill children, add composite FKs, make NOT NULL | no (needs backup) | after M-b is clean |
| M-d | Switch reads to L1/L2; keep user-string fallback behind a flag | yes | tests green |
| M-e | Remove `user_id`-based scoping and `tenant_id` | no | after one release cycle |

Unmapped rows (no user, or user with 0 or >1 workspaces) must be **reported, not guessed**. The mapping report (`SHOP_WORKSPACE_MAPPING_REPORT.md`) is the input to stage M-a.

## 6. Background-job contract

```
enqueue(job, tenant: TenantContext)
worker: ctx = revalidate(job.tenant)  # membership must still exist
        if ctx is None: abort + audit
        with ctx: run(job)
```

No job may accept a bare `shop_uid`. The current pattern (`dashboard.py:852-880`) captures `Shop` rows and runs with no context; under the target model this becomes an explicit, validated context.

## 7. What must not be claimed after this design

- Presence of `workspace_id` does not prove isolation — L2/L5 tests do.
- A middleware does not prove isolation — a query-level test does.
- `tenant_id` must not be described as "RLS" unless a policy exists.

## 8. Enforcement points already reusable

`crm_app/workspace_access.py` (untracked) already implements the fail-closed resolver semantics required by L1 — reuse it, do not rewrite it. `resolve_event_workspace_id` is the correct pattern (validate claim → role or None) and should become the single entry point for L1.