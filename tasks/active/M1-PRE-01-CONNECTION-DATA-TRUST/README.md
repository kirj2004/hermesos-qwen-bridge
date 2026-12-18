# M1-PRE-01 — Connection & Data Trust parity baseline

**Document ID:** QWB-M1PRE01-README-001  
**Version:** 1.0.0  
**Date:** 2026-12-18  
**Project:** HermesOS only  
**Status:** PUBLISHED / CURATED READ-ONLY REVIEW PACKAGE  
**Linear task:** [KIR-55 — M1-PRE-01 — Connection & Data Trust parity baseline (read-only)](https://linear.app/kirj2004/issue/KIR-55)

## Purpose

This package supplies Qwen with the existing M1 readiness work, the relevant identity/workspace investigation, and the exact selected source/test files referenced by the previous evidence crosswalk. The task is to **revalidate and extend the existing baseline**, not to invent a new architecture or repeat API discovery.

M1 is the next roadmap milestone, but M0 remains OPEN / NOT ACCEPTED and M1 remains NOT STARTED. This is preparation only. It does not start M1 or authorize implementation.

## Read order

1. `QWEN_TASK.md` — exact assignment and limits.
2. `CURRENT_CONTROL_CONTEXT.md` — current product, milestone and M0 dependencies.
3. `SOURCE_SNAPSHOT_INDEX.md` — source revisions, dirty state and snapshot integrity.
4. `baseline/m1-pre-01-2026-12-11/README.md` and `HANDOFF.md`.
5. `baseline/m1-pre-01-2026-12-11/M1_ACCEPTANCE_EVIDENCE_MATRIX.csv`.
6. `baseline/m1-pre-01-2026-12-11/M1_IMPLEMENTATION_TEST_CROSSWALK.csv`.
7. Gap register, Free/Basic dependency map, smallest-safe backlog and learning log.
8. `identity-workspace/` — previous identity and tenant analysis, target proposals and test specifications.
9. `source_snapshot/` and `test_snapshot/` — exact local source/test copies listed in the crosswalk.
10. Owner-approved M0–M8 / Capability Matrix A–R and architecture contracts in the existing REVIEW-01 package; use REVIEW-02 only for current M0 context where relevant.

## What was already done

- Existing KIR-55 package generated on 2026-12-11: 23 criterion/marketplace cells, 28 implementation/test crosswalk rows, 13 evidence gaps, release dependency map and post-M0 backlog.
- Separate identity/workspace package generated on 2026-12-11: identity model, workspace isolation analysis, mapping status, 18 identity test scenarios and 22 tenant-isolation scenarios.
- All original M1-PRE-01 package files passed the original SHA-256 verification (9/9).
- All original identity/workspace package files passed the original SHA-256 verification (21/21).
- The 28 selected local source/test files were re-hashed on 2026-12-18 and matched the SHA-256 values in the original crosswalk (28/28).
- A bounded high-confidence secret-pattern scan of the 28 selected code/test files found no JWT, AWS access-key, GitHub-token, OpenAI-key or long Bearer-token matches. This is not an exhaustive DLP/security certification.

## Source boundaries

The source snapshots are **not canonical GitHub commits**. They are selected working-tree files from two dirty local worktrees:
- M0 API worktree: branch `codex/m0-api-capability`, HEAD `700eb1a0b61d1781e64f100e0940433f67a95acf`, 162 dirty entries at the 2026-12-18 inspection.
- Operations worktree: branch `work/p0-5-r9-egress-control-2026-11-24`, HEAD `4c7fa3b8f8e44462ae0874af3bb379e72ebb210e`, 695 dirty entries at the 2026-12-18 inspection.

The original 2026-12-11 reports recorded 161 and 585 dirty entries respectively. Those counts are historical and superseded by the 2026-12-18 inventory. The selected file hashes still match the original crosswalk. Two Operations files (`crm_app/workspace_access.py` and `tests/test_workspace_access.py`) are untracked candidate files.

## Publication and limitations

- Public, curated, non-canonical derivative. No raw seller/customer data, credentials, database files, production responses, logs, environment files or DPAPI material are included.
- The detailed raw threat model was not copied into this public package; a sanitized summary is supplied.
- Test source files are included, but tests were **not executed** for this assignment.
- No live marketplace calls, credential reads, DB reads, runtime actions or code changes were performed.
- Qwen's raw-file access is still NOT VERIFIED until Qwen confirms it.
- Publication does not prove correctness, integration, M1 acceptance, M0 closure or production readiness.

## Authority

Owner decisions and the canonical HermesOS repository remain authoritative. If this package conflicts with current Linear/Notion controls or the canonical source, report the discrepancy and do not silently resolve it.
