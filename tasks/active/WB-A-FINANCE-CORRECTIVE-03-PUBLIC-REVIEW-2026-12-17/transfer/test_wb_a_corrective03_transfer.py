"""CORRECTIVE-03 transfer retest on corrected SupplierSales and unfamiliar SupplierOrders.

Offline contract checks only against the pinned 12-reports.yaml snapshot.
No live API calls and no credentials. Historical transfer 001/003 records are
preserved; this is a correction/retest, not a rewritten prediction.
"""

from __future__ import annotations

from pathlib import Path

import yaml

PINNED = (
    Path(__file__).resolve().parents[1]
    / "docs/session_artifacts/WB-A-FINANCE-FINAL-CONSOLIDATION-2026-12-15"
    / "sources/wb_openapi_2026-12-15/12-reports.yaml"
)


def _load():
    return yaml.safe_load(PINNED.read_text(encoding="utf-8"))


def _get(data, path):
    return data["paths"][path]["get"]


def _params(data, spec):
    out = []
    for param in spec.get("parameters", []):
        if "$ref" in param:
            name = param["$ref"].rsplit("/", 1)[-1]
            param = data["components"]["parameters"][name]
        out.append(param)
    return {p["name"]: p for p in out}


def test_c03_transfer_supplier_sales_corrections_from_sealed_003():
    data = _load()
    spec = _get(data, "/api/v1/supplier/sales")
    assert spec["operationId"] == "getV1SupplierSales"
    assert spec.get("requestBody") is None
    assert spec["security"] == [{"HeaderApiKey": []}]
    params = _params(data, spec)
    assert set(params) == {"dateFrom", "flag"}
    assert params["dateFrom"]["required"] is True
    assert params["dateFrom"]["in"] == "query"
    assert "последнего изменения" in params["dateFrom"]["description"]
    assert "RFC3339" in params["dateFrom"]["description"]
    assert params["flag"]["required"] is False
    assert "80000" in params["flag"]["description"]
    assert "flag=1" in params["flag"]["description"]
    assert "dateTo" not in params and "page" not in params and "limit" not in params
    schema = spec["responses"]["200"]["content"]["application/json"]["schema"]
    assert schema["type"] == "array"
    assert schema["items"]["$ref"] == "#/components/schemas/SalesItem"
    sales_item = data["components"]["schemas"]["SalesItem"]
    assert "currency" not in sales_item["properties"]
    assert set(spec["responses"]) == {"200", "400", "401", "402", "403", "429"}


def test_c03_transfer_unfamiliar_supplier_orders_contract():
    data = _load()
    spec = _get(data, "/api/v1/supplier/orders")
    assert spec["operationId"] == "getV1SupplierOrders"
    assert spec.get("requestBody") is None
    assert spec["security"] == [{"HeaderApiKey": []}]
    params = _params(data, spec)
    assert set(params) == {"dateFrom", "flag"}
    assert params["dateFrom"]["required"] is True
    assert "последнего изменения" in params["dateFrom"]["description"]
    assert "RFC3339" in params["dateFrom"]["description"]
    assert "UTC+3" in params["dateFrom"]["description"]
    assert params["flag"]["required"] is False
    assert params["flag"]["schema"]["default"] == 0
    flag_description = params["flag"]["description"]
    assert "80000" in flag_description
    assert "flag=1" in flag_description
    assert "lastChangeDate" in flag_description
    assert "dateTo" not in params and "page" not in params and "limit" not in params
    schema = spec["responses"]["200"]["content"]["application/json"]["schema"]
    assert schema["type"] == "array"
    assert schema["items"]["$ref"] == "#/components/schemas/OrdersItem"
    orders_item = data["components"]["schemas"]["OrdersItem"]
    assert "currency" not in orders_item["properties"]
    assert {"date", "lastChangeDate", "srid", "isCancel"} <= set(orders_item["properties"])
    assert set(spec["responses"]) == {"200", "400", "401", "402", "403", "429"}
    description = spec["description"]
    assert "80000" in description
    assert "пустой массив" in description
    assert "lastChangeDate" in description
    assert "90 дней" in description
    assert "30 минут" in description
    assert "предварительными" in description
