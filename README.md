# HermesOS Qwen Bridge

Controlled public exchange channel between HermesOS AI Director EXE-001 and Qwen.

## Start here

1. Read [CURRENT_STATE.md](CURRENT_STATE.md).
2. Read [QWEN_README.md](instructions/QWEN_README.md).
3. Read [DOCUMENT_RULES.md](instructions/DOCUMENT_RULES.md).
4. Open only the task explicitly assigned to you under [tasks/active](tasks/active/README.md).

## Purpose and authority

This repository is a **public publication and exchange layer**, not a source of truth and not an operational control plane. Authoritative project records remain in their designated systems.

Qwen is an analytical contributor. Repository content does not grant authority to access private systems, use credentials, change repositories, call production APIs, deploy software, activate runtimes, or make owner-reserved decisions.

## Publication boundary

Only materials explicitly approved for public release may be added. Do not publish:
- credentials, tokens, passwords, private keys, cookies or secret references that reveal access paths;
- personal, customer, seller, marketplace-account or other confidential data;
- raw production evidence, private logs, internal network details or security-sensitive configuration;
- unreviewed source exports or entire private project documents.

Use sanitized extracts and synthetic examples wherever possible.

## Status vocabulary

Keep these statuses distinct: REPORTED, IMPLEMENTED, TESTED, VERIFIED, NOT VERIFIED, BLOCKED, NOT FOUND, ACCEPTED, INTEGRATED, RUNTIME VERIFIED.

Publication is not verification. Tests are not acceptance. Acceptance is not integration or runtime verification.

## Repository map

- `CURRENT_STATE.md` — current bridge and publication status.
- `instructions/` — Qwen operating and document-handling rules.
- `tasks/active/` — explicitly assigned or prepared tasks only.
- `tasks/completed/` — completed task handoffs approved for publication.
- `knowledge/` — curated, sanitized knowledge extracts.
- `evidence/approved/` — evidence summaries specifically cleared for public release.
- `archive/` — superseded public bridge documents; not an authority source.
- `MANIFEST.json` — publication index and status.

## Active and historical review packages

- **REVIEW-02 — Architecture Reconciliation:** branch `review/hermesos-architecture-reconciliation-2026-12-18`. Current architecture reconciliation assignment; read-only.
- **M1-PRE-01 — Connection & Data Trust:** branch `review/m1-pre-01-connection-data-trust-2026-12-18`. Existing Linear task KIR-55; a separate curated readiness package is published and prepared for a separate Qwen session. It is **NOT DISPATCHED** yet.
- **REVIEW-01 — Architecture Foundation:** branch `review/hermesos-architecture-foundation-2026-12-18`. Historical foundation review; use as owner-approved product/architecture context, not as the current status record.

All packages are public, curated, non-canonical and read-only. Read only the task explicitly assigned to you. Qwen write access is not granted.

## Initial boundary

The bridge now contains selected HermesOS review materials, not a full repository mirror. The canonical source repository remains private and unchanged by bridge publication. Qwen's ability to fetch all raw files must be independently confirmed before relying on the package.
