import io
import zipfile
from decimal import Decimal

import pytest

from operations.wizards.core import wb_finance as finance
from operations.wizards.core.multi_marketplace import compare_pnl
from operations.wizards.core.tariff_adapters import WildberriesTariffs
from operations.wizards.marketplaces.wildberries.adapter import WildberriesAdapter


@pytest.fixture
def rates(monkeypatch, tmp_path):
    warehouse = {"warehouseName": "Central", "boxDeliveryBase": "78,2",
                 "boxDeliveryLiter": "23.8", "palletDeliveryValueBase": "32,2",
                 "boxDeliveryMarketplaceBase": "15", "boxDeliveryMarketplaceLiter": "5"}
    data = {"currency": "RUB", "warehouseList": [{"warehouseName": "Other"}, warehouse]}
    monkeypatch.setenv("WB_TOKEN", "synthetic")
    monkeypatch.setattr("operations.wizards.core.tariff_adapters.wildberries._CACHE_DIR", tmp_path)

    class Client:
        def __init__(self, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def get(self, url, headers, params):
            assert params["date"] == "2026-12-15"
            return self

        def raise_for_status(self):
            if data.get("error"):
                import httpx
                raise httpx.ConnectError("simulated")

        def json(self):
            return {"response": {"data": data}}

    monkeypatch.setattr("httpx.Client", Client)
    return data, warehouse


def quote(name="Central", **kwargs):
    return WildberriesTariffs().calc_logistics(
        kwargs.pop("litres", 1), 1, "FBW", date="2026-12-15", warehouse=name, **kwargs
    )


@pytest.mark.parametrize("name", [None, "", 1, " Central", "Unknown"])
def test_no_substitution(rates, name):
    assert quote(name)["source"] == "unavailable"


@pytest.mark.parametrize("bad", [None, "", "-", "NaN", "-3", True, 1.1])
def test_bad_rate(rates, bad):
    rates[1]["boxDeliveryBase"] = bad
    assert quote()["logistics_cost"] is None


def test_sources(rates):
    data, row = rates
    row["boxDeliveryBase"] = "0"
    assert quote()["logistics_cost"] == 0
    del row["boxDeliveryBase"]
    assert not quote()["ok"]
    assert not quote(None, allow_fallback=False)["ok"]
    assert quote(None, allow_fallback=True)["source"] == "fallback"
    assert not quote(litres=1000, box_type="pallet")["ok"]
    row["palletDeliveryValueLiter"] = "10"
    assert quote(litres=3, box_type="pallet")["logistics_cost"] == Decimal("52.2")
    data["warehouseList"].append(row)
    assert not quote(box_type="pallet")["ok"]
    data["error"] = True
    assert not quote()["ok"]


def test_real_pnl(rates, monkeypatch):
    from operations.tools import wb_api
    from operations.wizards.core.wb_credentials import StaticCredentialProvider

    monkeypatch.setattr(wb_api, "fetch_tariffs_commission", lambda **kw: {
        "ok": True, "by_subject": {1: {"subject_name": "Домкраты", "fbs_marketplace": 15}}
    })
    data = compare_pnl(
        "sample", ["wildberries"], volume_l=3, model="FBS",
        warehouse="Central", tariff_date="2026-12-15", strict=True,
        credential_provider=StaticCredentialProvider("synthetic-test-token"),
    )
    wb = data["wildberries"]
    assert wb["logistics_quote"]["source"] == "api"
    assert wb["logistics"] == 25
    assert wb["estimated_after_logistics"] == pytest.approx(wb["payout"] - 25)
    assert WildberriesAdapter().get_logistics_cost(1) is None


def line(**updates):
    return dict({"reportId": 2, "rrdId": 1, "dateFrom": "2026-12-01",
                 "dateTo": "2026-12-07", "sellerOperName": "sale", "currency": "RUB",
                 "forPay": "80", "retailAmount": "100", "acquiringFee": "2",
                 "ppvzSalesCommission": "18", "deliveryService": "4,20"}, **updates)


@pytest.mark.parametrize("value", [None, "0", "3", "-4"])
def test_actual(value):
    row = line(deliveryService=value)
    sale = WildberriesAdapter().normalize_sales_report([row])[0]
    assert sale.logistics_rub == (float(value) if value is not None else None)
    assert sale.payout_rub == 80 and sale.revenue_rub == 100
    assert sale.commission_rub == 18 and sale.acquiring_rub == 2
    del row["deliveryService"]
    assert WildberriesAdapter().normalize_sales_report([row])[0].logistics_rub is None


def view(fn):
    return finance.finance_view(fn, 2, "2026-12-01", "2026-12-07")


def test_report():
    pages = {0: (200, [line()]), 1: (200, [line(rrdId=2, sellerOperName="return", forPay="-80")]),
             2: (204, None)}
    report = view(lambda rid, cursor: pages[cursor])
    assert report["rows"] == 2 and not report["settlement_confirmed"]
    assert report["by_operation"]["sale"]["deliveryService"] == Decimal("4.20")
    assert report["by_operation"]["return"]["forPay"] == -80
    assert report["by_operation"]["sale"]["penalty"] is None
    assert finance.statement([line(), line()])["rows"] == 1
    assert view(lambda *_: (204, None))["currency"] is None


@pytest.mark.parametrize("response", [(500, None), (200, []), (200, None), (200, [line()]),
                                      (200, [line(currency="EUR")]), (200, [line(reportId=1)]),
                                      (200, [line(dateTo="2026-12-08")]), (200, [line(rrdId=None)])])
def test_incomplete(response):
    with pytest.raises(ValueError):
        view(lambda *_: response)


def test_storage():
    row = dict(source_row_id="x", currency="RUB", date="2026-12-01",
               warehouse="synthetic-warehouse", warehousePrice="5")
    # A single observed row is not proof of a complete period.
    assert finance.storage_total([row]) is None
    # Exact duplicate is idempotent; conflicting identity is an error.
    assert finance.storage_total([row, row]) is None
    week = [
        dict(row, source_row_id=f"x{day}", date=f"2026-12-{day:02d}",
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
    for extra in [dict(row, currency="KZT"), dict(row, date="invalid"),
                  dict(row, warehousePrice="6")]:
        with pytest.raises(ValueError):
            finance.storage_total([row, extra])


def archive(name, body):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr(name, body)
    return out.getvalue()


def test_documents():
    nested = archive("statement.pdf", b"%PDF-1.4")
    assert finance.inspect_documents(archive("a.zip", nested)) == {".zip": 1, ".pdf": 1}
    with pytest.raises(ValueError):
        finance.inspect_documents(archive("../a.pdf", b"%PDF-1.4"))
