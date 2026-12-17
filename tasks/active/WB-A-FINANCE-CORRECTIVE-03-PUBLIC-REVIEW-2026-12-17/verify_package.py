#!/usr/bin/env python3
"""CORRECTIVE-03 package verifier — fail closed, standard library only.

Verifies manifest/PIN, all payload files, no extra files, required deliverables,
changed-file hashes against working tree and before_code, [SOURCE_LOG_NOT_PUBLISHED:result] claims,
historical package preservation, held-out/transfer seals, B3/B5 row counts,
secret scan, and writes PACKAGE_INTEGRITY.csv / VERIFY_RESULTS.json / logs.
Exit 0 only on fully passed verification; 1 on check failure; 2 on unexpected error.
"""
from __future__ import annotations

import csv
import hashlib
import json
import platform
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

PKG = Path(__file__).resolve().parent
REPO = PKG.parents[2]
SA = PKG.parent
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
    "B3_RECONCILIATION.csv",
    "B4_SCHEMA_VALIDATION.md",
    "B5_PERMISSION_MATRIX.md",
    "B5_PERMISSION_MATRIX.csv",
    "HELD_OUT_TRANSFER_RECONCILIATION.md",
    "TEST_RESULTS.md",
    "REGRESSION_RESULTS.md",
    "KIR67_68_69_70_ACCEPTANCE_MATRIX.md",
    "SOURCE_TO_EVIDENCE.csv",
    "FINDINGS_DISPOSITION.csv",
    "CHANGED_FILES.csv",
    "ENVIRONMENT_AND_GIT_STATE.txt",
    "COMMANDS_AND_LOGS.md",
    "MANIFEST.sha256",
    "MANIFEST_PIN.txt",
    "HANDOFF_EXE001.md",
    "REVIEW_REQUEST.md",
    "[SOURCE_LOG_NOT_PUBLISHED:test_wb_a_kir70_corrective03.log]",
    "[SOURCE_LOG_NOT_PUBLISHED:test_wb_a_kir70_corrective02.log]",
    "[SOURCE_LOG_NOT_PUBLISHED:test_wb_a_corrective03_heldout.log]",
    "[SOURCE_LOG_NOT_PUBLISHED:test_wb_a_corrective03_transfer.log]",
    "[SOURCE_LOG_NOT_PUBLISHED:wb_a_full_regression.log]",
    "[SOURCE_LOG_NOT_PUBLISHED:b4_schema_validation_stdout.log]",
    "[SOURCE_LOG_NOT_PUBLISHED:b4_missing_dependency_stdout.log]",
]
HISTORICAL_PINS = {
    "WB-A-KIR70-INDEPENDENT-REVIEW-2026-12-15": "41d3dd65526e2830be67ae8eba34b3868a1cddb3a9c1e42d03ffac7392b4653f",
    "WB-A-FINANCE-KIR70-CORRECTIVE-01-2026-12-15": "2e68924d0262f3b20ab86385f01c2fcb348fef6b66e4ad5c330e179011e3a8f7",
    "WB-A-FINANCE-KIR70-CORRECTIVE-02-2026-12-15": "61329dded2b6f6bd8f3d3da05e7237dcb1d5c0c7036eadbfc843c40c06e6915e",
    "WB-A-FINANCE-KIR70-A1-FOLLOWUP-2026-12-15": "9fd60f0211871cdb394a09c4d236837c912194d36040da3bdb926cd25c2653b0",
    "WB-A-FINANCE-CLOSE-04-2026-12-15": "44b4ad62b19f158719e8bdd52b6add2d84875f00e2ba484bdabcbd183b989e7c",
}
REVIEW_PRIMARY_SHA = "e40b5064c2894195fbc0819c30bfc06ef4fc1d131f874c878508e2775696d221"
SECRET_PATTERNS = {
    "private_key_header": re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----"),
    "aws_access_key_like": re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    "github_token_like": re.compile(r"\bgh[pousr]_[A-Za-z0-9_]{30,}\b"),
    "slack_token_like": re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"),
    "sk_token_like": re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b"),
    "jwt_like": re.compile(r"\beyJ[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{8,}\b"),
    "authorization_literal": re.compile(
        r"""authorization\s*["']?\s*[:=]\s*["'](?:bearer\s+)?[A-Za-z0-9._-]{24,}["']""",
        re.IGNORECASE,
    ),
}


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def is_excluded(rel: str) -> bool:
    if rel in EXCLUDED_EXACT:
        return True
    return any(part in {"__pycache__", ".pytest_cache"} for part in Path(rel).parts)


def main() -> int:
    checks: list[dict] = []
    errors: list[str] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})
        if not ok:
            errors.append(f"{name}: {detail}")

    # manifest / PIN
    manifest_path = PKG / "MANIFEST.sha256"
    pin_path = PKG / "MANIFEST_PIN.txt"
    manifest_entries: dict[str, str] = {}
    if manifest_path.is_file():
        for line in manifest_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            parts = line.strip().split(None, 1)
            if len(parts) != 2:
                errors.append("malformed manifest line")
                continue
            digest, rel = parts
            rel = rel.lstrip("*").strip()
            if rel in manifest_entries:
                errors.append(f"duplicate manifest entry: {rel}")
            manifest_entries[rel] = digest
    check("manifest_present", bool(manifest_entries), f"entries={len(manifest_entries)}")
    check("manifest_pin_present_and_matches",
          manifest_path.is_file() and pin_path.is_file()
          and sha(manifest_path) == pin_path.read_text(encoding="utf-8").strip(),
          "PIN must equal sha256(MANIFEST.sha256)")

    mismatched = []
    for rel, expected in manifest_entries.items():
        fp = PKG / rel
        if not fp.is_file():
            mismatched.append(f"missing:{rel}")
        elif sha(fp) != expected:
            mismatched.append(f"hash:{rel}")
    check("manifest_all_files_match", not mismatched, ";".join(mismatched[:20]))

    actual_payload = {
        p.relative_to(PKG).as_posix()
        for p in PKG.rglob("*")
        if p.is_file() and not is_excluded(p.relative_to(PKG).as_posix())
    }
    extra = sorted(actual_payload - set(manifest_entries))
    check("no_unmanifested_payload_files", not extra, ";".join(extra[:20]))

    missing_req = [r for r in REQUIRED if not (PKG / r).is_file()]
    check("required_files_present", not missing_req, ";".join(missing_req))

    # [SOURCE_LOG_NOT_PUBLISHED:results] expected
    def log_has(rel: str, needle: str) -> bool:
        p = PKG / rel
        return p.is_file() and needle in p.read_text(encoding="utf-8", errors="replace")

    check("targeted_37_passed", log_has("[SOURCE_LOG_NOT_PUBLISHED:test_wb_a_kir70_corrective03.log]", "37 passed"))
    check("corrective02_19_passed", log_has("[SOURCE_LOG_NOT_PUBLISHED:test_wb_a_kir70_corrective02.log]", "19 passed"))
    check("heldout_4_passed", log_has("[SOURCE_LOG_NOT_PUBLISHED:test_wb_a_corrective03_heldout.log]", "4 passed"))
    check("transfer_2_passed", log_has("[SOURCE_LOG_NOT_PUBLISHED:test_wb_a_corrective03_transfer.log]", "2 passed"))
    check("full_regression_170_passed", log_has("[SOURCE_LOG_NOT_PUBLISHED:wb_a_full_regression.log]", "170 passed"))
    check("full_regression_no_failed", not log_has("[SOURCE_LOG_NOT_PUBLISHED:wb_a_full_regression.log]", "failed"))
    check("b4_35_valid", log_has("[SOURCE_LOG_NOT_PUBLISHED:b4_schema_validation_stdout.log]", '"records_valid": 35'))
    check("b4_exit_zero", (PKG / "[SOURCE_LOG_NOT_PUBLISHED:b4_schema_validation_exit_code.txt]").is_file()
          and (PKG / "[SOURCE_LOG_NOT_PUBLISHED:b4_schema_validation_exit_code.txt]").read_text().strip() == "0")
    check("b4_missing_dependency_fail_closed", log_has("[SOURCE_LOG_NOT_PUBLISHED:b4_missing_dependency_stdout.log]", "jsonschema_not_installed")
          and (PKG / "[SOURCE_LOG_NOT_PUBLISHED:b4_missing_dependency_exit_code.txt]").is_file()
          and (PKG / "[SOURCE_LOG_NOT_PUBLISHED:b4_missing_dependency_exit_code.txt]").read_text().strip() == "2")
    check("transfer_first_run_preserved", log_has("[SOURCE_LOG_NOT_PUBLISHED:transfer_retest_corrective03_first_run.log]", "2 failed"))

    # changed files and before/final hashes
    with open(PKG / "CHANGED_FILES.csv", encoding="utf-8", newline="") as f:
        changed = list(csv.DictReader(f))
    check("changed_files_rows", len(changed) == 11, f"rows={len(changed)}")
    bad_changed = []
    for row in changed:
        repo_p = REPO / row["path"]
        pkg_copy = PKG / row["package_copy"]
        if not repo_p.is_file() or sha(repo_p) != row["after_sha256"]:
            bad_changed.append(f"working:{row['path']}")
        if not pkg_copy.is_file() or sha(pkg_copy) != row["after_sha256"]:
            bad_changed.append(f"final_copy:{row['path']}")
        if row["change_type"] == "modified":
            bc = PKG / "before_code" / row["path"]
            if not bc.is_file() or sha(bc) != row["before_sha256"]:
                bad_changed.append(f"before:{row['path']}")
    check("changed_file_hashes_match_working_and_backups", not bad_changed, ";".join(bad_changed[:20]))

    # B3/B5 rows
    with open(PKG / "B3_RECONCILIATION.csv", encoding="utf-8", newline="") as f:
        b3 = list(csv.DictReader(f))
    with open(PKG / "B5_PERMISSION_MATRIX.csv", encoding="utf-8", newline="") as f:
        b5 = list(csv.DictReader(f))
    check("b3_rows_35_unique", len(b3) == 35 and len({r["Method"] for r in b3}) == 35)
    check("b5_rows_35_unique", len(b5) == 35 and len({r["Operation"] for r in b5}) == 35)
    check("b3_all_reconciled", all("RECONCILED" in r["Reconciliation result"] for r in b3))
    check("b5_budget_prohibited_no_call",
          any(r["Operation"] == "postV1BudgetDeposit"
              and "called_in_kir70=False" in r["Execution status"]
              and "prohibited" in r["Final disposition"].lower()
              for r in b5))

    # historical packages unchanged
    hist_bad = []
    for name, pin in HISTORICAL_PINS.items():
        hp = SA / name
        mp = hp / "MANIFEST.sha256"
        if not mp.is_file() or sha(mp) != pin:
            hist_bad.append(f"pin:{name}")
            continue
        for line in mp.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            d, rel = line.strip().split(None, 1)
            fp = hp / rel.lstrip("*").strip()
            if not fp.is_file() or sha(fp) != d:
                hist_bad.append(f"hash:{name}:{rel}")
    check("historical_packages_untouched", not hist_bad, ";".join(hist_bad[:10]))
    rp = SA / "WB-A-KIR70-INDEPENDENT-REVIEW-2026-12-15" / "FINAL_INDEPENDENT_REVIEW.md"
    check("review_primary_report_sha", rp.is_file() and sha(rp) == REVIEW_PRIMARY_SHA)

    # held-out/transfer seals
    pred = json.loads((PKG / "held_out/EXE001_CORRECTIVE03_HELDOUT_PREDICTION.json").read_text(encoding="utf-8"))
    held_sha = sha(PKG / "held_out/test_wb_a_corrective03_heldout.py")
    check("heldout_prediction_sealed", pred.get("status") == "SEALED_BEFORE_TEST_SOURCE_CREATION"
          and bool(pred.get("written_at_utc")), str(pred.get("written_at_utc")))
    check("heldout_test_copy_matches_sha_file",
          held_sha == (PKG / "held_out/EXE001_CORRECTIVE03_HELDOUT_TEST_SHA256.txt").read_text(encoding="utf-8").split()[0],
          held_sha)
    check("heldout_repo_test_matches_copy", sha(REPO / "tests/test_wb_a_corrective03_heldout.py") == held_sha)
    tpred = json.loads((PKG / "transfer/EXE001_CORRECTIVE03_TRANSFER_RETEST_PREDICTION.json").read_text(encoding="utf-8"))
    trans_sha = sha(PKG / "transfer/test_wb_a_corrective03_transfer.py")
    check("transfer_prediction_present", bool(tpred.get("written_at_utc")))
    check("transfer_repo_test_matches_copy", sha(REPO / "tests/test_wb_a_corrective03_transfer.py") == trans_sha)

    # secret scan over manifest payload
    hits = []
    for rel in sorted(manifest_entries):
        fp = PKG / rel
        if not fp.is_file():
            continue
        try:
            text = fp.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue
        for pname, pat in SECRET_PATTERNS.items():
            if pat.search(text):
                hits.append({"file": rel, "pattern": pname})
    check("secret_scan_no_hits", not hits, json.dumps(hits[:10], ensure_ascii=False))

    # git boundary evidence
    env_text = (PKG / "ENVIRONMENT_AND_GIT_STATE.txt").read_text(encoding="utf-8") if (PKG / "ENVIRONMENT_AND_GIT_STATE.txt").is_file() else ""
    check("no_git_mutation_declared", "git_operations_performed=none" in env_text)
    check("no_live_api_declared", "live_api_calls_in_corrective03=none" in env_text)

    failed = [c for c in checks if not c["ok"]]
    result = "PASS" if not failed else "FAIL"

    # PACKAGE_INTEGRITY.csv (excluded self-referential output)
    all_files = sorted(
        p.relative_to(PKG).as_posix()
        for p in PKG.rglob("*")
        if p.is_file() and p.relative_to(PKG).as_posix() != "PACKAGE_INTEGRITY.csv"
    )
    integrity_rows = []
    for rel in all_files:
        fp = PKG / rel
        in_manifest = rel in manifest_entries
        if in_manifest:
            vres = "MATCH" if sha(fp) == manifest_entries[rel] else "MISMATCH"
        else:
            vres = "EXCLUDED_VERIFIER_OR_REPORT_OUTPUT"
        integrity_rows.append({"path": rel, "sha256": sha(fp), "in_manifest": in_manifest, "verification_result": vres})
    integrity_rows.append({
        "path": "PACKAGE_INTEGRITY.csv",
        "sha256": "SELF_REFERENTIAL_NOT_HASHED",
        "in_manifest": False,
        "verification_result": "SELF_REPORT_EXCLUDED_FROM_MANIFEST_AND_SELF_HASH",
    })
    with open(PKG / "PACKAGE_INTEGRITY.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["path", "sha256", "in_manifest", "verification_result"])
        w.writeheader()
        w.writerows(integrity_rows)

    now = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    out = {
        "result": result,
        "task": "KIR-70-CORRECTIVE-03",
        "verified_at_utc": now,
        "python": platform.python_version(),
        "platform": platform.platform(),
        "checks_total": len(checks),
        "checks_passed": len(checks) - len(failed),
        "checks_failed": len(failed),
        "manifest_entries": len(manifest_entries),
        "manifest_pin": pin_path.read_text(encoding="utf-8").strip() if pin_path.is_file() else None,
        "checks": checks,
        "secret_scan_hits": hits,
        "errors": errors,
        "independent_review_status": "PENDING",
        "owner_acceptance_claimed": False,
        "terminal_result": "READY_FOR_FINAL_INDEPENDENT_REVIEW" if result == "PASS" else "FAIL",
    }
    (PKG / "VERIFY_RESULTS.json").write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    logs = PKG / "logs"
    logs.mkdir(exist_ok=True)
    (logs / "manifest_check.log").write_text(
        f"manifest_entries={len(manifest_entries)}\npin={out['manifest_pin']}\nresult={result}\n",
        encoding="utf-8",
    )
    (logs / "secret_scan.log").write_text(
        json.dumps({"result": "PASS" if not hits else "FAIL", "hits": hits}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (logs / "verify_package.log").write_text(
        "\n".join(f"{'PASS' if c['ok'] else 'FAIL'} {c['name']} {c['detail']}" for c in checks) + f"\nRESULT={result}\n",
        encoding="utf-8",
    )

    # Final PACKAGE_INTEGRITY.csv: list every package file, including verifier outputs,
    # with manifest membership and verification result (self row is not self-hashed).
    all_files_final = sorted(
        p.relative_to(PKG).as_posix()
        for p in PKG.rglob("*")
        if p.is_file() and p.relative_to(PKG).as_posix() != "PACKAGE_INTEGRITY.csv"
    )
    integrity_rows = []
    for rel in all_files_final:
        fp = PKG / rel
        in_manifest = rel in manifest_entries
        if in_manifest:
            vres = "MATCH" if sha(fp) == manifest_entries[rel] else "MISMATCH"
        elif rel in EXCLUDED_EXACT:
            vres = "EXCLUDED_VERIFIER_OR_REPORT_OUTPUT"
        else:
            vres = "NOT_IN_MANIFEST_FAIL"
        integrity_rows.append({"path": rel, "sha256": sha(fp), "in_manifest": in_manifest, "verification_result": vres})
    integrity_rows.append({
        "path": "PACKAGE_INTEGRITY.csv",
        "sha256": "SELF_REFERENTIAL_NOT_HASHED",
        "in_manifest": False,
        "verification_result": "SELF_REPORT_EXCLUDED_FROM_MANIFEST_AND_SELF_HASH",
    })
    with open(PKG / "PACKAGE_INTEGRITY.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["path", "sha256", "in_manifest", "verification_result"])
        w.writeheader()
        w.writerows(integrity_rows)

    print(f"RESULT={result} checks={len(checks)} passed={len(checks)-len(failed)} failed={len(failed)} pin={out['manifest_pin']}")
    if errors:
        for e in errors:
            print("FAIL:", e)
    return 0 if result == "PASS" else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(f"VERIFIER_UNEXPECTED_ERROR: {type(exc).__name__}: {exc}")
        sys.exit(2)
