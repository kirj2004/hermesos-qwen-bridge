# Source snapshot index and custody

**Document ID:** QWB-M1PRE01-SNAPSHOT-001  
**Snapshot date:** 2026-12-18  
**Total files:** 28 (26 from M0 worktree; 2 from Operations worktree)

## Origins

| Snapshot prefix | Local source | Branch | HEAD | Dirty entries at snapshot | Files |
|---|---|---|---|---:|---:|
| `source_snapshot/M0/`, `test_snapshot/M0/` | `C:\Users\kirj2\.codex\worktrees\m0-summary-pr\m0-seller-summary-2026-12-02` | `codex/m0-api-capability` | `700eb1a0b61d1781e64f100e0940433f67a95acf` | 162 | 26 |
| `source_snapshot/OPS/`, `test_snapshot/OPS/` | `C:\ПРОЕКТЫ\HermesOS\operations` | `work/p0-5-r9-egress-control-2026-11-24` | `4c7fa3b8f8e44462ae0874af3bb379e72ebb210e` | 695 | 2 |

The original M1 crosswalk was generated 2026-12-11 and recorded dirty counts 161 / 585. Current counts were rechecked 2026-12-18. The 28 selected file hashes still match the crosswalk exactly.

## Included files

The authoritative path, purpose, criteria, SHA-256, line count and Git state for every file are recorded in `baseline/m1-pre-01-2026-12-11/M1_IMPLEMENTATION_TEST_CROSSWALK.csv`.

- `source_snapshot/M0/`: 13 implementation files — onboarding, DB models, sync pipeline, dashboard, fulfillment, subscription, onboarding API, shop storage, rate limiter, Ozon/Yandex clients.
- `source_snapshot/OPS/`: `crm_app/workspace_access.py` — untracked fail-closed workspace resolver candidate.
- `test_snapshot/M0/`: 13 test files — onboarding, sync, freshness, retry, order normalization, identity, fulfillment and adapters.
- `test_snapshot/OPS/`: `tests/test_workspace_access.py` — untracked resolver tests.

## Integrity and limitations

- Local SHA-256 of all 28 files matched the original crosswalk (28/28) during the 2026-12-18 read-only check.
- High-confidence scan for JWT, AWS access key, GitHub token, OpenAI key and long Bearer-token patterns found 0 matches across these 28 files. This is a bounded pattern scan, not exhaustive secret detection.
- The Operations resolver and its test are untracked candidate files; they are not canonical, committed or integrated.
- The source snapshots are copies of dirty working-tree content. They are not identical by definition to the Git HEAD files and must not be described as canonical code.
- Test files are source artifacts only. No tests were run for this package.
- No secrets, seller/customer records, database files, production payloads, local logs, environment files or DPAPI material are included.

Qwen should cite the exact snapshot path and the SHA-256 in the crosswalk for every source-based claim.
