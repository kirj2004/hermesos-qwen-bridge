# Public Document Rules

- **Document ID:** QWB-POLICY-001
- **Version:** 1.0.0
- **Status:** PUBLISHED

## Publication gate

A file may be added only after explicit owner approval for public release. A file's presence in a private source system, or its usefulness to Qwen, is not publication approval.

## Prohibited content

Never publish:
- API keys, tokens, passwords, private keys, cookies, session material or credential fingerprints;
- personal data, customer/seller records, marketplace account data or confidential commercial information;
- raw production responses unless specifically sanitized and approved;
- internal hostnames, network maps, security controls or exploitable configuration;
- unreviewed exports from private repositories or workspaces;
- information whose public release rights or provenance are unclear.

## Required metadata

Every substantive document must state:
- unique document ID;
- project and scope;
- title and version;
- publication/update date;
- status;
- source/provenance and source revision where safe to disclose;
- intended audience/use;
- limitations and supersession pointer, if applicable.

## Evidence and redaction

Prefer synthetic examples. If evidence summaries are approved, remove secrets, direct identifiers and unnecessary account details. Preserve enough provenance to reproduce the reasoning without exposing protected data.

## Change control

- Do not overwrite or delete published records silently.
- Supersede by a new version and record the change in CHANGELOG.md and MANIFEST.json.
- Keep the original source of truth in its designated system.
- A public bridge commit proves only that a file was published; it does not prove technical correctness or owner acceptance of its claims.
