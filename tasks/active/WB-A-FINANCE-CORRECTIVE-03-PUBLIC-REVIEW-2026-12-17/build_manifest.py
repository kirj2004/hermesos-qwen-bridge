#!/usr/bin/env python3
"""Build MANIFEST.sha256 and MANIFEST_PIN.txt for CORRECTIVE-03 package.

Excludes self-referential verifier outputs and manifest/PIN/integrity reports.
Fails if a required payload file is missing. Standard library only.
"""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path

PKG = Path(__file__).resolve().parent
EXCLUDED_EXACT = {
    "MANIFEST.sha256",
    "MANIFEST_PIN.txt",
    "VERIFY_RESULTS.json",
    "PACKAGE_INTEGRITY.csv",
    "[SOURCE_LOG_NOT_PUBLISHED:verify_package.log]",
    "[SOURCE_LOG_NOT_PUBLISHED:secret_scan.log]",
    "[SOURCE_LOG_NOT_PUBLISHED:manifest_check.log]",
}
REQUIRED = [
    "FINAL_REPORT.md",
    "A1_FIX.md",
    "A2_FIX.md",
    "B3_RECONCILIATION.md",
    "B4_SCHEMA_VALIDATION.md",
    "B5_PERMISSION_MATRIX.md",
    "HELD_OUT_TRANSFER_RECONCILIATION.md",
    "TEST_RESULTS.md",
    "REGRESSION_RESULTS.md",
    "KIR67_68_69_70_ACCEPTANCE_MATRIX.md",
    "SOURCE_TO_EVIDENCE.csv",
    "FINDINGS_DISPOSITION.csv",
    "CHANGED_FILES.csv",
    "ENVIRONMENT_AND_GIT_STATE.txt",
    "COMMANDS_AND_LOGS.md",
    "HANDOFF_EXE001.md",
    "REVIEW_REQUEST.md",
    "build_manifest.py",
    "verify_package.py",
]


def excluded(rel: str) -> bool:
    if rel in EXCLUDED_EXACT:
        return True
    return any(part in {"__pycache__", ".pytest_cache"} for part in Path(rel).parts)


def main() -> int:
    missing = [rel for rel in REQUIRED if not (PKG / rel).is_file()]
    if missing:
        print("MISSING_REQUIRED:", missing)
        return 1
    entries = []
    for path in sorted(PKG.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(PKG).as_posix()
        if excluded(rel):
            continue
        entries.append((hashlib.sha256(path.read_bytes()).hexdigest(), rel))
    lines = [f"{digest}  {rel}\n" for digest, rel in entries]
    manifest_text = "".join(lines)
    (PKG / "MANIFEST.sha256").write_text(manifest_text, encoding="utf-8", newline="\n")
    pin = hashlib.sha256(manifest_text.encode("utf-8")).hexdigest()
    (PKG / "MANIFEST_PIN.txt").write_text(pin + "\n", encoding="utf-8", newline="\n")
    print(f"manifest_entries={len(entries)} pin={pin}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
