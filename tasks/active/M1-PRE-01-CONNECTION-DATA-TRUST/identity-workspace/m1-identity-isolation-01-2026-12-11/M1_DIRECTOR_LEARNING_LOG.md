# M1 — Director Learning Log (LEARN → APPLY → TEST → FIX → RETEST → EVIDENCE → HANDOFF)

This is the practical cycle behind `m1-identity-isolation-01`. For each area: what I studied, the source I actually used, where it was applied in HermesOS, the architectural conclusion, how it is testable, what the independent specialist said, and what I changed after review.

---

## 1. Multi-tenant data architecture

- **Studied:** tenant key placement, denormalised tenant columns, fail-closed resolution, revocation windows.
- **Source used:** HermesOS code (`db.py`, `workspace_access.py`, `auth.py`) + Security Architect standards (loaded prompt, not a fetched document).
- **Applied:** established that HermesOS runs two parallel tenancy systems (`user_<id>` string for marketplace; `workspaces` for feed/audit/events) with **no join key**.
- **Conclusion:** a tenant column is not isolation. Isolation is a query invariant. `tenant_id` here is decorative — nullable, written once, never compared.
- **Testable by:** TI-06, TI-08, TI-12 (deny on missing context; route inventory).
- **Specialist remark:** "Flag anything that only appears secure because a field exists" — the nine items in `THREAT_MODEL.md` §6 came from that instruction.
- **Changed after review:** the endpoint claim was downgraded to REPORTED with denominators.

## 2. Entity identity and canonical data modelling

- **Studied:** difference between card, listing, offer, SKU, barcode; which key is authoritative.
- **Source used:** vendor OpenAPI captures held in the M0 evidence pack (`UpdateMappingDTO.yaml`, `GetMappingDTO.yaml`, `02-items.yaml`, `ozon-seller-official.sanitized.json`).
- **Applied:** mapped every identifier to the table and column that stores it (`PRODUCT_IDENTITY_AS_IS.md` §2–4).
- **Conclusion:** HermesOS conflates card and offer for Yandex and never stores the Ozon variant id. The container model is reusable; the key semantics are wrong for one of three marketplaces.
- **Testable by:** ID-03, ID-06, ID-07 (variant/card counts), ID-14 (no false merge).
- **Specialist remark:** "Every query is scoped to a tenant… never merge without evidence" — adopted as the merge/split rules in `PRODUCT_IDENTITY_TARGET.md` §7.
- **Changed after review:** "impossible to backfill" corrected — `marketSku` exists in `OrdersStatsItemDTO.yaml`, a non-ingested endpoint.

## 3. Marketplace product identity (domain)

- **Studied:** WB `nmID`/`chrtID`/barcode; Ozon `product_id`/`sku`/`offer_id`; Yandex `marketSku`/`cardId`/`offerId`.
- **Source used:** the vendor schemas themselves — not field names.
- **Applied:** proved that `cardId` appears **0 times** in code while the vendor schema defines it as the card id; that `offerId` is written to both `external_id` and `vendor_code`.
- **Conclusion:** for Yandex, every variant becomes a card. This is the highest-impact identity defect in the product, and it silently corrupts any per-card analysis.
- **Testable by:** ID-03 with a real 3-variant fixture; ID-17 for offer reuse.
- **Specialist remark:** the collision matrix forced me to state which keys are *mutable* (seller articles) versus *platform* (card ids) — that distinction drives the alias table.
- **Changed after review:** added WB `chrtID` to the variant key discussion even though it is currently unused.

## 4. Database constraints and referential integrity

- **Studied:** what the DDL actually enforces versus what the ORM declares.
- **Source used:** `sqlite_master` DDL read-only from `crm_app/data/crm.db`; `PRAGMA foreign_key_list`, `PRAGMA index_list`.
- **Applied:** 13 insert probes against the deployed DDL in a temp DB.
- **Conclusion:** three real holes — `marketplace_orders` has **no FK**; `marketplace_snapshots` uniqueness is a non-unique index; `tenant_id` is nullable everywhere. All three are invisible in the ORM declaration.
- **Testable by:** ID-18 (duplicate snapshot), TI-21 (ghost `shop_uid`), plus the DDL smoke itself as a regression check.
- **Specialist remark:** Reality Checker: "copied DDL ≠ deployed schema; rename to SYNTHETIC SMOKE" — accepted.
- **Changed after review:** relabelled from "SYNTHETIC TESTED" to "SYNTHETIC DDL SMOKE"; probe assertions written out so they can be re-run.

## 5. Authorization versus authentication

- **Studied:** where identity ends and permission begins; IDOR patterns; 403 vs 404 as an information channel.
- **Source used:** code (`api/auth.py`, `permissions.py`, `workspace_access.py`) + Security Architect checklist.
- **Applied:** classified all 180 routes; verified that every by-id object access checks ownership, and that two handlers deliberately return 404 to avoid enumeration while `_shop_exists_any_owner` returns 403 (inconsistent).
- **Conclusion:** authentication is solid (signature, expiry, password-change invalidation); authorization is correct where written but not guaranteed anywhere.
- **Testable by:** TI-01…TI-05, TI-22.
- **Specialist remark:** its top finding (IDOR) was wrong — and that is itself the lesson: a specialist reasons from your facts; if you hand it a wrong fact, it returns a confident wrong finding.
- **Changed after review:** added the 403/404 inconsistency to the threat model.

## 6. Tenant context propagation

- **Studied:** how context survives from request to background work.
- **Source used:** `dashboard.py:852-880`, `sync.py`, `recommendations.py` background scans.
- **Applied:** traced the `wid` claim from issuance to consumption and found it is validated only on the site-event path.
- **Conclusion:** context propagation is object-passing, not a contract — nothing revalidates at the boundary where it matters.
- **Testable by:** TI-09, TI-19.
- **Specialist remark:** "Request → background task: scope yes, revocation no."
- **Changed after review:** the target architecture gained an explicit job contract (§6 of `WORKSPACE_ISOLATION_TARGET.md`).

## 7. Threat modelling

- **Studied:** STRIDE applied to a data path rather than to components.
- **Source used:** Security Architect framework + my own code facts.
- **Applied:** produced trust boundaries with an explicit "fails closed?" column — the most useful column in the whole package.
- **Conclusion:** the system fails closed on the attacks it implements and fails open on the attack class of "a developer forgot a filter".
- **Testable by:** the 22 negative scenarios.
- **Specialist remark:** "What happens when this fails?" reframed background tasks as a revocation problem, not a performance problem.
- **Changed after review:** ranked escape paths with exploitability instead of listing them alphabetically.

## 8. Negative security testing

- **Studied:** how to write a test that fails when a control is removed, not one that passes because a field exists.
- **Source used:** specialist checklist + existing HermesOS tests as a baseline of what is already covered.
- **Applied:** 22 scenarios, each with precondition → expected safe behaviour → PASS criterion, plus the existing coverage column.
- **Conclusion:** the current suite proves the shop list and the resolver; it does not prove object access. That is the single most valuable gap to close.
- **Testable by:** itself — the CSV is the test plan.
- **Specialist remark:** "Write the failing test first" — each scenario is written as a denial, so the first run must fail today for the ones marked `missing_test`.
- **Changed after review:** added TI-21 (ghost `shop_uid`) and TI-22 (oracle) from findings.

## 9. Migration safety

- **Studied:** SQLite table rebuild costs, additive-first sequencing, dual-read, reversibility.
- **Source used:** the DDL itself (no ALTER for constraints), Database Reliability Engineer standards (loaded but not delegated).
- **Applied:** designed a six-stage migration with a shadow-read stage, and a hard rule that `workspace_id`, snapshot dedupe and order FK never ride in one release.
- **Conclusion:** the risk is not the schema change, it is doing three schema changes at once on a database that rebuilds tables for each.
- **Testable by:** migration dry-run test (exists: `tests/test_migrations.py`, `test_migrations_drift.py`, `test_workspace_migration_dryrun.py`) — **not run here**.
- **Specialist remark:** "Prove the restore, rehearse the failover" — applied as the backup-before-rebuild gate.
- **Changed after review:** the sequence now forbids combining P0-2, P0-4 and P2-1.

## 10. Independent technical review

- **Studied:** how to use a specialist as a challenger, not an oracle.
- **Source used:** three Agency specialists, each with a bounded fact set.
- **Applied:** recorded every recommendation with accept/reject and reason (`INDEPENDENT_REVIEW.md`).
- **Conclusion:** review is only useful if you verify it. One headline finding was fabricated by inference and withdrawn; one real gap (snapshot uniqueness) was found only because the specialist asked "is that index actually unique?".
- **Testable by:** re-running the same fact set through a different specialist and comparing.
- **Changed after review:** package claims carry `VERIFIED` / `REPORTED` / `NOT RUN` labels with denominators.

---

## Cost, rework, retest

| Item | Value |
|---|---|
| Specialist delegations | 3 (security, identity, reality) — 1 API call each, ~56 s total |
| Model/provider | main route, deepseek-flash |
| Cost | **not measured** — no usage baseline was taken before the work |
| Rework after review | 6 documents edited, 1 finding withdrawn, 1 label corrected, 1 claim strengthened |
| Tests executed against the application | **0** |
| Synthetic checks executed | 13 DDL probes + 1 JSON1 availability check |
| Retest | `sha256sum -c` re-run after every edit; final result in `VERIFY.txt` |

## Skill gaps observed

1. No existing skill covers "identity audit across three vendor contracts" — the method used here (contract → table → code → probe) is reusable and worth a skill if this recurs.
2. No skill covers "multi-worktree evidence object" — `execution-claim-verification` assumes one worktree; two divergent copies with 175 uncommitted files is a different problem.
3. No skill covers "how to verify a specialist's claim against code before filing it" — the expensive lesson of this session.

These are described, not created: no skill was installed, per the task boundary.