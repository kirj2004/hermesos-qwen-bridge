"""KIR-70 WB-A Finance final consolidation tests.

Synthetic values only.  These tests cover storage-period completeness,
multi-day/sparse coverage, terminal-history requirements, forged metadata and
fail-closed storage behavior in consolidated views.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from operations.wizards.core import wb_finance as finance

SHA = "a" * 64
TASK = "synthetic-task"


def _row(day: int, *, price="0", identity=None, warehouse="synthetic-warehouse"):
    return {
        "source_row_id": identity or f"s{day}",
        "currency": "RUB",
        "date": f"2026-12-{day:02d}",
        "warehouse": warehouse,
        "warehousePrice": price,
    }


def _week(**overrides):
    rows = [
        _row(day, price="5,5" if day == 1 else "0")
        for day in range(1, 8)
    ]
    if overrides:
        rows = [dict(row, **overrides) for row in rows]
    return rows


def _evidence(status=200, *, task_id=TASK):
    return {
        "status": status,
        "documented_terminal": True,
        "contract_ref": (
            "sources/wb_openapi_2026-12-15/12-reports.yaml"
            "#getV1PaidStorageTasksTaskIdDownload"
        ),
        "task_id": task_id,
        "task_status": "done",
        "response_sha256": SHA,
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
        period_start="2026-12-01",
        period_end="2026-12-07",
        terminal_evidence=_evidence(),
        complete=True,
        terminal_status=200,
        task_id=TASK,
        pages=_pages(),
        row_count=len(rows),
    )
    kwargs.update(overrides)
    return finance.build_storage_traversal(rows, **kwargs)


def _trusted_empty_204_receipt():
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
    return transport.fetch_download(
        TASK, period_start="2026-12-01", period_end="2026-12-07"
    )


def _trusted_empty_204():
    return finance.build_storage_traversal_from_receipt(
        _trusted_empty_204_receipt(),
        period_start="2026-12-01",
        period_end="2026-12-07",
    )


def _finance_rows():
    return [
        dict(
            reportId=2, rrdId=1, dateFrom="2026-12-01", dateTo="2026-12-07",
            sellerOperName="sale", currency="RUB", forPay="80",
            retailAmount="100", ppvzSalesCommission="18", acquiringFee="2",
            deliveryService="4,20", paidStorage=None, paidAcceptance=None,
            penalty=None, deduction=None, additionalPayment=None,
        )
    ]


def test_seven_day_period_with_daily_rows_is_partial_not_complete():
    traversal = _build(_week())
    assert traversal.period_start == "2026-12-01"
    assert traversal.period_end == "2026-12-07"
    assert traversal.completeness_state == "partial"
    assert "storage_api_contract_lacks_period_coverage_evidence" in (
        traversal.completeness_reason or ""
    )
    assert traversal.traversal_complete is False
    assert traversal.period_complete is False
    assert finance.storage_total(traversal) is None
    assert finance.storage_total(traversal.rows, completeness=traversal) is None
    facts = finance.storage_validation(traversal)
    assert facts["observed_storage_sum"] == Decimal("5.5")
    assert facts["observed_sum_complete"] is False
    assert facts["storage_total"] is None


def test_single_row_for_seven_days_never_proves_period_completeness():
    one = [_row(1, price="5,5")]
    assert finance.storage_total(one) is None
    assert finance.storage_total(one, complete=True) is None
    assert finance.storage_total(one, completeness="complete") is None
    assert finance.storage_total(
        one,
        completeness={
            "complete": True,
            "period_start": "2026-12-01",
            "period_end": "2026-12-07",
            "terminal_evidence": {"status": 200, "task_id": TASK},
            "source": finance.STORAGE_METHOD,
            "task_id": TASK,
            "currency": "RUB",
        },
    ) is None
    traversal = _build(one, pages=_pages(row_count=1))
    assert traversal.completeness_state == "partial"
    assert "missing_storage_dates:6" in (traversal.completeness_reason or "")
    assert finance.storage_total(traversal) is None
    # Caller-supplied complete=True was ignored as proof.
    assert traversal.traversal_complete is False


def test_sparse_activity_days_stay_partial_without_inventing_rows():
    sparse = [_row(1, price="5"), _row(3, price="2"), _row(7, price="1")]
    traversal = _build(sparse, pages=_pages(row_count=3))
    assert traversal.completeness_state == "partial"
    assert "missing_storage_dates:4" in (traversal.completeness_reason or "")
    assert len(traversal.rows) == 3
    assert finance.storage_total(traversal) is None
    assert finance.storage_validation(traversal)["completeness_state"] == "partial"


def test_consecutive_days_also_partial_when_not_full_period():
    rows = [_row(day, price="1") for day in range(2, 8)]
    traversal = _build(rows, pages=_pages(row_count=6))
    assert traversal.completeness_state == "partial"
    assert "missing_storage_dates:1" in (traversal.completeness_reason or "")
    assert finance.storage_total(traversal) is None


def test_documented_empty_204_is_empty_complete_but_empty_200_is_not():
    empty_204 = _trusted_empty_204()
    assert empty_204.completeness_state == "empty_complete"
    assert empty_204.completeness_reason is None
    assert finance.storage_total(empty_204) == Decimal("0")
    assert finance.storage_validation(empty_204)[
        "terminal_transport_provenance_verified"
    ] is True

    empty_200 = _build([], pages=_pages(row_count=0))
    assert empty_200.completeness_state == "unavailable"
    assert "empty_without_documented_no_data_terminal" in (
        empty_200.completeness_reason or ""
    )
    assert finance.storage_total(empty_200) is None

    missing_history = finance.build_storage_traversal(
        [],
        period_start="2026-12-01",
        period_end="2026-12-07",
        terminal_evidence=_trusted_empty_204_receipt(),
        terminal_status=204,
        task_id=TASK,
        pages=[],
        row_count=0,
    )
    assert missing_history.completeness_state == "unavailable"
    assert "missing_page_history" in (missing_history.completeness_reason or "")
    assert finance.storage_total(missing_history) is None


def test_204_with_rows_is_rejected_and_204_terminal_is_contract_scoped():
    contradictory = _build(
        _week(), terminal_status=204, terminal_evidence=_evidence(204),
        pages=_pages(status=204, row_count=7),
    )
    assert contradictory.completeness_state == "partial"
    assert "http_204_with_storage_rows" in (contradictory.completeness_reason or "")
    assert finance.storage_total(contradictory) is None

    wrong_method = _build(
        _week(), method="postV1SalesReportsDetailedReportId",
        endpoint="/api/v1/salesReports/detailed/{reportId}",
        api_family="seller-analytics-api", source="postV1SalesReportsDetailedReportId",
    )
    assert wrong_method.completeness_state == "partial"
    assert "unsupported_storage_method_terminal_contract" in (
        wrong_method.completeness_reason or ""
    )
    assert finance.storage_total(wrong_method) is None


def test_terminal_signal_without_history_or_structured_reference_is_not_proof():
    perfect_looking = {
        "period_start": "2026-12-01",
        "period_end": "2026-12-07",
        "complete": True,
        "currency": "RUB",
        "source": finance.STORAGE_METHOD,
        "task_id": TASK,
        "terminal_evidence": "200 OK complete",
        "pages": [],
    }
    traversal = _build(
        _week(), terminal_evidence=perfect_looking,
        pages=[], row_count=7,
    )
    assert traversal.completeness_state == "partial"
    assert "missing_page_history" in (traversal.completeness_reason or "")
    assert "missing_terminal_response_reference" in (
        traversal.completeness_reason or ""
    )
    assert finance.storage_total(traversal) is None

    # Perfect-looking structured evidence without traversal/page history.
    metadata_only = _build(_week(), pages=[], row_count=7)
    assert metadata_only.completeness_state == "partial"
    assert "missing_page_history" in (metadata_only.completeness_reason or "")
    assert "storage_api_contract_lacks_period_coverage_evidence" in (
        metadata_only.completeness_reason or ""
    )
    assert finance.storage_total(metadata_only) is None

    # Truthy terminal string, even with otherwise valid page history.
    string_terminal = _build(_week(), terminal_evidence="complete")
    assert string_terminal.completeness_state == "partial"
    assert "invalid_terminal_evidence" in (string_terminal.completeness_reason or "")
    assert finance.storage_total(string_terminal) is None

    # Evidence without the auditable terminal response hash/reference.
    no_ref = dict(_evidence())
    no_ref.pop("response_sha256")
    no_ref_traversal = _build(_week(), terminal_evidence=no_ref)
    assert no_ref_traversal.completeness_state == "partial"
    assert "missing_terminal_response_reference" in (
        no_ref_traversal.completeness_reason or ""
    )
    assert finance.storage_total(no_ref_traversal) is None


def test_page_and_cursor_history_must_be_valid_and_monotonic():
    missing_page = _build(_week(), pages=[])
    assert missing_page.completeness_state == "partial"
    assert "missing_page_history" in (missing_page.completeness_reason or "")

    bad_cursor = _build(_week(), cursor_history=(0, 0))
    assert bad_cursor.completeness_state == "partial"
    assert "non_advancing_storage_cursor" in (bad_cursor.completeness_reason or "")
    assert finance.storage_total(bad_cursor) is None

    non_monotonic_pages = _build(
        _week(),
        pages=[{
            "page_index": 0, "status": 200, "row_count": 7,
            "response_sha256": SHA, "cursor_before": 5, "cursor_after": 3,
        }],
    )
    assert non_monotonic_pages.completeness_state == "partial"
    assert "non_advancing_storage_cursor" in (
        non_monotonic_pages.completeness_reason or ""
    )

    repeated_cursor_page = _build(
        _week(),
        pages=[{
            "page_index": 0, "status": 200, "row_count": 7,
            "response_sha256": SHA, "cursor_before": 4, "cursor_after": 4,
        }],
    )
    assert repeated_cursor_page.completeness_state == "partial"
    assert "non_advancing_storage_cursor" in (
        repeated_cursor_page.completeness_reason or ""
    )

    wrong_rows_page = _build(_week(), pages=_pages(row_count=6))
    assert wrong_rows_page.completeness_state == "partial"
    assert "page_row_count_mismatch" in (wrong_rows_page.completeness_reason or "")
    assert finance.storage_total(wrong_rows_page) is None


def test_forged_storage_traversal_flags_cannot_establish_completeness():
    one = _row(1, price="5,5")
    forged = finance.StorageTraversal(
        period_start="2026-12-01", period_end="2026-12-07",
        rows=(one,), pages=(), terminal_status=200,
        terminal_evidence="perfect-looking", currency="RUB",
        source=finance.STORAGE_METHOD, api_family=finance.STORAGE_FAMILY,
        method=finance.STORAGE_METHOD, endpoint=finance.STORAGE_ENDPOINT,
        task_id=TASK, completeness_state="complete",
        completeness_reason=None, result_kind="actual",
        traversal_complete=True, row_count=1,
    )
    validation = finance.storage_validation(forged)
    assert validation["completeness_state"] == "partial"
    assert validation["storage_total"] is None
    assert finance.storage_total(forged) is None

    # Even a fully populated forged object with declared flags is re-derived
    # from its actual facts; missing days keep it partial.
    forged_with_pages = finance.StorageTraversal(
        period_start="2026-12-01", period_end="2026-12-07",
        rows=(one,), pages=tuple(_pages(row_count=1)),
        terminal_status=200, terminal_evidence=_evidence(), currency="RUB",
        source=finance.STORAGE_METHOD, api_family=finance.STORAGE_FAMILY,
        method=finance.STORAGE_METHOD, endpoint=finance.STORAGE_ENDPOINT,
        task_id=TASK, completeness_state="complete",
        completeness_reason=None, result_kind="actual",
        traversal_complete=True, row_count=1,
    )
    assert forged_with_pages.completeness_state == "complete"  # raw field only
    assert finance.storage_validation(forged_with_pages)["completeness_state"] == "partial"
    assert finance.storage_total(forged_with_pages) is None


def test_row_identity_date_warehouse_currency_validation_and_period_bounds():
    for bad in [
        dict(_row(1), currency="KZT"),
        dict(_row(1), date="invalid"),
        dict(_row(1), warehouse=""),
        {k: v for k, v in _row(1).items() if k != "warehouse"},
        {k: v for k, v in _row(1).items() if k != "source_row_id"},
    ]:
        with pytest.raises(ValueError):
            _build([bad])

    outside = _build([_row(8)], pages=_pages(row_count=1))
    assert outside.completeness_state == "partial"
    assert "storage_row_outside_requested_period" in (outside.completeness_reason or "")
    assert "storage_api_contract_lacks_period_coverage_evidence" in (
        outside.completeness_reason or ""
    )
    assert finance.storage_total(outside) is None

    week_missing_warehouse = _week()
    week_missing_warehouse[3].pop("warehouse")
    with pytest.raises(ValueError):
        _build(week_missing_warehouse)

    # Exact duplicate rows are idempotent; conflicting identity is an error.
    duplicate = _week() + [_week()[0]]
    traversal = _build(duplicate, pages=_pages(row_count=8), row_count=8)
    assert traversal.completeness_state == "partial"
    assert "storage_api_contract_lacks_period_coverage_evidence" in (
        traversal.completeness_reason or ""
    )
    assert finance.storage_total(traversal) is None
    assert finance.storage_validation(traversal)["observed_storage_sum"] == Decimal("5.5")
    with pytest.raises(ValueError):
        finance.storage_total([_week()[0], dict(_week()[0], warehousePrice="6")])


def test_multi_day_period_bounds_and_consolidated_summary_fail_closed():
    with pytest.raises(ValueError):
        finance.build_storage_traversal(
            [_row(1)], period_start="2026-12-01", period_end="2026-12-09",
            terminal_evidence=_evidence(), complete=True, terminal_status=200,
            task_id=TASK, pages=_pages(row_count=1),
        )
    with pytest.raises(ValueError):
        finance.build_storage_traversal(
            [_row(1)], period_start="2026-12-07", period_end="2026-12-01",
            terminal_evidence=_evidence(), complete=True, terminal_status=200,
            task_id=TASK, pages=_pages(row_count=1),
        )

    typed = finance.finance_view(
        lambda rid, cursor: (204, None), 2, "2026-12-01", "2026-12-07"
    )
    raw = finance.finance_overview(
        typed,
        storage_rows=[_row(1, price="5,5")],
        storage_completeness={
            "complete": True,
            "period_start": "2026-12-01",
            "period_end": "2026-12-07",
            "terminal_evidence": "200 complete",
            "source": finance.STORAGE_METHOD,
            "task_id": TASK,
        },
    )
    assert raw["storage_actual"] is None
    assert raw["storage_state"] == "unavailable"
    assert raw["storage_completeness"]["completeness_state"] == "unavailable"
    assert raw["storage_completeness"]["completeness_reason"] == (
        "storage_completeness_metadata_rejected"
    )
    assert "storage_unavailable" in raw["unknowns"]

    sparse = _build([_row(1, price="5,5")], pages=_pages(row_count=1))
    view = finance.finance_overview(typed, storage_traversal=sparse)
    assert view["storage_state"] == "partial"
    assert view["storage_actual"] is None
    assert view["storage_observed"]["amount"] == Decimal("5.5")
    assert view["storage_observed"]["is_complete_actual_total"] is False
    assert view["storage_completeness"]["completeness_state"] == "partial"
    assert "missing_storage_dates:6" in (
        view["storage_completeness"]["completeness_reason"] or ""
    )
    assert "storage_api_contract_lacks_period_coverage_evidence" in (
        view["storage_completeness"]["completeness_reason"] or ""
    )
    assert "storage_partial_not_complete" in view["unknowns"]
    assert view["net_profit"] is None

    actual = finance.finance_overview(typed, storage_traversal=_build(_week()))
    assert actual["storage_state"] == "partial"
    assert actual["storage_actual"] is None
    assert actual["storage_observed"]["amount"] == Decimal("5.5")
    assert actual["storage_completeness"]["completeness_state"] == "partial"
    assert actual["storage_completeness"]["completeness_reason"] == (
        "storage_api_contract_lacks_period_coverage_evidence"
    )
