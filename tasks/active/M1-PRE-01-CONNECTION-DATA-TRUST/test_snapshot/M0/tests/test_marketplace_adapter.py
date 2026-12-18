#!/usr/bin/env python3
"""Тесты для мультимаркетплейсных адаптеров.

Все тесты — БЕЗ сети (mock requests, monkeypatch kvv_spp).
"""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

# Настройка пути для импорта
WIZARDS_DIR = Path(__file__).resolve().parent.parent / "wizards"
if str(WIZARDS_DIR) not in sys.path:
    sys.path.insert(0, str(WIZARDS_DIR))

from wizards.marketplaces.base import (
    MarketplaceAdapter,
    NormalizedProduct,
    NormalizedSaleRow,
)
from wizards.marketplaces.ozon.adapter import OzonAdapter
from wizards.marketplaces.registry import (
    get_adapter,
    list_marketplaces,
)
from wizards.marketplaces.wildberries.adapter import (
    WildberriesAdapter,
)
from wizards.marketplaces.yandex_market.adapter import (
    YandexMarketAdapter,
)
# ruff: noqa: I001


# ═══════════════════════════════════════════════════════════════════════════════
# Тесты расчётов WB используют фиксированную ставку и никогда не обращаются к API.
@pytest.fixture(autouse=True)
def _fixed_wb_commission(monkeypatch):
    from wizards.core import kvv_spp

    monkeypatch.setattr(
        kvv_spp,
        "get_base_kvv",
        lambda _category, _model="fbs": {
            "value": 25.0,
            "source": "test",
            "confidence": "test",
        },
    )


# ТЕСТЫ: WildberriesAdapter
# ═══════════════════════════════════════════════════════════════════════════════


class TestWildberriesAdapter:
    """Тесты для WildberriesAdapter."""

    @pytest.fixture
    def adapter(self):
        return WildberriesAdapter()

    def test_name(self, adapter):
        """name → "wildberries"."""
        assert adapter.name == "wildberries"

    def test_sales_models(self, adapter):
        """sales_models exposes documented WB schemes and variants only."""
        models = adapter.sales_models
        assert "FBS" in models
        assert "FBW" in models
        assert "EDBS" in models
        assert "DBS" in models
        assert "C&C" in models
        assert "DBS_PICKUP_POINT" in models
        assert "DBW" in models
        assert "Booking" not in models

    def test_get_commission_structure(self, adapter):
        """get_commission возвращает {value_pct, source, confidence}."""
        with patch("wizards.core.kvv_spp.get_base_kvv") as mock_kvv:
            mock_kvv.return_value = {
                "value": 25.0,
                "source": "test",
                "confidence": "test",
            }
            result = adapter.get_commission("test_category", "fbs")
            assert "value_pct" in result
            assert "source" in result
            assert "confidence" in result
            assert result["value_pct"] == 25.0

    def test_get_acquiring_pct(self, adapter):
        """get_acquiring_pct → 0.023."""
        assert adapter.get_acquiring_pct() == 0.023

    def test_detect_sales_model_fbs(self, adapter):
        """detect_sales_model reads the documented deliveryType signal."""
        row = {"deliveryType": "fbs"}
        assert adapter.detect_sales_model(row) == "fbs"

    def test_detect_sales_model_fbw(self, adapter):
        """detect_sales_model reads the documented deliveryType signal."""
        row = {"deliveryType": "fbw"}
        assert adapter.detect_sales_model(row) == "fbw"

    def test_calc_payout_matches_kvv_spp(self, adapter):
        """calc_payout идентичен kvv_spp.calc_payout."""
        from wizards.core import kvv_spp

        rrc = 2490.0
        category = "Домкраты"
        model = "fbs"

        # Получаем кВВ через адаптер
        kvv_info = adapter.get_commission(category, model)
        x_pct = kvv_info["value_pct"]

        # Вызываем calc_payout через адаптер
        adapter_result = adapter.calc_payout(rrc, category, model)

        # Вызываем calc_payout напрямую через kvv_spp
        direct_result = kvv_spp.calc_payout(rrc, x_pct, sales_model=model)

        # Результаты должны быть идентичны
        assert adapter_result["payout_rub"] == direct_result["value"]

    def test_calc_payout_10_fbs(self, adapter):
        """calc_payout для 10 FBS SKU."""
        from wizards.core import kvv_spp

        for i in range(10):
            rrc = 1000.0 + i * 100
            category = "test"
            model = "fbs"

            kvv_info = adapter.get_commission(category, model)
            x_pct = kvv_info["value_pct"]

            adapter_result = adapter.calc_payout(rrc, category, model)
            direct_result = kvv_spp.calc_payout(rrc, x_pct, sales_model=model)

            assert adapter_result["payout_rub"] == direct_result["value"]

    def test_calc_payout_10_fbw(self, adapter):
        """calc_payout для 10 FBW SKU."""
        from wizards.core import kvv_spp

        for i in range(10):
            rrc = 1000.0 + i * 100
            category = "test"
            model = "fbw"

            kvv_info = adapter.get_commission(category, model)
            x_pct = kvv_info["value_pct"]

            adapter_result = adapter.calc_payout(rrc, category, model)
            direct_result = kvv_spp.calc_payout(rrc, x_pct, sales_model=model)

            assert adapter_result["payout_rub"] == direct_result["value"]

    def test_normalize_sales_report(self, adapter):
        """normalize_sales_report возвращает NormalizedSaleRow."""
        with patch("wizards.core.kvv_spp.get_base_kvv") as mock_kvv, \
             patch("wizards.core.kvv_spp.detect_sales_model") as mock_detect, \
             patch("wizards.core.kvv_spp.calc_payout") as mock_payout, \
             patch("wizards.core.kvv_spp.calc_wb_fee") as mock_fee:
            mock_kvv.return_value = {"value": 25.0, "source": "test", "confidence": "test"}
            mock_detect.return_value = ("fbs", 0.95)
            mock_payout.return_value = {"value": 1800.0}
            mock_fee.return_value = {"value": 600.0}

            raw_rows = [
                {
                    "sku": "12345",
                    "date": "2026-10-01",
                    "quantity": 1,
                    "forPay": 2490.0,
                    "category": "test",
                    "deliveryType": "fbs",
                    "warehouse_name": "test",
                    "order_type": "test",
                }
            ]

            result = adapter.normalize_sales_report(raw_rows)
            assert len(result) == 1
            assert isinstance(result[0], NormalizedSaleRow)
            assert result[0].marketplace == "wildberries"
            assert result[0].sku_id == "12345"
            assert result[0].sales_model == "fbs"

    def test_fetch_card(self, adapter):
        """fetch_card возвращает словарь."""
        result = adapter.fetch_card("12345")
        assert isinstance(result, dict)
        assert "sku_id" in result


# ═══════════════════════════════════════════════════════════════════════════════
# ТЕСТЫ: OzonAdapter
# ═══════════════════════════════════════════════════════════════════════════════


class TestOzonAdapter:
    """Тесты для OzonAdapter."""

    @pytest.fixture
    def adapter(self):
        return OzonAdapter()

    def test_name(self, adapter):
        """name → "ozon"."""
        assert adapter.name == "ozon"

    def test_sales_models(self, adapter):
        """sales_models includes FBO, FBS, realFBS, and FBP."""
        models = adapter.sales_models
        assert "FBO" in models
        assert "FBS" in models
        assert "realFBS" in models
        assert "FBP" in models

    def test_get_commission(self, adapter):
        """get_commission возвращает базовое значение."""
        result = adapter.get_commission("test", "FBO")
        assert "value_pct" in result
        assert result["value_pct"] == 13.0

    def test_get_acquiring_pct(self, adapter):
        """get_acquiring_pct → 0.015 (доля, не 1.5%)."""
        assert adapter.get_acquiring_pct() == 0.015

    def test_calc_payout(self, adapter):
        """calc_payout не падает."""
        result = adapter.calc_payout(1000.0, "test", "FBO")
        assert "payout_rub" in result
        assert result["payout_rub"] > 0

    def test_detect_sales_model(self, adapter):
        """detect_sales_model не падает."""
        row = {"delivery_schema": "FBO"}
        result = adapter.detect_sales_model(row)
        assert result == "fbo"

    def test_normalize_sales_report(self, adapter):
        """normalize_sales_report не падает."""
        raw_rows = [
            {
                "sku_id": "123",
                "date": "2026-10-01",
                "quantity": 1,
                "revenue": 1000.0,
                "category": "test",
                "delivery_schema": "FBO",
            }
        ]
        result = adapter.normalize_sales_report(raw_rows)
        assert len(result) == 1
        assert isinstance(result[0], NormalizedSaleRow)
        assert result[0].marketplace == "ozon"

    def test_fetch_card(self, adapter):
        """fetch_card normalizes a mocked Seller API response."""
        response = {"items": [{"sku": "123", "name": "Test", "price": 1000.0}]}
        with patch.object(adapter, "_request", return_value=response) as mock_request:
            result = adapter.fetch_card("123")

        mock_request.assert_called_once()
        assert isinstance(result, NormalizedProduct)
        assert result.sku_id == "123"
        assert result.name == "Test"


# ═══════════════════════════════════════════════════════════════════════════════
# ТЕСТЫ: YandexMarketAdapter
# ═══════════════════════════════════════════════════════════════════════════════


class TestYandexMarketAdapter:
    """Тесты для YandexMarketAdapter."""

    @pytest.fixture
    def adapter(self):
        with (
            patch.dict("os.environ", {"YANDEX_MARKET_API_KEY": "test_key"}),
            patch("wizards.marketplaces.yandex_market.adapter.ENV_PATH"),
        ):
            return YandexMarketAdapter()

    def test_name(self, adapter):
        """name → "yandex_market"."""
        assert adapter.name == "yandex_market"

    def test_sales_models(self, adapter):
        """sales_models содержит FBY, FBS, DBS, EXPRESS, LAAS."""
        models = adapter.sales_models
        assert "FBY" in models
        assert "FBS" in models
        assert "DBS" in models
        assert "EXPRESS" in models
        assert "LAAS" in models

    def test_get_commission(self, adapter):
        """get_commission не падает."""
        with patch.object(adapter, "_request") as mock_request:
            mock_request.return_value = {"commission": 15.0}
            result = adapter.get_commission("test", "FBY")
            assert "value_pct" in result

    def test_get_acquiring_pct(self, adapter):
        """get_acquiring_pct → 0.015."""
        assert adapter.get_acquiring_pct() == 0.015

    def test_calc_payout(self, adapter):
        """calc_payout не падает."""
        with patch.object(adapter, "_request") as mock_request:
            mock_request.return_value = {"commission": 15.0}
            result = adapter.calc_payout(1000.0, "test", "FBY")
            assert "payout_rub" in result
            assert result["payout_rub"] > 0

    def test_detect_sales_model(self, adapter):
        """detect_sales_model не падает."""
        row = {"programType": "FBY"}
        result = adapter.detect_sales_model(row)
        assert result == "FBY"

    def test_normalize_sales_report(self, adapter):
        """normalize_sales_report не падает."""
        with patch.object(adapter, "_request") as mock_request:
            mock_request.return_value = {"commission": 15.0}
            raw_rows = [
                {
                    "sku_id": "123",
                    "date": "2026-10-01",
                    "quantity": 1,
                    "revenue": 1000.0,
                    "category": "test",
                    "programType": "FBY",
                }
            ]
            result = adapter.normalize_sales_report(raw_rows)
            assert len(result) == 1
            assert isinstance(result[0], NormalizedSaleRow)
            assert result[0].marketplace == "yandex_market"

    def test_fetch_card(self, adapter):
        """fetch_card не падает."""
        result = adapter.fetch_card("123")
        assert isinstance(result, dict)

    def test_no_network_on_init(self):
        """Инициализация не делает сетевых вызовов."""
        mock_requests = MagicMock()
        with (
            patch.dict("os.environ", {"YANDEX_MARKET_API_KEY": "test_key"}),
            patch("wizards.marketplaces.yandex_market.adapter.ENV_PATH"),
            patch.dict(sys.modules, {"requests": mock_requests}),
        ):
            YandexMarketAdapter()
            mock_requests.get.assert_not_called()


# ═══════════════════════════════════════════════════════════════════════════════
# ТЕСТЫ: Registry
# ═══════════════════════════════════════════════════════════════════════════════


class TestRegistry:
    """Тесты для реестра адаптеров."""

    def test_get_adapter_wildberries(self):
        """get_adapter("wildberries") → WildberriesAdapter."""
        adapter = get_adapter("wildberries")
        assert isinstance(adapter, WildberriesAdapter)

    def test_get_adapter_ozon(self):
        """get_adapter("ozon") → OzonAdapter."""
        adapter = get_adapter("ozon")
        assert isinstance(adapter, OzonAdapter)

    def test_get_adapter_yandex_market(self):
        """get_adapter("yandex_market") → YandexMarketAdapter."""
        with (
            patch.dict("os.environ", {"YANDEX_MARKET_API_KEY": "test_key"}),
            patch("wizards.marketplaces.yandex_market.adapter.ENV_PATH"),
        ):
            adapter = get_adapter("yandex_market")
            assert isinstance(adapter, YandexMarketAdapter)

    def test_get_adapter_unknown(self):
        """get_adapter("unknown") → ValueError."""
        with pytest.raises(ValueError):
            get_adapter("unknown")

    def test_list_marketplaces(self):
        """list_marketplaces → 3 имени."""
        marketplaces = list_marketplaces()
        assert len(marketplaces) == 3
        assert "wildberries" in marketplaces
        assert "ozon" in marketplaces
        assert "yandex_market" in marketplaces


# ═══════════════════════════════════════════════════════════════════════════════
# ТЕСТЫ: NormalizedSaleRow + NormalizedProduct
# ═══════════════════════════════════════════════════════════════════════════════


class TestNormalizedData:
    """Тесты для нормализованных данных."""

    def test_normalized_sale_row(self):
        """NormalizedSaleRow создаётся."""
        row = NormalizedSaleRow(
            marketplace="wildberries",
            sku_id="123",
            date="2026-10-01",
            quantity=1,
            revenue_rub=1000.0,
            commission_rub=250.0,
            logistics_rub=50.0,
            acquiring_rub=23.0,
            payout_rub=677.0,
            sales_model="fbs",
            category="test",
        )
        assert row.marketplace == "wildberries"
        assert row.sku_id == "123"
        assert row.sales_model == "fbs"

    def test_normalized_product(self):
        """NormalizedProduct создаётся."""
        product = NormalizedProduct(
            marketplace="wildberries",
            sku_id="123",
            name="Test Product",
            price=1000.0,
            rating=4.5,
            reviews_count=100,
            seller_id="seller_1",
            category="test",
        )
        assert product.marketplace == "wildberries"
        assert product.sku_id == "123"
        assert product.name == "Test Product"


# ═══════════════════════════════════════════════════════════════════════════════
# ТЕСТЫ: Обратная совместимость
# ═══════════════════════════════════════════════════════════════════════════════


class TestBackwardCompatibility:
    """Тесты обратной совместимости."""

    def test_wb_adapter_calc_payout_equals_kvv_spp(self):
        """WildberriesAdapter.calc_payout == kvv_spp.calc_payout."""
        from wizards.core import kvv_spp

        adapter = WildberriesAdapter()

        test_cases = [
            (1000.0, "test", "fbs"),
            (2490.0, "test", "fbw"),
            (5000.0, "test", "fbs"),
        ]

        for rrc, category, model in test_cases:
            kvv_info = adapter.get_commission(category, model)
            x_pct = kvv_info["value_pct"]

            adapter_result = adapter.calc_payout(rrc, category, model)
            direct_result = kvv_spp.calc_payout(rrc, x_pct, sales_model=model)

            assert adapter_result["payout_rub"] == direct_result["value"], (
                f"Mismatch for rrc={rrc}, category={category}, model={model}: "
                f"adapter={adapter_result['payout_rub']}, direct={direct_result['value']}"
            )

    def test_wb_adapter_is_marketplace_adapter(self):
        """WildberriesAdapter — это MarketplaceAdapter."""
        adapter = WildberriesAdapter()
        assert isinstance(adapter, MarketplaceAdapter)

    def test_ozon_adapter_is_marketplace_adapter(self):
        """OzonAdapter — это MarketplaceAdapter."""
        adapter = OzonAdapter()
        assert isinstance(adapter, MarketplaceAdapter)

    def test_yandex_market_adapter_is_marketplace_adapter(self):
        """YandexMarketAdapter — это MarketplaceAdapter."""
        with (
            patch.dict("os.environ", {"YANDEX_MARKET_API_KEY": "test_key"}),
            patch("wizards.marketplaces.yandex_market.adapter.ENV_PATH"),
        ):
            adapter = YandexMarketAdapter()
            assert isinstance(adapter, MarketplaceAdapter)


# ═══════════════════════════════════════════════════════════════════════════════
# ТЕСТЫ: Импорт
# ═══════════════════════════════════════════════════════════════════════════════


class TestImport:
    """Тесты импорта."""

    def test_import_wildberries_adapter(self):
        """Импорт WildberriesAdapter работает."""
        from wizards.marketplaces.wildberries.adapter import (
            WildberriesAdapter,
        )

        assert WildberriesAdapter is not None

    def test_import_ozon_adapter(self):
        """Импорт OzonAdapter работает."""
        from wizards.marketplaces.ozon.adapter import (
            OzonAdapter,
        )

        assert OzonAdapter is not None

    def test_import_yandex_market_adapter(self):
        """Импорт YandexMarketAdapter работает."""
        from wizards.marketplaces.yandex_market.adapter import (
            YandexMarketAdapter,
        )

        assert YandexMarketAdapter is not None

    def test_import_registry(self):
        """Импорт registry работает."""
        from wizards.marketplaces.registry import (
            get_adapter,
            list_marketplaces,
        )

        assert callable(get_adapter)
        assert callable(list_marketplaces)


if __name__ == "__main__":
    pytest.main([__file__, "-v"])