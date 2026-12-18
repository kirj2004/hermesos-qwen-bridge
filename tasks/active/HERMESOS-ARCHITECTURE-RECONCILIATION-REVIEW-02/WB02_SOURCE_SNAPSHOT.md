# WB-02 source snapshot manifest

**Origin:** local worktree `WB-FINANCE-TRUST-BOUNDARY-02-2026-12-18`  
**Branch:** `wb-finance-trust-boundary-02-2026-12-18`  
**Base/HEAD:** `4c7fa3b8f8e44462ae0874af3bb379e72ebb210e`  
**Important:** these are local candidate files, not a canonical commit. The original local tree was dirty. Files were exported through a text reader into GitHub text files; line-ending and trailing-whitespace normalization may have occurred. The SHA-256 values below identify the original local source bytes from the implementer-generated manifest; they are not hashes of the published text exports. Review content statically and do not claim byte-for-byte identity. The files are published for read-only review only.

## Included files and original SHA-256

| Published path | Original path | SHA-256 |
|---|---|---|
| `source_snapshot/wizards/core/wb_finance.py` | `wizards/core/wb_finance.py` | `a24a49993d9b31c77b5c71cf9e9b83d31d10b8ebb9689c679c5a31ac988eccbb` |
| `source_snapshot/wizards/services/finance_overview.py` | `wizards/services/finance_overview.py` | `4e10179f7ad7aae1382bfd3b0286a36a8d3d9d048b6258fabf86aa51cf8624bf` |
| `source_snapshot/wizards/core/wb_finance_offline.py` | `wizards/core/wb_finance_offline.py` | `6dd442d7904b46c56832819b15e687ea2072f0dff8b8d45aa349bb87e641e357` |
| `source_snapshot/crm_app/services/wb_finance_offline_slice.py` | `crm_app/services/wb_finance_offline_slice.py` | `dbd584caaf314811ae9e3f61d9638406d6052d6b55bb26a965c326d7a50c6c01` |
| `source_snapshot/crm_app/api/wb_finance_offline.py` | `crm_app/api/wb_finance_offline.py` | `c6b3815e9b6c6a88bd79f120f5544c83ec76942d5b1bd1c0591e1848862396ed` |
| `source_snapshot/tests/test_wb_finance_trust_boundary.py` | `tests/test_wb_finance_trust_boundary.py` | `c505731fecc001728d0d38472f8caca3233e32e7e604a2b2c87bce74ab8631ac` |
| `source_snapshot/tests/test_wb_finance_offline_slice.py` | `tests/test_wb_finance_offline_slice.py` | `19f58741f9c8d7b854ddb7833954f3b14cd6db9bb5a3ae444703103823ebdef9` |
| `source_snapshot/portal/lib/api/wbFinance.ts` | `portal/lib/api/wbFinance.ts` | `be3f8e35046d074a6b1c2ce2554f123adb0f9d500112a440f3abe1233f485254` |
| `source_snapshot/portal/lib/finance/wbFinanceViewModel.ts` | `portal/lib/finance/wbFinanceViewModel.ts` | `8486413846bb161044229fef7caac4e84f2c8db895af2b109138f64b7269ea58` |
| `source_snapshot/portal/components/finance/WbFinanceClient.tsx` | `portal/components/finance/WbFinanceClient.tsx` | `e7a2366b595bb6c5d756709a720942e89750efd5f1d5843d0658a51de02b3662` |
| `source_snapshot/portal/app/(app)/finance/wb/page.tsx` | `portal/app/(app)/finance/wb/page.tsx` | `8c16b59401c26d5ca2085de0c41dea38c808ac4f68920a38e046bf046abfe0a8` |
| `source_snapshot/portal/tests/e2e/wb-finance.spec.ts` | `portal/tests/e2e/wb-finance.spec.ts` | `b986bb49d81fe10450076877c185b3b63a9814de62c7602f8b4f85eed37456b9` |

The tracked changes to `crm_app/app.py` and `portal/components/layout/Sidebar.tsx` are represented by `source_snapshot/DIFF_TRACKED.patch` (base files are in REVIEW-01). The patch is a text export; the full working tree is not published.

## Excluded

- `wizards/core/wb_credentials.py` is not published because it contains local DPAPI vault-path implementation details. See `CREDENTIAL_PROVIDER_BOUNDARY.md`; do not infer missing credential implementation from this deliberate security exclusion.
- Four copied historical fixture packages (305 files) are excluded.
- Environment files, logs containing local environment details, caches, node_modules, secrets and seller data are excluded.

## Security screening

A limited pattern scan was run over the selected candidate files for common token/private-key/Bearer/credential-assignment patterns. It returned no matches. This is not exhaustive DLP/security certification and does not prove that the entire private worktree is safe to publish.
