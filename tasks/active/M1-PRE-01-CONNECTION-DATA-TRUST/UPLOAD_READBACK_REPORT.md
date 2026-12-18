# M1-PRE-01 publication readback report

**Date:** 2026-12-18  
**Branch:** `review/m1-pre-01-connection-data-trust-2026-12-18`  
**Status:** PUBLISHED / READBACK VERIFIED FOR INCLUDED ARTIFACTS

## Readback results

| Group | Files | Readback |
|---|---:|---|
| Core task/context documents | 5 | Pending final root-package check |
| Existing M1-PRE-01 baseline | 11 | 11/11 exact text readback |
| Selected identity/workspace documents | 16 | 16/16 exact text readback |
| Source/test snapshots | 28 | 28/28 exact text readback |
| **Total before this report/manifest** | **60** | **55/55 exact; 5 core docs to verify** |

For all 28 source/test snapshots, the uploaded GitHub content was fetched again and compared byte-for-byte at the returned text-string level with the local read result. All 28 matched exactly. The source files' local SHA-256 values had separately matched the original M1 crosswalk (28/28).

The original local M1-PRE-01 package manifest was re-verified on 2026-12-18: 9/9 OK. The original identity/workspace package manifest was re-verified: 21/21 OK. The public derivative deliberately excludes the raw threat model and raw DDL probe material; it does not claim the original 21-file package was copied in full.

## Source and security limits

- The source snapshots come from dirty local worktrees; they are not canonical merged source.
- `crm_app/workspace_access.py` and `tests/test_workspace_access.py` are untracked candidate files.
- A bounded high-confidence scan of the 28 selected source/test files found no JWT, AWS access-key, GitHub-token, OpenAI-key or long Bearer-token pattern matches. This is not exhaustive DLP certification.
- No credentials, seller/customer data, production payloads, database files, environment files, DPAPI material or raw operational logs were published.
- No tests were run, no marketplace API calls were made, and no canonical HermesOS source, Notion or Linear record was modified.

The remaining five core task/context files are to be checked by the final package readback before dispatch. Qwen raw-file access remains NOT VERIFIED until Qwen confirms it.
