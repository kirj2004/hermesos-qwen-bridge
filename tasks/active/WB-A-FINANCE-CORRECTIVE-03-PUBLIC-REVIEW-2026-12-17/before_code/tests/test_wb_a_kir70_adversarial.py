"""KIR-70 held-out-like adversarial tests written after predictions.

Predictions were recorded in PREDICTIONS_BEFORE_TESTS.md before this file was
created/run. Synthetic values only; no credentials or live calls.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest

from operations.wizards.core import wb_finance as finance

SHA = "b" * 64
TASK = "kir70-heldout-task"
PERIOD = ("2026-11-01", "2026-11-07")


def _row(day: int, *, price="0", warehouse="heldout-warehouse", identity=None):
    return {
        "source_row_id": identity or f"h{day}",
        "currency": "RUB",
        "date": f"2026-11-{day:02d}",
        "warehouse": warehouse,
        "warehousePrice": price,
    }


def _week():
    return [
        _row(day, price="1,25" if day == 1 else "0")
        for day in range(1, 8)
    ]


def _evidence(status=200, *, task_id=TASK, response_sha=SHA):
    return {
        "status": status,
        "documented_terminal": True,
        "contract_ref": (
            "docs/session_artifacts/WB-A-FINANCE-CLOSE-04-2026-12-15/"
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
        period_start=PERIOD[0], period_end=PERIOD[1],
        terminal_evidence=_evidence(), complete=True, terminal_status=200,
        task_id=TASK, pages=_pages(), row_count=len(rows),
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


def test_heldout_multiday_seven_daily_rows_partial_not_complete():
    rows = _week()
    rows[2]["warehousePrice"] = "0,75"
    rows[5]["warehousePrice"] = "2,00"
    traversal = _build(rows)
    assert traversal.completeness_state == "partial"
    assert traversal.traversal_complete is False
    assert "storage_api_contract_lacks_period_coverage_evidence" in (
        traversal.completeness_reason or ""
    )
    assert finance.storage_total(traversal) is None
    assert finance.storage_validation(traversal)["observed_storage_sum"] == Decimal("4.00")
    assert finance.storage_validation(traversal)["observed_sum_complete"] is False
    assert finance.storage_validation(traversal)["row_count"] == 7


def test_heldout_sparse_days_are_partial_without_invented_rows():
    sparse = [
        _row(1, price="1,25"),
        _row(4, price="0,75"),
        _row(7, price="2,00"),
    ]
    traversal = _build(sparse, pages=_pages(row_count=3))
    assert traversal.completeness_state == "partial"
    assert "missing_storage_dates:4" in (traversal.completeness_reason or "")
    assert len(traversal.rows) == 3
    assert finance.storage_total(traversal) is None
    assert finance.storage_validation(traversal)["storage_total"] is None


def test_heldout_single_row_and_forged_metadata_never_complete():
    one = [_row(1, price="1,25")]
    assert finance.storage_total(one) is None
    assert finance.storage_total(one, complete=True) is None
    assert finance.storage_total(
        one,
        completeness={
            "complete": True,
            "period_start": PERIOD[0],
            "period_end": PERIOD[1],
            "terminal_evidence": "perfect terminal string",
            "source": finance.STORAGE_METHOD,
            "task_id": TASK,
            "currency": "RUB",
        },
    ) is None
    single = _build(one, pages=_pages(row_count=1))
    assert single.completeness_state == "partial"
    assert "missing_storage_dates:6" in (single.completeness_reason or "")

    forged_metadata = _build(
        _week(),
        terminal_evidence=(
            "complete=true; period=2026-11-01..2026-11-07; "
            "source=getV1PaidStorageTasksTaskIdDownload; task=done"
        ),
        pages=[],
        row_count=7,
    )
    assert forged_metadata.completeness_state == "partial"
    assert "invalid_terminal_evidence" in (forged_metadata.completeness_reason or "")
    assert "missing_page_history" in (forged_metadata.completeness_reason or "")
    assert finance.storage_total(forged_metadata) is None

    forged_object = finance.StorageTraversal(
        period_start=PERIOD[0], period_end=PERIOD[1], rows=tuple(one),
        pages=(), terminal_status=200, terminal_evidence="OK",
        currency="RUB", source=finance.STORAGE_METHOD,
        api_family=finance.STORAGE_FAMILY, method=finance.STORAGE_METHOD,
        endpoint=finance.STORAGE_ENDPOINT, task_id=TASK,
        completeness_state="complete", completeness_reason=None,
        result_kind="actual", traversal_complete=True, row_count=1,
    )
    assert finance.storage_validation(forged_object)["completeness_state"] == "partial"
    assert finance.storage_total(forged_object) is None


def test_heldout_empty_complete_vs_empty_incomplete_and_204_scope():
    empty_204 = _trusted_empty_204()
    assert empty_204.completeness_state == "empty_complete"
    assert finance.storage_total(empty_204) == Decimal("0")

    empty_200 = _build([], pages=_pages(row_count=0))
    assert empty_200.completeness_state == "unavailable"
    assert "empty_without_documented_no_data_terminal" in (
        empty_200.completeness_reason or ""
    )
    assert finance.storage_total(empty_200) is None

    with_rows_204 = _build(
        _week(), terminal_status=204, terminal_evidence=_evidence(204),
        pages=_pages(status=204, row_count=7),
    )
    assert with_rows_204.completeness_state == "partial"
    assert "http_204_with_storage_rows" in (with_rows_204.completeness_reason or "")

    wrong_method_204 = _build(
        [], terminal_status=204, terminal_evidence=_evidence(204),
        pages=_pages(status=204, row_count=0),
        method="postV1SalesReportsDetailedReportId",
        endpoint="/api/v1/salesReports/detailed/{reportId}",
        source="postV1SalesReportsDetailedReportId",
    )
    assert wrong_method_204.completeness_state == "unavailable"
    assert "unsupported_storage_method_terminal_contract" in (
        wrong_method_204.completeness_reason or ""
    )


def test_heldout_page_and_cursor_history_guards():
    no_history = _build(_week(), pages=[])
    assert no_history.completeness_state == "partial"
    assert "missing_page_history" in (no_history.completeness_reason or "")

    repeated_history = _build(_week(), cursor_history=(0, 0))
    assert repeated_history.completeness_state == "partial"
    assert "non_advancing_storage_cursor" in (
        repeated_history.completeness_reason or ""
    )

    repeated_page_cursor = _build(
        _week(), pages=[{
            "page_index": 0, "status": 200, "row_count": 7,
            "response_sha256": SHA, "cursor_before": 4, "cursor_after": 4,
        }],
    )
    assert repeated_page_cursor.completeness_state == "partial"
    assert "non_advancing_storage_cursor" in (
        repeated_page_cursor.completeness_reason or ""
    )

    row_count_mismatch = _build(_week(), pages=_pages(row_count=6))
    assert row_count_mismatch.completeness_state == "partial"
    assert "page_row_count_mismatch" in (row_count_mismatch.completeness_reason or "")


def test_heldout_empty_live_response_misclassification_corrected():
    package = (
        Path(__file__).resolve().parents[1]
        / "docs/session_artifacts/WB-A-FINANCE-FINAL-CONSOLIDATION-2026-12-15"
    )
    audit = json.loads((package / "B3_LIVE_STATUS_AUDIT.json").read_text(encoding="utf-8"))
    assert audit["methods_changed"] == 9
    expected = {
        "getV1Upd", "getV1AnalyticsAntifraudDetails",
        "getV1AnalyticsGoodsLabeling", "getV1Payments", "getV1ItemReturns",
        "getV1Deductions", "getV1MeasurementPenalties",
        "getV1WarehouseMeasurements", "postV1AnalyticsExciseReport",
    }
    assert set(audit["corrected_operation_ids"]) == expected
    assert set(audit["named_five"]) == {
        "getV1Upd", "getV1AnalyticsAntifraudDetails",
        "getV1AnalyticsGoodsLabeling", "getV1Payments", "getV1ItemReturns",
    }
    for op in sorted(expected):
        path = next((package / "methods").glob(f"*{op}.json"))
        record = json.loads(path.read_text(encoding="utf-8"))
        assert record["execution"]["live_status"] == "live_response_received_incomplete"
        assert record["final_disposition"] == "partially_verified"
        assert "live_verified" not in record["verification_levels"]
        assert "semantics_verified" not in record["verification_levels"]
        assert record["response_validation"]["semantic_validation"] == "partial"
    assert len(list((package / "methods").glob("*.json"))) == 35
