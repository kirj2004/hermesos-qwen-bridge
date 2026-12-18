# Workspace / Tenant Isolation — AS-IS

**Revisions:** OPS `4c7fa3b` (585 dirty, includes the untracked workspace resolver) · M0 `700eb1a`

---

## 1. The chain that actually exists

The documented path is `User → Workspace → Shop → Marketplace data`. The implemented path is:

```
User ──(JWT sub)──> handlers ──(string compare)──> Shop.user_id = 'user_<id>' ──> products/skus/orders
  │
  └──(JWT wid)──> user.current_workspace_id ──> site_events / feed / notifications / audit only

Workspace ── Membership ──> (no relation to Shop at all)
```

These are **two parallel tenancy systems with no join key**. Workspace isolation is real for feed/notifications/audit/site-events. Marketplace data isolation is real but is *user-string* isolation, enforced per handler. A user-level string is not a workspace: today one user cannot have two shops with different team members, and a workspace cannot own a shop.

## 2. Schema facts (DDL, read-only from `crm_app/data/crm.db`)

| Fact | Evidence |
|---|---|
| `shops` has **no `workspace_id`** column — in either worktree | DDL lacks the column; `Shop` class body contains no `workspace_id` (`crm_app/db.py:1004`) |
| `workspace_id` exists on `memberships`, `admin_tokens`, `audit_logs`, `site_events` | `db.py:875`, `:907`, `:967`, `:1431` |
| `products.tenant_id`, `marketplace_orders.tenant_id` are `VARCHAR(36) NULL` | DDL; probes P3/P13 ALLOWED |
| No `tenant_id`/`workspace_id` appears in any `WHERE` clause | `grep -rn tenant_id crm_app` → only writes, comments, and reserved-key filters |
| No RLS / policy | no `CREATE POLICY`, no SQLAlchemy row filter; the comment at `db.py:1170` says "RLS" but nothing implements it |
| `marketplace_orders` has **no FK** | `PRAGMA foreign_key_list(marketplace_orders)` → `[]`; probe P10 (ghost `shop_uid`) ALLOWED |
| `products`/`skus` FKs enforced | probes P11, P12 → `FOREIGN KEY constraint failed` |

## 3. Authentication and claims

- Access token TTL 15 min (`crm_app/auth.py:26`), refresh 30 days (`:27`).
- Login/magic-link/refresh mint `wid` via `resolve_default_workspace_id` (`api/auth.py:357-362`, `:539-561`, `:611-616`) — the claim is only issued when the user has exactly one accessible workspace, or a direct owner workspace.
- At consumption the claim is taken at face value: `user.current_workspace_id = payload.get("wid")` (`api/auth.py:319`, `api/dashboard.py:99`, `portal_onboarding.py:106`, `:205`) with **no membership re-check**.
- Only the site-event path validates it: `resolve_event_workspace_id` (`crm_app/site_event_context.py:8-31`) calls `get_membership_role` and returns `None` on 0 or >1 matches — fail-closed.
- The resolver itself (`crm_app/workspace_access.py`, untracked, 82 lines): `_accepted_clause()` accepts accepted membership or owner; `get_membership_role` returns `None` when more than one row matches; `resolve_default_workspace_id` returns `None` when access is ambiguous.

Consequence: a revoked membership keeps the `wid` alive until token expiry, but marketplace data does not consult `wid` at all, so revocation has no marketplace effect — and should not, until shops are workspace-bound.

## 4. Endpoint enforcement — measured

180 routes were enumerated programmatically; 30 touch a shop (`shop_id` / `shop_uid` in path or query). All 30 were then inspected by body:

| Group | Count | Enforcement | Verdict |
|---|---|---|---|
| `modules.py` shop-scoped reads | 4 | `owner_key = f"user_{id}"` filter + explicit re-check (`modules.py:1863-1900`) | enforced |
| `master_products.py` | 4 | owner filter in query, master owner check (`:217-218`, `:229`) | enforced |
| `recommendations.py` | 3 | `_get_owned` compares shop owner (`:206-210`), scan checks `shop.user_id` (`:818-821`) | enforced |
| `integrations.py` / `dashboard.py` / `account.py` / `finance_audit.py` | 8 | `Shop.user_id == f"user_{id}"` in the query | enforced |
| `portal_onboarding.py` sync/status | 2 | `shop.user_id != f"user_{current_user.id}"` → 403 (`:1525`, `:1552`) | enforced |
| `xray.py` steps by run | 1 | `_run_accessible_to_user`, 404 for foreign (anti-enumeration) | enforced |
| `feed.py` events by id | 4 | workspace role + `event.workspace_id == workspace_id` | enforced (workspace layer) |
| `admin/*` | 3 | `verify_credentials` (admin token) only | cross-tenant **by design** |
| `insights.py` | 2 | shop list from `get_shops(user)` then `XRayRun.shop_id.in_(...)` | enforced transitively |
| `subscription.py` checkout | 1 | user-scoped subscription, no shop data | not applicable |

**Result (REPORTED — static screen + manual sample, not exhaustive): no cross-tenant read was found in the audited surface.** Every by-id object access I opened (`xray`, `feed`, `recommendations`, `master_products`, `modules`, `sku_media`) verifies ownership or workspace membership, and the two most common patterns return 404 rather than 403 for foreign objects to avoid enumeration. Denominator and limits: 180 decorated routes, 30 shop-facing, 23 of those filter on `Shop.user_id ==`, 7 use another explicit form; dynamically registered routes and non-decorated dependencies were not enumerated, so this is a sample result, not a proof.

**The risk is structural, not a found bug:** the invariant is enforced 23+ times by hand. Nothing prevents the next handler from forgetting it. There is no scoped repository, no mandatory dependency, no route-level test that enumerates handlers.

## 5. `_shop_exists_any_owner` — a controlled oracle

`modules.py:1835-1849` answers "does this shop id exist for **any** user" to choose 403 vs 404. It returns no data, and it is deliberately used to distinguish "not yours" from "not found". Effect: a valid shop id belonging to someone else is *confirmable* by status code. Low severity, but it contradicts the 404-normalisation used in `xray.py` and `feed.py`.

## 6. Background work

| Path | Context captured | Risk |
|---|---|---|
| `dashboard.py:852-880` — sync all shops | list of `Shop` rows loaded in the request, `run_sync(shop.shop_uid)` per shop with a fresh session | no workspace context; if the shop's owner changes mid-run, the task continues |
| `portal_onboarding.py:1265`, `sync.py:1581`, `recommendations.py` background scans | shop row / db session passed into the task | same |
| APScheduler lifecycle jobs | global, no tenant | not marketplace data |

No task re-validates ownership at start; all rely on the request-time scope.

## 7. What the existing tests cover

| Test | What it proves |
|---|---|
| `tests/test_integrations_tenant_isolation.py` | user A sees only A's shops in the integrations list; `not_connected` never becomes `error`; owner key format |
| `tests/test_workspace_access.py` (6) | pending membership denied; duplicate memberships fail closed; ambiguous multiple workspaces → `None`; owner fallback |
| `tests/test_workspaces.py` (30) | role/permission matrix; workspace CRUD |
| `test_*_tenant_isolation.py` (5 files) | site events / PDN / magic link / phone auth workspace behaviour |

Not covered: cross-tenant denial for **products, orders, finance, reports by id**; NULL `tenant_id` semantics; background-task revocation; route-inventory invariant.

## 8. Honest unknowns

- Whether any production user has a `Shop.user_id` that does not correspond to an existing user — **cannot be determined**: the only local DB has 0 rows and production access is not authorized.
- Whether `wid` can ever be issued for a workspace the user later loses — **partially**: resolver is fail-closed at issuance; revocation window is bounded by the 15-minute access token, but refresh (30 days) re-issues through the same resolver, so revocation takes effect at the next refresh.
- Whether any un-audited route (e.g. added by a future branch) lacks the check — **cannot be determined statically for dynamic routers**; the screen covers decorated routes only.