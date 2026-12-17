"""WB-A Finance end-to-end scenarios through the real module chain.

Transport is replaced at the httpx boundary for E2E-01; no network or real
credentials are used. These tests exercise compare_pnl -> WildberriesAdapter
-> WildberriesTariffs -> calculation, not private helpers only.
"""

from __future__ import annotations

import io
import zipfile
from decimal import Decimal

import pytest

from operations.wizards.core import wb_finance as finance
from operations.wizards.core.multi_marketplace import compare_pnl
from operations.wizards.core.tariff_adapters import WildberriesTariffs
from operations.wizards.marketplaces.wildberries.adapter import WildberriesAdapter


RATES_DATA = {
    "currency": "RUB",
    "dtTillMax": "2026-12-22",
    "warehouseList": [
        {"warehouseName": "Other", "boxDeliveryBase": "99", "boxDeliveryLiter": "99"},
        {
            "warehouseName": "Central",
            "boxDeliveryBase": "78,2",
            "boxDeliveryLiter": "23.8",
            "boxDeliveryMarketplaceBase": "15",
            "boxDeliveryMarketplaceLiter": "5",
        },
    ],
}


@pytest.fixture
def wb_transport(monkeypatch, tmp_path):
    monkeypatch.setenv("WB_TOKEN", "synthetic-test-token")
    monkeypatch.setattr(
        "operations.wizards.core.tariff_adapters.wildberries._CACHE_DIR", tmp_path
    )

    class Response:
        def raise_for_status(self):
            return None

        def json(self):
            return {"response": {"data": RATES_DATA}}

    class Client:
        def __init__(self, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def get(self, url, headers, params):
            assert "date" in params and params["date"] == "2026-12-15"
            assert headers["Authorization"] == "synthetic-test-token"
            return Response()

    monkeypatch.setattr("httpx.Client", Client)
    from operations.tools import wb_api as _wb_api

    monkeypatch.setattr(
        _wb_api,
        "fetch_tariffs_commission",
        lambda **kw: {
            "ok": True,
            "by_subject": {1: {"subject_name": "Домкраты", "fbs_marketplace": 15}},
        },
    )


def _line(**updates):
    row = {
        "reportId": 2,
        "rrdId": 1,
        "dateFrom": "2026-12-01",
        "dateTo": "2026-12-07",
        "currency": "RUB",
        "sellerOperName": "sale",
        "quantity": 1,
        "sku": "123",
        "saleDt": "2026-12-02T00:00:00Z",
        "retailAmount": "100",
        "forPay": "80",
        "ppvzSalesCommission": "18",
        "acquiringFee": "2",
        "deliveryService": "4,20",
        "deliveryMethod": "FBS",
    }
    row.update(updates)
    return row


def test_e2e_01_compare_pnl_uses_real_tariff_chain(wb_transport, monkeypatch):
    from operations.tools import wb_api
    from operations.wizards.core.wb_credentials import StaticCredentialProvider

    monkeypatch.setattr(
        wb_api,
        "fetch_tariffs_commission",
        lambda **kw: {
            "ok": True,
            "by_subject": {1: {"subject_name": "Домкраты", "fbs_marketplace": 15}},
        },
    )
    result = compare_pnl(
        "sample",
        ["wildberries"],
        volume_l=3,
        model="FBS",
        warehouse="Central",
        tariff_date="2026-12-15",
        strict=True,
        credential_provider=StaticCredentialProvider("synthetic-test-token"),
    )
    wb = result["wildberries"]
    assert wb["logistics_quote"]["source"] == "api"
    assert wb["logistics_quote"]["warehouse"] == "Central"
    assert wb["logistics_quote"]["tariff_date"] == "2026-12-15"
    assert wb["logistics"] == 25  # FBS: 15 + (3 - 1) * 5
    assert wb["estimated_after_logistics"] == pytest.approx(wb["payout"] - 25)
    assert result["ranking_basis"] == "payout_before_logistics"
    assert result["logistics_comparison_available"] is False
    assert result["errors"] == []


def test_e2e_01_unknown_warehouse_is_unavailable_not_zero(wb_transport):
    from operations.wizards.core.wb_credentials import StaticCredentialProvider

    result = compare_pnl(
        "sample",
        ["wildberries"],
        volume_l=3,
        model="FBW",
        warehouse="Absent",
        tariff_date="2026-12-15",
        strict=True,
        credential_provider=StaticCredentialProvider("synthetic-test-token"),
    )
    wb = result["wildberries"]
    assert wb["logistics_quote"]["ok"] is False
    assert wb["logistics_quote"]["source"] == "unavailable"
    assert wb["logistics"] is None
    assert wb["estimated_after_logistics"] is None
    assert result["ranking_basis"] == "payout_before_logistics"


def test_e2e_02_sales_normalization_keeps_actual_withholdings():
    rows = [
        _line(),
        _line(rrdId=2, sellerOperName="return", forPay="-80",
              deliveryService="0", retailAmount="-100", quantity=-1),
    ]
    sales = WildberriesAdapter().normalize_sales_report(rows)
    assert sales[0].logistics_rub == 4.2  # actual deliveryService, not tariff
    assert sales[0].revenue_rub == 100.0
    assert sales[0].commission_rub == 18.0
    assert sales[0].acquiring_rub == 2.0
    assert sales[0].payout_rub == 80.0
    assert sales[1].payout_rub == -80.0
    missing = WildberriesAdapter().normalize_sales_report([_line(deliveryService=None)])[0]
    assert missing.logistics_rub is None
    with pytest.raises(ValueError):
        WildberriesAdapter().normalize_sales_report([_line(currency="KZT")])


def test_e2e_02_estimated_tariff_is_labelled_and_not_actual(wb_transport):
    quote = WildberriesTariffs().calc_logistics(
        10, 1, "FBW", warehouse="Central", date="2026-12-15"
    )
    assert quote["ok"] is True and quote["source"] == "api"
    assert quote["estimated"] is True
    assert quote["logistics_cost"] == Decimal("292.40")  # 78.20 + 9 * 23.80
    sale = WildberriesAdapter().normalize_sales_report([_line()])[0]
    assert sale.logistics_rub == 4.2 and sale.logistics_rub != float(quote["logistics_cost"])


def test_explicit_fallback_and_default_unavailability(wb_transport, monkeypatch):
    from operations.wizards.core.tariffs import calc_full_economics

    wb = WildberriesTariffs()
    absent = wb.calc_logistics(volume_l=1, qty=1, scheme="FBW")
    assert absent["ok"] is False and absent["source"] == "unavailable"
    default_econ = calc_full_economics(
        "wildberries", "FBW", "СЦ", 10, 10.0, 30, "test"
    )
    assert default_econ["ok"] is False
    assert default_econ["logistics"]["source"] == "unavailable"
    monkeypatch.delenv("WB_TOKEN", raising=False)
    no_token_wb = WildberriesTariffs()
    assert no_token_wb.calc_logistics(volume_l=1, qty=1, scheme="FBW", warehouse="Central")["source"] == "unavailable"
    fallback = wb.calc_logistics(
        volume_l=10, qty=2, scheme="FBW", allow_fallback=True
    )
    assert fallback["ok"] is True and fallback["source"] == "fallback"
    assert fallback["reason"] == "explicit_legacy_scenario_without_warehouse"
    assert fallback["limitations"] == "fallback constants are not API tariff evidence"
    assert fallback["logistics_cost"] == Decimal("70.00")


def test_e2e_03_finance_report_aggregation_cursor_and_204():
    pages = {
        0: (200, [_line(rrdId=1), _line(rrdId=2, sellerOperName="return",
                                  forPay="-80", deliveryService="0")]),
        2: (200, [_line(rrdId=3, sellerOperName="sale", forPay="20",
                          deliveryService="1.10")]),
        3: (204, None),
    }
    seen = []

    def fetch(report_id, cursor):
        seen.append((report_id, cursor))
        return pages[cursor]

    report = finance.finance_view(fetch, 2, "2026-12-01", "2026-12-07")
    assert seen == [(2, 0), (2, 2), (2, 3)]
    assert report["rows"] == 3
    assert report["traversal_complete"] is True
    assert report["settlement_confirmed"] is False
    assert report["by_operation"]["sale"]["forPay"] == Decimal("100")
    assert report["by_operation"]["return"]["forPay"] == Decimal("-80")
    assert report["by_operation"]["sale"]["deliveryService"] == Decimal("5.30")
    assert report["by_operation"]["sale"]["penalty"] is None
    assert finance.finance_view(lambda *_: (204, None), 2, "2026-12-01", "2026-12-07")["currency"] is None
    with pytest.raises(ValueError):
        finance.finance_view(lambda *_: (500, None), 2, "2026-12-01", "2026-12-07")
    with pytest.raises(ValueError):
        finance.finance_view(
            lambda rid, c: (200, [_line(rrdId=1)]) if c == 0 else (200, [_line(rrdId=1)]),
            2, "2026-12-01", "2026-12-07",
        )


def test_e2e_04_storage_identity_and_documents_archive_boundary():
    row = dict(source_row_id="s1", currency="RUB", date="2026-12-01",
               warehouse="synthetic-warehouse", warehousePrice="5")
    # Raw rows without bounded completeness evidence are not an actual total.
    assert finance.storage_total([row, row]) is None
    week = [
        dict(row, source_row_id=f"s{day}", date=f"2026-12-{day:02d}",
             warehousePrice="5" if day == 1 else "0")
        for day in range(1, 8)
    ]
    evidence = {
        "status": 200, "documented_terminal": True,
        "contract_ref": "sources/wb_openapi_2026-12-15/12-reports.yaml#getV1PaidStorageTasksTaskIdDownload",
        "task_id": "synthetic-task", "task_status": "done",
        "response_sha256": "a" * 64,
    }
    traversal = finance.build_storage_traversal(
        [*week, week[0]], period_start="2026-12-01", period_end="2026-12-07",
        terminal_evidence=evidence, complete=True, terminal_status=200,
        task_id="synthetic-task",
        pages=[{"page_index": 0, "status": 200, "row_count": 8,
                "response_sha256": "a" * 64}],
    )
    assert finance.storage_total(traversal) is None
    assert traversal.completeness_state == "partial"
    assert finance.storage_validation(traversal)["observed_storage_sum"] == Decimal("5")
    with pytest.raises(ValueError):
        finance.storage_total([row, dict(row, warehousePrice="7")])
    assert finance.storage_total([dict(row, warehousePrice=None)]) is None
    partial = finance.build_storage_traversal(
        [row], period_start="2026-12-01", period_end="2026-12-07",
        terminal_evidence=None, complete=False,
    )
    assert partial.completeness_state == "partial"
    assert finance.storage_total(partial) is None

    def archive(name, body):
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as z:
            z.writestr(name, body)
        return out.getvalue()

    nested = archive("statement.pdf", b"%PDF-1.4")
    assert finance.inspect_documents(archive("outer.zip", nested)) == {".zip": 1, ".pdf": 1}
    for bad in [
        archive("../escape.pdf", b"%PDF-1.4"),
        archive("note.txt", b"hello"),
        archive("empty.pdf", b""),
    ]:
        with pytest.raises(ValueError):
            finance.inspect_documents(bad)


def test_e2e_05_consolidated_view_separates_actual_and_estimated():
    rows = [_line()]
    quote = {
        "logistics_cost": Decimal("25.00"),
        "source": "api",
        "estimated": True,
        "warehouse": "Central",
        "tariff_date": "2026-12-15",
    }
    storage = [
        dict(source_row_id=f"s{day}", currency="RUB", date=f"2026-12-{day:02d}",
             warehouse="synthetic-warehouse", warehousePrice="5" if day == 1 else "0")
        for day in range(1, 8)
    ]
    evidence = {
        "status": 200, "documented_terminal": True,
        "contract_ref": "sources/wb_openapi_2026-12-15/12-reports.yaml#getV1PaidStorageTasksTaskIdDownload",
        "task_id": "synthetic-task", "task_status": "done",
        "response_sha256": "a" * 64,
    }
    storage_traversal = finance.build_storage_traversal(
        storage, period_start="2026-12-01", period_end="2026-12-07",
        terminal_evidence=evidence, complete=True, terminal_status=200,
        task_id="synthetic-task",
        pages=[{"page_index": 0, "status": 200, "row_count": 7,
                "response_sha256": "a" * 64}],
    )
    view = finance.consolidated_summary(
        rows, logistics_quote=quote, storage_traversal=storage_traversal
    )
    assert view["rows"] == 1
    assert view["actual_by_operation"]["sale"]["deliveryService"] == Decimal("4.20")
    assert view["actual_by_operation"]["sale"]["forPay"] == Decimal("80")
    assert view["logistics_estimate"]["estimated"] is True
    assert view["logistics_estimate"]["logistics_cost"] == Decimal("25.00")
    assert view["storage_state"] == "partial"
    assert view["storage_actual"] is None
    assert view["storage_observed"]["amount"] == Decimal("5")
    assert view["storage_observed"]["is_complete_actual_total"] is False
    assert view["storage_completeness"]["completeness_state"] == "partial"
    assert "storage_api_contract_lacks_period_coverage_evidence" in (
        view["storage_completeness"]["completeness_reason"] or ""
    )
    assert "sale.penalty" in view["unknowns"]
    assert view["settlement_confirmed"] is False
    assert "net_profit" not in view
