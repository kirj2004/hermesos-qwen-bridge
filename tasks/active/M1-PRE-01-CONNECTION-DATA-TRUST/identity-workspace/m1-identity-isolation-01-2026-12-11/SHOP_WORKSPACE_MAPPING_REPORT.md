# Shop → Workspace Mapping Report

**Status: NOT VERIFIED — no data available.** This document records what was checked, what the data would have to show, and the exact read-only procedure that would produce a verified mapping. It deliberately contains no invented rows.

---

## 1. What was checked

| Check | Method | Result |
|---|---|---|
| Local database existence | `ls crm_app/data/*.db` | `crm.db` (614 KB), `test_auth.db`, `test_portal_ws.db`, `test_portal_ws_team.db`, `email_log.db`, `errors.db` |
| Row counts in `crm.db` | `sqlite3` read-only URI (`mode=ro`) | `shops`=0, `users`=0, `workspaces`=0, `memberships`=0, `products`=0, `skus`=0, `marketplace_orders`=0, `marketplace_snapshots`=0. Database file SHA-256 `cddba5bd8c947ebe31f03dd6c8edf5843387b6d30b1081293470849ff4526f94`, mtime 2026-11-24 (unchanged by the read) |
| Schema shape | `sqlite_master` DDL | 45 tables; `shops` has no `workspace_id`; `products`/`marketplace_orders` have nullable `tenant_id` |
| Production data | not authorized | **NOT ACCESSED** |
| Backup / dump files | none in the worktrees under `docs/` or `backup/` that contain shop rows | not found |

Conclusion: **there is no dataset in the authorized scope from which a real mapping can be derived.** Any table of "shop → workspace" in this report would be fabricated, so none is given.

## 2. What the mapping must be able to say

| Class | Definition | Required handling |
|---|---|---|
| **PROVEN** | `shop.user_id = 'user_<uid>'` and user `<uid>` exists and has exactly one accessible workspace (owner or accepted member) | map directly |
| **AMBIGUOUS** | user exists but has 0 accessible workspaces, or ≥2 (resolver returns `None` by design — `workspace_access.py:47-50`) | do not map; owner decision required |
| **ORPHAN** | `user_<uid>` where `<uid>` does not exist in `users` (deleted user, synthetic id, legacy import) | quarantine; never auto-assign |
| **CONFLICT** | several shops share one `shop_uid` (impossible — unique) or one shop maps to two workspaces by different rules | stop; manual review |

## 3. Read-only procedure that produces a verified mapping

Run only under an explicit authorization naming the database and the read-only mode. Expected output: aggregate counts, no PII.

```sql
-- 1. Structural: does the deployed schema even have a workspace column?
SELECT name FROM pragma_table_info('shops') WHERE name = 'workspace_id';   -- expect 0 rows today

-- 2. Owner strings that do not resolve to a real user  (ORPHAN candidates)
SELECT COUNT(*) FROM shops s
WHERE s.user_id LIKE 'user_%'
  AND CAST(substr(s.user_id, 6) AS INTEGER) NOT IN (SELECT id FROM users);

-- 3. Users owning shops who have zero accessible workspaces  (AMBIGUOUS -> 0)
--    accessible = accepted membership OR owned workspace
SELECT COUNT(DISTINCT s.user_id) FROM shops s
JOIN users u ON u.id = CAST(substr(s.user_id, 6) AS INTEGER)
WHERE NOT EXISTS (
  SELECT 1 FROM memberships m WHERE m.user_id = u.id AND m.accepted_at IS NOT NULL
) AND NOT EXISTS (
  SELECT 1 FROM workspaces w WHERE w.owner_id = u.id
);

-- 4. Users owning shops with more than one accessible workspace  (AMBIGUOUS -> >1)
SELECT COUNT(*) FROM (
  SELECT u.id FROM users u
  WHERE (SELECT COUNT(*) FROM memberships m WHERE m.user_id = u.id AND m.accepted_at IS NOT NULL)
      + (SELECT COUNT(*) FROM workspaces w WHERE w.owner_id = u.id) > 1
) ;

-- 5. Distribution, aggregate only
SELECT marketplace, status, COUNT(*) FROM shops GROUP BY marketplace, status;
SELECT COUNT(*) FROM shops WHERE deleted_at IS NOT NULL;
```

Acceptance for stage M-a of the migration: classes 2–4 report **0 rows**, or every non-zero row is listed in an Owner-approved exception sheet.

## 4. What is already known without data

- `Shop.user_id` is written as `f"user_{user.id}"` at connect (`portal_onboarding.py:162`), `shop_store.save_shop` stores it verbatim (`shop_store.py:227`), and 23 handlers compare against the same format. The format is therefore consistent **by convention**; nothing enforces it (no CHECK constraint, no FK).
- `Shop.user_id` is a `VARCHAR(64)`, not an integer FK. A typo or a legacy writer would silently create a shop invisible to every user — and invisible to every tenant filter.
- The resolver refuses ambiguity by design (`get_membership_role` → `None`, `resolve_default_workspace_id` → `None`), so the multi-workspace class is *expected* in a maturing account base and must be handled explicitly, not by "pick the first".

## 5. Recommendation

1. Before any schema change, run §3 under authorization and file the counts as evidence.
2. If ORPHAN count > 0, decide policy: quarantine table vs soft-delete; never re-assign automatically.
3. If AMBIGUOUS > 0, those shops need an explicit owner: the seller chooses on next login, or an admin tool assigns — either way it is a product decision, not a migration shortcut.
4. Only then proceed to `shops.workspace_id` (target stage M-a).