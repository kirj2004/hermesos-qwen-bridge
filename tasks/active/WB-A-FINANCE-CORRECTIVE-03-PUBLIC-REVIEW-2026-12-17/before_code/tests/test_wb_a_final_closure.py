"""WB-A Finance CLOSE-03 regression tests: storage contract and E2E closure.

All API transport is replaced at the httpx boundary. No network, no real
credentials, no buyer PII. Actual report values are synthetic fixtures.
"""

from __future__ import annotations

import io
import zipfile
from decimal import Decimal

import pytest

from operations.wizards.core import wb_finance as finance
from operations.wizards.core.tariff_adapters import WildberriesTariffs
from operations.wizards.core.tariffs import calc_full_economics
from operations.wizards.marketplaces.wildberries.adapter import WildberriesAdapter


class _Resp:
    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload


class _Client:
    captured = []
    box_payload = None
    pallet_payload = None

    def __init__(self, *args, **kwargs):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def get(self, url, headers=None, params=None):
        type(self).captured.append({"url": url, "headers": headers, "params": params})
        if url.endswith("/api/v1/tariffs/box"):
            return _Resp(type(self).box_payload)
        if url.endswith("/api/v1/tariffs/pallet"):
            return _Resp(type(self).pallet_payload)
        raise AssertionError("unexpected url " + url)


def _box_payload(**overrides):
    warehouse = {
        "warehouseName": "Central",
        "boxStorageBase": "0,14",
        "boxStorageLiter": "0,07",
        "boxStorageCoefExpr": "115",
        "boxDeliveryBase": "78,2",
        "boxDeliveryLiter": "23,8",
        "boxDeliveryMarketplaceBase": "15",
        "boxDeliveryMarketplaceLiter": "5",
        "boxDeliveryCoefExpr": "115",
    }
    warehouse.update(overrides)
    return {
        "response": {
            "data": {
                "currency": "RUB",
                "dtTillMax": "2026-12-22",
                "warehouseList": [warehouse],
            }
        }
    }


def _pallet_payload(**overrides):
    warehouse = {
        "warehouseName": "Атакент",
        "palletStorageValueExpr": "35,65",
        "palletStorageExpr": "155",
        "palletDeliveryValueBase": "32,2",
        "palletDeliveryValueLiter": "1,1",
    }
    warehouse.update(overrides)
    return {
        "response": {
            "data": {
                "currency": "RUB",
                "dtTillMax": "2026-12-22",
                "warehouseList": [warehouse],
            }
        }
    }


@pytest.fixture
def transport(monkeypatch, tmp_path):
    monkeypatch.setenv("WB_TOKEN", "synthetic-test-token")
    monkeypatch.setattr("operations.wizards.core.tariff_adapters.wildberries._CACHE_DIR", tmp_path)
    _Client.captured = []
    _Client.box_payload = _box_payload()
    _Client.pallet_payload = _pallet_payload()
    monkeypatch.setattr("httpx.Client", _Client)
    monkeypatch.setattr(
        WildberriesTariffs, "fetch_commission",
        lambda self, category: {"ok": True, "by_subject": {}},
    )
    return _Client


def test_storage_box_uses_official_api_formula_without_reapplying_coefficient(transport):
    result = WildberriesTariffs(token="synthetic-test-token").calc_storage(
        days=30, volume_l=10, scheme="FBW", warehouse="Central", date="2026-12-15"
    )
    assert result["ok"] is True
    assert result["state"] == "estimated"
    assert result["storage_kind"] == "estimated"
    assert result["source"] == "api"
    assert result["estimated"] is True
    # 0.14 + 9 * 0.07 = 0.77 RUB/litre/day; * 30 days = 23.10
    assert result["per_unit_per_day"] == Decimal("0.77")
    assert result["storage_cost"] == Decimal("23.10")
    assert result["coefficient_applied"] is False
    assert result["tariff_fields"] == {
        "boxStorageBase": "0.14",
        "boxStorageLiter": "0.07",
    }
    assert result["warehouse"] == "Central"
    assert result["tariff_date"] == "2026-12-15"
    assert transport.captured[0]["url"].endswith("/api/v1/tariffs/box")
    assert transport.captured[0]["params"] == {"date": "2026-12-15"}
    assert "not actual seller storage" in result["limitations"]


def test_storage_pallet_uses_monopallet_quantity_without_reapplying_coefficient(transport):
    result = WildberriesTariffs(token="synthetic-test-token").calc_storage(
        days=30, volume_l=1, scheme="FBW", box_type="pallet",
        warehouse="Атакент", date="2026-12-15", monopallet_qty=2,
    )
    assert result["ok"] is True
    # 35.65 per monopallet/day * 2 monopallet units * 30 days = 2139.00
    assert result["per_unit_per_day"] == Decimal("71.30")
    assert result["storage_cost"] == Decimal("2139.00")
    assert result["coefficient_applied"] is False
    assert result["box_type"] == "pallet"
    assert result["monopallet_qty"] == 2
    assert transport.captured[0]["url"].endswith("/api/v1/tariffs/pallet")


@pytest.mark.parametrize(
    "kwargs,reason",
    [
        ({"scheme": "FBW", "volume_l": 10, "days": 30}, "warehouse_required"),
        ({"scheme": "FBW", "volume_l": 10, "days": 30, "warehouse": "Absent",
          "date": "2026-12-15"}, "missing_or_invalid_storage_tariff"),
        ({"scheme": "FBW", "volume_l": 1.5, "days": 30, "warehouse": "Central",
          "date": "2026-12-15"}, "unsupported_fractional_volume"),
        ({"scheme": "FBS", "volume_l": 10, "days": 30, "warehouse": "Central",
          "date": "2026-12-15"}, "unsupported_tariff_basis"),
        ({"scheme": "FBW", "volume_l": 10, "days": -1, "warehouse": "Central",
          "date": "2026-12-15"}, "invalid_input"),
        ({"scheme": "FBW", "volume_l": 10, "days": 30, "warehouse": "Central",
          "date": "2026-12-15", "monopallet_qty": -1}, "invalid_input"),
    ],
)
def test_storage_unavailable_is_never_zero(transport, kwargs, reason):
    result = WildberriesTariffs(token="synthetic-test-token").calc_storage(**kwargs)
    assert result["ok"] is False
    assert result["state"] == "unavailable"
    assert result["storage_cost"] is None
    assert result["reason"] == reason


def test_storage_unavailable_for_no_credentials_and_bad_contract(monkeypatch, transport):
    no_token = WildberriesTariffs(token="")
    result = no_token.calc_storage(
        days=30, volume_l=10, scheme="FBW", warehouse="Central", date="2026-12-15"
    )
    assert result["ok"] is False and result["reason"] == "no_credentials"
    assert result["storage_cost"] is None

    _Client.box_payload = _box_payload(boxStorageBase=None)
    bad = WildberriesTariffs(token="synthetic-test-token").calc_storage(
        days=30, volume_l=10, scheme="FBW", warehouse="Central", date="2026-12-15"
    )
    assert bad["ok"] is False and bad["reason"] == "missing_or_invalid_storage_tariff"

    _Client.box_payload = _box_payload()
    payload = _box_payload()
    payload["response"]["data"]["currency"] = "KZT"
    _Client.box_payload = payload
    currency = WildberriesTariffs(token="synthetic-test-token").calc_storage(
        days=30, volume_l=10, scheme="FBW", warehouse="Central", date="2026-12-15"
    )
    assert currency["ok"] is False and currency["reason"] == "unknown_currency"


def test_storage_expired_tariff_is_unavailable(transport):
    result = WildberriesTariffs(token="synthetic-test-token").calc_storage(
        days=30, volume_l=10, scheme="FBW", warehouse="Central", date="2026-12-23"
    )
    assert result["ok"] is False and result["reason"] == "expired"
    assert result["storage_cost"] is None


def test_storage_legacy_fallback_requires_explicit_permission(transport):
    wb = WildberriesTariffs(token="synthetic-test-token")
    default = wb.calc_storage(days=30, volume_l=10, scheme="FBW")
    assert default["ok"] is False and default["source"] == "unavailable"
    assert default["storage_cost"] is None
    explicit = wb.calc_storage(
        days=30, volume_l=10, scheme="FBW", allow_fallback=True
    )
    assert explicit["ok"] is True and explicit["source"] == "fallback"
    assert explicit["estimated"] is True and explicit["state"] == "estimated"
    assert explicit["storage_cost"] == Decimal("24.00")
    assert explicit["reason"] == "explicit_legacy_storage_estimate"
    assert "not API storage tariff evidence" in explicit["limitations"]


def test_calc_full_economics_keeps_unavailable_storage_out_of_confirmed_total(transport):
    result = calc_full_economics(
        "wildberries", "FBW", "СЦ", 1, 10.0, 30, "test",
        warehouse="Central", date="2026-12-15",
    )
    assert result["ok"] is True
    assert result["storage_state"] == "estimated"
    assert result["storage"]["source"] == "api"
    assert result["estimated"] is True
    assert result["confirmed_total_cost"] is None
    assert result["total_cost"] == (
        result["breakdown"]["processing_cost"]
        + result["breakdown"]["logistics_cost"]
        + result["breakdown"]["storage_cost"]
    )
    # Storage unavailable (no warehouse, no explicit permission) makes the
    # economics unavailable rather than treating storage as zero. Supply the
    # explicit legacy fallback only for the permissioned test.
    fallback = calc_full_economics(
        "wildberries", "FBW", "СЦ", 1, 10.0, 30, "test", allow_fallback=True
    )
    assert fallback["ok"] is True
    assert fallback["storage"]["source"] == "fallback"
    assert fallback["estimated"] is True and fallback["confirmed_total_cost"] is None
    assert fallback["breakdown"]["storage_cost"] == Decimal("24.00")
    assert fallback["total_cost"] == sum(
        (fallback["breakdown"][k] for k in ("processing_cost", "logistics_cost", "storage_cost")),
        Decimal("0"),
    )


def test_calc_full_economics_missing_storage_is_unavailable(transport):
    # Logistics API works for FBS, but WB storage is not applicable to FBS;
    # storage must not become zero or a legacy constant in the total.
    result = calc_full_economics(
        "wildberries", "FBS", "СЦ", 1, 10.0, 30, "test",
        warehouse="Central", date="2026-12-15",
    )
    assert result["ok"] is False
    assert result["total_cost"] is None
    assert result["storage"]["state"] == "unavailable"
    assert result["storage"]["reason"] == "unsupported_tariff_basis"
    assert "storage" in result["unavailable_components"]


def _report_row(**updates):
    row = {
        "reportId": 7,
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
        "paidStorage": "3,7",
    }
    row.update(updates)
    return row


def test_e2e_02_storage_actual_is_normalized_and_missing_is_none():
    adapter = WildberriesAdapter()
    sale = adapter.normalize_sales_report([_report_row()])[0]
    assert sale.storage_rub == 3.7
    missing = adapter.normalize_sales_report([_report_row(paidStorage=None)])[0]
    assert missing.storage_rub is None
    ret = adapter.normalize_sales_report([
        _report_row(rrdId=2, sellerOperName="return", quantity=-1,
                    retailAmount="-100", forPay="-80", paidStorage="-1,5")
    ])[0]
    assert ret.storage_rub == -1.5


def test_e2e_06_report_pagination_duplicates_and_corrections():
    rows = [
        _report_row(rrdId=1),
        _report_row(rrdId=1),  # identical duplicate is idempotent
        _report_row(rrdId=2, sellerOperName="return", quantity=-1,
                    retailAmount="-100", forPay="-80", deliveryService="0",
                    paidStorage="0"),
        _report_row(rrdId=3, sellerOperName="adjustment", forPay="5",
                    ppvzSalesCommission="0", acquiringFee="0",
                    deliveryService="0", paidStorage="0", retailAmount="0"),
    ]
    pages = {0: (200, rows[:2]), 1: (200, rows[1:]), 3: (204, None)}
    seen = []

    def fetch(rid, cursor):
        seen.append((rid, cursor))
        return pages[cursor]

    report = finance.finance_view(fetch, 7, "2026-12-01", "2026-12-07")
    assert seen == [(7, 0), (7, 1), (7, 3)]
    assert report["rows"] == 3
    assert report["by_operation"]["sale"]["forPay"] == Decimal("80")
    assert report["by_operation"]["return"]["forPay"] == Decimal("-80")
    assert report["by_operation"]["adjustment"]["forPay"] == Decimal("5")
    assert report["net_profit"] is None
    assert report["settlement_confirmed"] is False
    with pytest.raises(ValueError):
        finance.statement([
            _report_row(rrdId=1),
            _report_row(rrdId=1, forPay="81"),
        ])


def _zip_bytes(members):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in members:
            zf.writestr(name, data)
    return buf.getvalue()


def test_e2e_07_documents_nested_zip_and_path_traversal_rejected():
    inner = _zip_bytes([("inner.pdf", b"%PDF-1.4 synthetic")])
    outer = _zip_bytes([("report.pdf", b"%PDF-1.4 synthetic"), ("nested.zip", inner)])
    counts = finance.inspect_documents(outer)
    assert counts == {".pdf": 2, ".zip": 1}
    for bad_name in ("../escape.pdf", "/abs.pdf", "evil.exe"):
        bad = _zip_bytes([(bad_name, b"%PDF-1.4 synthetic")])
        with pytest.raises(ValueError):
            finance.inspect_documents(bad)


def test_e2e_08_consolidated_view_separates_actual_estimated_unavailable():
    rows = [_report_row(), _report_row(rrdId=2, sellerOperName="return",
                                      quantity=-1, forPay="-80",
                                      deliveryService="0", paidStorage="0")]
    storage_actual_rows = [
        {"source_row_id": f"s{day}", "currency": "RUB", "date": f"2026-12-{day:02d}",
         "warehouse": "synthetic-warehouse",
         "warehousePrice": "5,5" if day == 1 else "0"}
        for day in range(1, 8)
    ]
    storage_evidence = {
        "status": 200, "documented_terminal": True,
        "contract_ref": "sources/wb_openapi_2026-12-15/12-reports.yaml#getV1PaidStorageTasksTaskIdDownload",
        "task_id": "synthetic-task", "task_status": "done",
        "response_sha256": "a" * 64,
    }
    storage_traversal = finance.build_storage_traversal(
        storage_actual_rows, period_start="2026-12-01", period_end="2026-12-07",
        terminal_evidence=storage_evidence, complete=True, terminal_status=200,
        task_id="synthetic-task",
        pages=[{"page_index": 0, "status": 200, "row_count": 7,
                "response_sha256": "a" * 64}],
    )
    actual = finance.finance_overview(
        rows, storage_traversal=storage_traversal,
        logistics_quote={"logistics_cost": Decimal("25"), "source": "api",
                         "estimated": True, "reason": None, "warehouse": "Central",
                         "tariff_date": "2026-12-15", "limitations": "tariff estimate"},
    )
    assert actual["storage_state"] == "partial"
    assert actual["storage_actual"] is None
    assert actual["storage_observed"]["amount"] == Decimal("5.5")
    assert actual["storage_observed"]["is_complete_actual_total"] is False
    assert actual["storage_completeness"]["completeness_state"] == "partial"
    assert "storage_api_contract_lacks_period_coverage_evidence" in (
        actual["storage_completeness"]["completeness_reason"] or ""
    )
    assert actual["storage_estimate"] is None
    assert actual["actual_by_operation"]["sale"]["paidStorage"] == Decimal("3.7")
    assert actual["settlement_confirmed"] is False
    assert actual["net_profit"] is None
    assert actual["logistics_state"] == "estimated"

    estimated = finance.finance_overview(
        rows, storage_estimate={
            "ok": True, "state": "estimated", "storage_cost": Decimal("23.10"),
            "source": "api", "estimated": True, "reason": None,
            "warehouse": "Central", "tariff_date": "2026-12-15",
            "limitations": "API tariff estimate",
        },
    )
    assert estimated["storage_state"] == "estimated"
    assert estimated["storage_actual"] is None
    assert estimated["storage_estimate"]["storage_cost"] == Decimal("23.10")
    assert estimated["estimated_sources"] == ["tariffs_storage"]
    assert estimated["unavailable_fields"] == []

    unavailable = finance.finance_overview(rows)
    assert unavailable["storage_state"] == "unavailable"
    assert unavailable["storage_actual"] is None
    assert unavailable["storage_estimate"] is None
    assert unavailable["storage_state"] != "estimated"
    assert "storage_unavailable" in unavailable["unknowns"]
    assert unavailable["net_profit"] is None


def test_e2e_01_finance_overview_records_sources_and_limitations():
    rows = [_report_row()]
    view = finance.finance_overview(
        rows,
        logistics_quote={"logistics_cost": None, "source": "unavailable",
                         "estimated": None, "reason": "warehouse_required",
                         "warehouse": None, "tariff_date": None,
                         "limitations": "missing warehouse"},
    )
    assert view["overview"] is True
    # Raw untyped rows are explicitly partial, not an actual source claim.
    assert view["actual_sources"] == []
    assert view["completeness_state"] == "unverified"
    assert view["traversal_complete"] is False
    assert view["logistics_state"] == "unavailable"
    assert "estimated_logistics" in view["unknowns"]
    assert view["storage_state"] == "unavailable"
    assert "storage_unavailable" in view["unknowns"]
    assert view["limitations"]
