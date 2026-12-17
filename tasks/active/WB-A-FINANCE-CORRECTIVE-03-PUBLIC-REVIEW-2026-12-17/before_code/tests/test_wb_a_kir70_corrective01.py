"""KIR-70-CORRECTIVE-01 B1/B2 adversarial and financial representation tests.

Synthetic values only.  No live API calls, no credentials, no network.
These tests fail closed on the IR-001 defects: paidStorage rows cannot prove
period completeness, and an observed partial sum cannot become an actual total.
"""

from __future__ import annotations

import hashlib
import json
from decimal import Decimal
from pathlib import Path

import pytest
import yaml

from operations.wizards.core import wb_finance as finance

SHA = "c" * 64
TASK = "corrective01-task"
PERIOD = ("2026-12-01", "2026-12-07")
PKG = Path(__file__).resolve().parents[1] / "docs/session_artifacts" / (
    "WB-A-FINANCE-KIR70-CORRECTIVE-01-2026-12-15"
)
ORIGINAL_KIR70 = Path(__file__).resolve().parents[1] / "docs/session_artifacts" / (
    "WB-A-FINANCE-FINAL-CONSOLIDATION-2026-12-15"
)
CLOSE04 = Path(__file__).resolve().parents[1] / "docs/session_artifacts" / (
    "WB-A-FINANCE-CLOSE-04-2026-12-15"
)


def _row(day: int, *, price="0", warehouse="corrective-warehouse", identity=None):
    return {
        "source_row_id": identity or f"c{day}",
        "currency": "RUB",
        "date": f"2026-12-{day:02d}",
        "warehouse": warehouse,
        "warehousePrice": price,
    }


def _week(price_first="5,5"):
    return [
        _row(day, price=price_first if day == 1 else "0")
        for day in range(1, 8)
    ]


def _evidence(status=200, *, task_id=TASK, response_sha=SHA):
    return {
        "status": status,
        "documented_terminal": True,
        "contract_ref": (
            "docs/session_artifacts/WB-A-FINANCE-FINAL-CONSOLIDATION-2026-12-15/"
            "sources/wb_openapi_2026-12-15/12-reports.yaml"
            "#getV1PaidStorageTasksTaskIdDownload"
        ),
        "task_id": task_id,
        "task_status": "done",
        "response_sha256": response_sha,
    }


def _pages(status=200, row_count=7, **extra):
    return [{
        "page_index": 0,
        "status": status,
        "row_count": row_count,
        "response_sha256": SHA,
        **extra,
    }]


def _build(rows, **overrides):
    kwargs = dict(
        period_start=PERIOD[0],
        period_end=PERIOD[1],
        terminal_evidence=_evidence(),
        complete=True,
        terminal_status=200,
        task_id=TASK,
        pages=_pages(row_count=len(rows)),
        row_count=len(rows),
    )
    kwargs.update(overrides)
    return finance.build_storage_traversal(rows, **kwargs)


def _trusted_empty_204():
    class _Resp:
        status_code = 204
        content = b""
        headers = {"content-type": "application/json"}

    class _Client:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, url, headers=None):
            return _Resp()

    transport = finance.PaidStorageDownloadTransport(
        "SYNTHETIC-ONLY-TOKEN",
        client_factory=_Client,
        base_url="https://storage.invalid",
    )
    receipt = transport.fetch_download(
        TASK, period_start=PERIOD[0], period_end=PERIOD[1]
    )
    return finance.build_storage_traversal_from_receipt(
        receipt, period_start=PERIOD[0], period_end=PERIOD[1]
    )


def _finance_rows():
    return [{
        "reportId": 2,
        "rrdId": 1,
        "dateFrom": "2026-12-01",
        "dateTo": "2026-12-07",
        "sellerOperName": "sale",
        "currency": "RUB",
        "forPay": "80",
        "retailAmount": "100",
        "ppvzSalesCommission": "18",
        "acquiringFee": "2",
        "deliveryService": "4,20",
        "paidStorage": None,
        "paidAcceptance": None,
        "penalty": None,
        "deduction": None,
        "additionalPayment": None,
    }]


def _typed_finance():
    return finance.finance_view(
        lambda rid, cursor: (204, None), 2, "2026-12-01", "2026-12-07"
    )


# ---------------------------------------------------------------------------
# B1 — adversarial completeness scenarios (10 required classes)
# ---------------------------------------------------------------------------

def test_b1_01_seven_rows_seven_dates_one_page_no_coverage_not_complete():
    traversal = _build(_week())
    assert len(traversal.rows) == 7
    assert len({row["date"] for row in traversal.rows}) == 7
    assert len({row["warehouse"] for row in traversal.rows}) == 1
    assert traversal.completeness_state == "partial"
    assert "storage_api_contract_lacks_period_coverage_evidence" in (
        traversal.completeness_reason or ""
    )
    assert traversal.traversal_complete is False
    assert finance.storage_total(traversal) is None
    facts = finance.storage_validation(traversal)
    assert facts["observed_storage_sum"] == Decimal("5.5")
    assert facts["observed_sum_complete"] is False


def test_b1_02_seven_dates_task_done_without_content_proof_not_complete():
    traversal = _build(_week(), terminal_evidence=_evidence())
    assert traversal.completeness_state == "partial"
    assert traversal.traversal_complete is False
    assert "storage_api_contract_lacks_period_coverage_evidence" in (
        traversal.completeness_reason or ""
    )
    capabilities = finance.storage_contract_capabilities()
    assert capabilities["documented_period_coverage_evidence"] is False
    assert capabilities["documented_cursor_or_pagination_evidence"] is False


def test_b1_03_multiple_rows_per_date_without_coverage_not_complete():
    rows = []
    for day in range(1, 8):
        rows.extend([
            _row(day, price="1,00" if day == 1 else "0", identity=f"c{day}-a"),
            _row(day, price="2,00" if day == 1 else "0", identity=f"c{day}-b"),
        ])
    traversal = _build(rows)
    assert len(traversal.rows) == 14
    assert traversal.completeness_state == "partial"
    assert finance.storage_total(traversal) is None
    assert finance.storage_validation(traversal)["observed_storage_sum"] == Decimal("3.00")


def test_b1_04_missing_dates_partial_unavailable():
    sparse = [_row(1, price="5,5"), _row(4), _row(7)]
    traversal = _build(sparse)
    assert traversal.completeness_state == "partial"
    assert "missing_storage_dates:4" in (traversal.completeness_reason or "")
    assert "storage_api_contract_lacks_period_coverage_evidence" in (
        traversal.completeness_reason or ""
    )
    assert finance.storage_total(traversal) is None

    empty_200 = _build([], pages=_pages(row_count=0))
    assert empty_200.completeness_state == "unavailable"
    assert finance.storage_total(empty_200) is None


def test_b1_05_incomplete_pagination_partial_unavailable():
    mismatch = _build(_week(), pages=_pages(row_count=6))
    assert mismatch.completeness_state == "partial"
    assert "page_row_count_mismatch" in (mismatch.completeness_reason or "")
    assert "storage_api_contract_lacks_period_coverage_evidence" in (
        mismatch.completeness_reason or ""
    )
    assert finance.storage_total(mismatch) is None

    terminal_mismatch = _build(
        _week(),
        pages=[{"page_index": 0, "status": 200, "row_count": 7,
                "response_sha256": "d" * 64}],
    )
    assert terminal_mismatch.completeness_state == "partial"
    assert "terminal_evidence_response_mismatch" in (
        terminal_mismatch.completeness_reason or ""
    )
    assert finance.storage_total(terminal_mismatch) is None


def test_b1_06_repeated_or_non_advancing_cursor_fails_closed():
    repeated_history = _build(_week(), cursor_history=(1, 1))
    assert repeated_history.completeness_state == "partial"
    assert "non_advancing_storage_cursor" in (
        repeated_history.completeness_reason or ""
    )
    assert finance.storage_total(repeated_history) is None

    page_repeat = _build(
        _week(),
        pages=[{"page_index": 0, "status": 200, "row_count": 7,
                "response_sha256": SHA, "cursor_before": 5, "cursor_after": 5}],
    )
    assert page_repeat.completeness_state == "partial"
    assert "non_advancing_storage_cursor" in (
        page_repeat.completeness_reason or ""
    )
    assert finance.storage_total(page_repeat) is None


def test_b1_07_forged_terminal_evidence_fails_closed():
    for forged in (
        "complete=true; 200 OK; task done",
        "perfect-looking",
        None,
    ):
        traversal = _build(_week(), terminal_evidence=forged)
        assert traversal.completeness_state == "partial"
        assert "invalid_terminal_evidence" in (
            traversal.completeness_reason or ""
        )
        assert finance.storage_total(traversal) is None

    no_hash = dict(_evidence())
    no_hash.pop("response_sha256")
    traversal = _build(_week(), terminal_evidence=no_hash)
    assert traversal.completeness_state == "partial"
    assert "missing_terminal_response_reference" in (
        traversal.completeness_reason or ""
    )
    assert finance.storage_total(traversal) is None


def test_b1_08_caller_supplied_complete_true_ignored():
    built = _build(_week(), complete=True)
    assert built.completeness_state == "partial"
    assert built.traversal_complete is False
    assert finance.storage_total(_week(), complete=True) is None

    forged = finance.StorageTraversal(
        period_start=PERIOD[0],
        period_end=PERIOD[1],
        rows=tuple(_week()),
        pages=tuple(_pages()),
        terminal_status=200,
        terminal_evidence=_evidence(),
        currency="RUB",
        source=finance.STORAGE_METHOD,
        api_family=finance.STORAGE_FAMILY,
        method=finance.STORAGE_METHOD,
        endpoint=finance.STORAGE_ENDPOINT,
        task_id=TASK,
        completeness_state="complete",
        completeness_reason=None,
        result_kind="actual",
        traversal_complete=True,
        row_count=7,
    )
    assert forged.completeness_state == "complete"  # raw flag only
    assert finance.storage_validation(forged)["completeness_state"] == "partial"
    assert finance.storage_total(forged) is None


def test_b1_09_actual_estimate_unavailable_not_mixed():
    typed = _typed_finance()
    partial = _build(_week())
    partial_view = finance.finance_overview(typed, storage_traversal=partial)
    assert partial_view["storage_state"] == "partial"
    assert partial_view["storage_actual"] is None
    assert partial_view["storage_estimate"] is None
    assert partial_view["storage_observed"]["amount"] == Decimal("5.5")
    assert partial_view["storage_observed"]["is_complete_actual_total"] is False
    assert partial_view["profit"] is None
    assert partial_view["totals"] is None
    assert partial_view["dependent_figures_state"] == "partial"

    estimate_view = finance.finance_overview(
        typed,
        storage_estimate={
            "ok": True, "storage_cost": Decimal("25.00"), "source": "api",
            "estimated": True, "warehouse": "Central",
            "tariff_date": "2026-12-15",
        },
    )
    assert estimate_view["storage_state"] == "estimated"
    assert estimate_view["storage_actual"] is None
    assert estimate_view["storage_observed"] is None
    assert estimate_view["storage_estimate"]["storage_cost"] == Decimal("25.00")

    raw_view = finance.finance_overview(typed, storage_rows=_week())
    assert raw_view["storage_state"] == "unavailable"
    assert raw_view["storage_actual"] is None
    assert raw_view["storage_observed"] is None
    assert "storage_unavailable" in raw_view["unknowns"]


def test_b1_10_partial_sum_never_full_actual_total_in_downstream():
    typed = _typed_finance()
    traversal = _build(_week())
    view = finance.finance_overview(typed, storage_traversal=traversal)
    assert view["storage_state"] == "partial"
    assert view["storage_actual"] is None
    assert view["net_profit"] is None
    assert view["totals"] is None
    assert view["profit"] is None
    assert "storage_partial_not_complete" in view["unknowns"]
    assert "storage_partial_not_complete" in view["partial_fields"]
    observed = view["storage_observed"]
    assert observed["amount"] == Decimal("5.5")
    assert observed["amount_status"] == "partial_observed_not_complete_actual_total"
    assert observed["is_complete_actual_total"] is False
    assert view["storage_completeness"]["completeness_state"] == "partial"
    assert view["storage_completeness"]["observed_sum_complete"] is False
    # The partial sum is absent from storage_actual and from any actual total.
    assert view["storage_actual"] != Decimal("5.5")
    summary = finance.consolidated_summary(typed, storage_traversal=traversal)
    assert summary["storage_actual"] is None
    assert summary["storage_observed"]["is_complete_actual_total"] is False


# ---------------------------------------------------------------------------
# B2 — historical paidStorage representation and currency semantics
# ---------------------------------------------------------------------------

def test_b2_01_raw_response_not_available_and_historical_provenance_artifact():
    artifact_path = PKG / "B2_PAID_STORAGE_OBSERVED_EVIDENCE.json"
    assert artifact_path.exists()
    artifact = json.loads(artifact_path.read_text(encoding="utf-8"))
    observed = artifact["observed"]
    assert artifact["historical_evidence"] is True
    assert artifact["no_new_live_call"] is True
    assert artifact["new_live_calls_performed"] == 0
    assert artifact["credentials_read"] is False
    assert observed["amount"] == "270.60"
    assert observed["currency"] == "RUB"
    assert observed["currency_basis"] == "assumed_rub_not_from_api_currency_field"
    assert observed["currency_field_in_api_contract"] is False
    assert observed["completeness_state"] == "partial"
    assert observed["completeness_reason"] == (
        "storage_api_contract_lacks_period_coverage_evidence"
    )
    assert observed["is_complete_actual_total"] is False
    assert observed["amount_status"] == "partial_observed_not_complete_actual_total"
    assert observed["raw_response_status"] == "RAW_RESPONSE_NOT_AVAILABLE"
    assert observed["period"] == {
        "dateFrom": "2026-12-08", "dateTo": "2026-12-14"
    }
    assert observed["row_count"] == 53
    assert len(observed["expected_dates"]) == 7
    assert observed["missing_dates"] == []
    assert observed["download"]["response_sha256"] == (
        "b17bcc1524d225bc2af7e5f01c1cd4f86b52567af8627d6401461c2aa9857640"
    )
    assert artifact["source_package"]["manifest_pin"] == (
        "99b28817616737935b46df5e667eccde6b6e5f3c254fc9cb885105c43505750e"
    )
    assert artifact["source_package"]["source_package_unchanged"] is True
    for source in artifact["source_evidence"]:
        actual = Path(source["path"])
        assert actual.exists()
        assert hashlib.sha256(actual.read_bytes()).hexdigest() == source["sha256"]


def test_b2_02_seven_dates_do_not_grant_complete():
    traversal = _build(_week(price_first="270,60"))
    assert traversal.completeness_state == "partial"
    assert traversal.traversal_complete is False
    assert "storage_api_contract_lacks_period_coverage_evidence" in (
        traversal.completeness_reason or ""
    )
    assert finance.storage_total(traversal) is None


def test_b2_03_270_60_is_partial_observed_not_complete_actual_total():
    rows = [
        _row(day=(index % 7) + 1, price="270,60" if index == 0 else "0",
             identity=f"hist-{index}")
        for index in range(53)
    ]
    traversal = _build(rows)
    assert len(traversal.rows) == 53
    assert traversal.completeness_state == "partial"
    assert finance.storage_total(traversal) is None
    facts = finance.storage_validation(traversal)
    assert facts["observed_storage_sum"] == Decimal("270.60")
    assert facts["observed_sum_complete"] is False
    assert facts["storage_total"] is None

    view = finance.finance_overview(
        _typed_finance(), storage_traversal=traversal
    )
    assert view["storage_state"] == "partial"
    assert view["storage_actual"] is None
    assert view["storage_observed"]["amount"] == Decimal("270.60")
    assert view["storage_observed"]["is_complete_actual_total"] is False
    assert view["storage_observed"]["amount_status"] == (
        "partial_observed_not_complete_actual_total"
    )
    assert view["storage_observed"]["currency"] == "RUB"
    assert view["storage_observed"]["currency_basis"] == (
        "assumed_rub_not_from_api_currency_field"
    )
    assert view["storage_observed"]["currency_field_in_api_contract"] is False
    assert view["net_profit"] is None
    assert view["totals"] is None
    assert "storage_observed" in view["limitations"]


def test_b2_04_currency_is_assumption_not_contract_fact():
    contract_path = ORIGINAL_KIR70 / "sources" / "wb_openapi_2026-12-15" / "12-reports.yaml"
    spec = yaml.safe_load(contract_path.read_text(encoding="utf-8"))
    schema = spec["components"]["schemas"]["ResponsePaidStorage"]
    props = schema.get("properties", {})
    assert "currency" not in props
    assert not any(
        "coverage" in name.lower() or "cursor" in name.lower()
        for name in props
    )
    download = spec["paths"]["/api/v1/paid_storage/tasks/{task_id}/download"]["get"]
    assert "200" in download["responses"]
    assert "204" in download["responses"]

    capabilities = finance.storage_contract_capabilities()
    assert capabilities["documented_currency_field"] is False
    assert capabilities["documented_period_coverage_evidence"] is False
    assert capabilities["documented_cursor_or_pagination_evidence"] is False

    traversal = _build(_week(), currency="USD")
    facts = finance.storage_validation(traversal)
    assert facts["completeness_state"] == "partial"
    assert "unconfirmed_storage_currency" in (
        facts["completeness_reason"] or ""
    )
    assert facts["currency"] == "USD"
    assert facts["currency_basis"] == "assumed_rub_not_from_api_currency_field"
    assert facts["currency_field_in_api_contract"] is False
    assert finance.storage_total(traversal) is None


def test_b2_05_incompleteness_not_masked_as_zero_and_no_estimate_substitution():
    typed = _typed_finance()
    partial = _build(_week())
    view = finance.finance_overview(typed, storage_traversal=partial)
    assert view["storage_state"] == "partial"
    assert view["storage_actual"] is None
    assert view["storage_actual"] != Decimal("0")
    assert view["storage_estimate"] is None
    assert view["storage_observed"]["amount"] == Decimal("5.5")
    assert view["storage_observed"]["amount"] != Decimal("0")
    assert view["profit"] is None and view["totals"] is None

    empty_204 = _trusted_empty_204()
    empty_view = finance.finance_overview(typed, storage_traversal=empty_204)
    assert empty_view["storage_state"] == "actual"
    assert empty_view["storage_actual"] == Decimal("0")
    assert empty_view["storage_completeness"]["result_kind"] == "empty"
    assert empty_view["storage_observed"]["amount"] is None
    assert empty_view["storage_observed"]["is_complete_actual_total"] is True

    estimate_view = finance.finance_overview(
        typed,
        storage_estimate={
            "ok": True, "storage_cost": Decimal("23.10"), "source": "api",
            "estimated": True, "warehouse": "Central",
            "tariff_date": "2026-12-15",
        },
    )
    assert estimate_view["storage_state"] == "estimated"
    assert estimate_view["storage_actual"] is None
    assert estimate_view["storage_observed"] is None


def test_b2_06_historical_source_not_rewritten_and_pins_preserved():
    original = json.loads(
        (ORIGINAL_KIR70 / "B2_PAID_STORAGE_LIVE_EVIDENCE.json").read_text(
            encoding="utf-8"
        )
    )
    # The historical source claim is preserved as-is; only the corrective
    # artifact records its superseding classification.
    assert original["status"] == "LIVE_READ_COMPLETE"
    assert original["storage_validation"]["completeness_state"] == "complete"
    assert original["storage_validation"]["storage_total_rub"] == "270.60"
    assert original["coverage"]["currency_field_present"] is False
    assert original["raw_body_retained"] is False

    artifact = json.loads(
        (PKG / "B2_PAID_STORAGE_OBSERVED_EVIDENCE.json").read_text(
            encoding="utf-8"
        )
    )
    assert artifact["historical_source_claim"]["source_completeness_state"] == "complete"
    assert artifact["historical_source_claim"]["source_storage_total_rub"] == "270.60"
    assert "SUPERSEDED_AS_COMPLETENESS_CLAIM" in artifact["historical_source_claim"]["disposition"]

    kir70_manifest = (ORIGINAL_KIR70 / "MANIFEST.sha256").read_bytes()
    assert hashlib.sha256(kir70_manifest).hexdigest() == (
        "99b28817616737935b46df5e667eccde6b6e5f3c254fc9cb885105c43505750e"
    )
    assert (ORIGINAL_KIR70 / "MANIFEST_PIN.txt").read_text(
        encoding="utf-8"
    ).strip() == "99b28817616737935b46df5e667eccde6b6e5f3c254fc9cb885105c43505750e"
    close04_manifest = (CLOSE04 / "MANIFEST.sha256").read_bytes()
    assert hashlib.sha256(close04_manifest).hexdigest() == (
        "44b4ad62b19f158719e8bdd52b6add2d84875f00e2ba484bdabcbd183b989e7c"
    )
    assert (CLOSE04 / "MANIFEST_PIN.txt").read_text(
        encoding="utf-8"
    ).strip() == "44b4ad62b19f158719e8bdd52b6add2d84875f00e2ba484bdabcbd183b989e7c"
