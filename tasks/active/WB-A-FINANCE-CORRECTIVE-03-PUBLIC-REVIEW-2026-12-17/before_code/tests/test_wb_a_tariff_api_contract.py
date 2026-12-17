"""Regression tests for the M0-WB-A live-verified WB tariff logistics contract.

Pinned facts from live 2026-12-15 calls:
- GET /api/v1/tariffs/box requires query parameter `date`;
- the response shape is response.data.warehouseList with money values like
  "78,2" (comma decimal separator);
- the previous adapter neither sent `date` nor parsed warehouseList, so it
  silently fell through to the 35.0 fallback constant.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from operations.wizards.core.tariff_adapters import WildberriesTariffs


@pytest.fixture
def wb_adapter():
    return WildberriesTariffs(token="test_token")


class _FakeResponse:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


class _FakeClient:
    captured: dict = {}

    def __init__(self, *args, **kwargs):
        pass

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def get(self, url, headers=None, params=None):
        type(self).captured = {"url": url, "headers": headers, "params": params}
        return _FakeResponse({
            "response": {
                "data": {
                    "currency": "RUB",
                    "warehouseList": [
                        {
                            "warehouseName": "Склад А",
                            "boxDeliveryBase": "78,2",
                            "boxDeliveryLiter": "23,8",
                            "boxStorageBase": "2,5",
                        },
                        {
                            "warehouseName": "Склад Б",
                            "boxDeliveryBase": "100,0",
                        },
                    ],
                }
            }
        })


def test_box_tariff_request_has_required_date_and_parses_warehouse_list(wb_adapter, tmp_path, monkeypatch):
    monkeypatch.setattr(wb_adapter, "_cache_dir", tmp_path)
    monkeypatch.setattr("httpx.Client", _FakeClient)

    result = wb_adapter.calc_logistics(
        volume_l=10.0, qty=100, scheme="FBW", box_type="box",
        warehouse="Склад А", date="2026-12-14",
    )

    assert result["ok"] is True
    assert result["source"] == "api"
    assert result["logistics_cost"] == Decimal("29240.00")
    assert result["per_unit"] == Decimal("292.40")
    assert result["tariff_date"] == "2026-12-14"
    assert result["warehouse"] == "Склад А"
    assert _FakeClient.captured["params"] == {"date": "2026-12-14"}


def test_pallet_tariff_parses_pallet_base_from_real_shape(wb_adapter, tmp_path, monkeypatch):
    monkeypatch.setattr(wb_adapter, "_cache_dir", tmp_path)

    class PalletClient(_FakeClient):
        def get(self, url, headers=None, params=None):
            type(self).captured = {"url": url, "headers": headers, "params": params}
            return _FakeResponse({
                "response": {
                    "data": {
                        "currency": "RUB",
                        "warehouseList": [
                            {"warehouseName": "Атакент", "palletDeliveryValueBase": "32,2"},
                        ],
                    }
                }
            })

    monkeypatch.setattr("httpx.Client", PalletClient)
    result = wb_adapter.calc_logistics(
        volume_l=1.0, qty=1, scheme="FBW", box_type="pallet",
        warehouse="Атакент", date="2026-12-14",
    )

    assert result["ok"] is True
    assert result["source"] == "api"
    assert result["logistics_cost"] == Decimal("32.20")
    assert PalletClient.captured["params"] == {"date": "2026-12-14"}
