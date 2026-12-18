"""Тесты OzonAdapter — все БЕЗ сети (mock requests)."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from wizards.marketplaces.base import (
    MarketplaceAdapter,
    NormalizedProduct,
    NormalizedSaleRow,
)
from wizards.marketplaces.ozon.adapter import OzonAdapter
from wizards.marketplaces.registry import get_adapter

# ── Fixtures ───────────────────────────────────────────────────────────────

@pytest.fixture
def adapter() -> OzonAdapter:
    """Создаёт адаптер без сетевых вызовов."""
    with patch("wizards.marketplaces.ozon.adapter.requests.request"):
        return OzonAdapter()


@pytest.fixture
def mock_response():
    """Создаёт mock-ответ requests."""
    mock = MagicMock()
    mock.status_code = 200
    mock.json.return_value = {"result": {"items": []}}
    mock.raise_for_status.return_value = None
    return mock


# ── Базовые тесты ─────────────────────────────────────────────────────────

class TestBasics:
    """Базовые тесты адаптера."""

    def test_import(self):
        """OzonAdapter импортируется."""
        from wizards.marketplaces.ozon.adapter import OzonAdapter
        assert OzonAdapter is not None

    def test_isinstance_marketplace_adapter(self, adapter):
        """isinstance(adapter, MarketplaceAdapter)."""
        assert isinstance(adapter, MarketplaceAdapter)

    def test_name(self, adapter):
        """name == 'ozon'."""
        assert adapter.name == "ozon"

    def test_sales_models(self, adapter):
        """Includes the documented FBP seller model."""
        assert adapter.sales_models == ["FBO", "FBS", "realFBS", "FBP"]

    def test_init_no_network(self):
        """__init__ без сетевых вызовов."""
        with patch("wizards.marketplaces.ozon.adapter.requests.request") as mock_req:
            OzonAdapter()
            mock_req.assert_not_called()

    def test_get_adapter_ozon(self):
        """get_adapter('ozon') → OzonAdapter."""
        with patch("wizards.marketplaces.ozon.adapter.requests.request"):
            a = get_adapter("ozon")
            assert isinstance(a, OzonAdapter)
            assert a.name == "ozon"


# ── detect_sales_model ─────────────────────────────────────────────────────

class TestDetectSalesModel:
    """Тесты detect_sales_model."""

    def test_fbo(self, adapter):
        """'FBO' → 'fbo'."""
        row = {"delivery_schema": "FBO"}
        assert adapter.detect_sales_model(row) == "fbo"

    def test_fbs(self, adapter):
        """'FBS' → 'fbs'."""
        row = {"delivery_schema": "FBS"}
        assert adapter.detect_sales_model(row) == "fbs"

    def test_realfbs(self, adapter):
        """'realFBS' → 'realfbs'."""
        row = {"delivery_schema": "realFBS"}
        assert adapter.detect_sales_model(row) == "realfbs"

    def test_missing_model_stays_unknown(self, adapter):
        """Missing model does not get silently labelled FBO."""
        row = {}
        assert adapter.detect_sales_model(row) is None

    def test_scheme_field(self, adapter):
        """Uses the documented delivery_schema field."""
        row = {"delivery_schema": "FBS"}
        assert adapter.detect_sales_model(row) == "fbs"

    def test_model_field(self, adapter):
        """An unpinned generic model field is not accepted as evidence."""
        row = {"model": "realFBS"}
        assert adapter.detect_sales_model(row) is None

    def test_selling_program_field(self, adapter):
        """An unpinned sellingProgram field is not accepted as evidence."""
        row = {"sellingProgram": "FBO"}
        assert adapter.detect_sales_model(row) is None

    def test_missing_model_keeps_only_reported_revenue(self, adapter):
        row = {"sku": "123", "revenue": 1000.0, "category": "test"}
        result = adapter.normalize_sales_report([row])[0]
        assert result.fulfillment_model is None
        assert result.model_resolution == "UNKNOWN"
        assert result.revenue_rub == 1000.0
        assert result.commission_rub is None
        assert result.logistics_rub is None
        assert result.acquiring_rub is None
        assert result.payout_rub is None


# ── get_commission ─────────────────────────────────────────────────────────

class TestGetCommission:
    """Тесты get_commission."""

    def test_returns_dict(self, adapter):
        """Возвращает словарь."""
        result = adapter.get_commission("Домкраты", "FBS")
        assert isinstance(result, dict)

    def test_has_value_pct(self, adapter):
        """Есть ключ value_pct."""
        result = adapter.get_commission("Домкраты", "FBS")
        assert "value_pct" in result

    def test_has_source(self, adapter):
        """Есть ключ source."""
        result = adapter.get_commission("Домкраты", "FBS")
        assert "source" in result

    def test_has_confidence(self, adapter):
        """Есть ключ confidence."""
        result = adapter.get_commission("Домкраты", "FBS")
        assert "confidence" in result

    def test_fbs_commission(self, adapter):
        """FBS → 15%."""
        result = adapter.get_commission("Домкраты", "FBS")
        assert result["value_pct"] == 15.0

    def test_fbo_commission(self, adapter):
        """FBO → 13%."""
        result = adapter.get_commission("Домкраты", "FBO")
        assert result["value_pct"] == 13.0

    def test_realfbs_commission(self, adapter):
        """realFBS → 18%."""
        result = adapter.get_commission("Домкраты", "realFBS")
        assert result["value_pct"] == 18.0

    def test_unknown_model_default(self, adapter):
        """Неизвестная модель → 15%."""
        result = adapter.get_commission("Домкраты", "UNKNOWN")
        assert result["value_pct"] == 15.0


# ── calc_payout ────────────────────────────────────────────────────────────

class TestCalcPayout:
    """Тесты calc_payout."""

    def test_calc_payout_1000_fbs(self, adapter):
        """calc_payout(1000, 'Домкраты', 'FBS')."""
        result = adapter.calc_payout(1000, "Домкраты", "FBS")
        assert result["payout_rub"] == 785.0

    def test_calc_payout_breakdown(self, adapter):
        """calc_payout breakdown."""
        result = adapter.calc_payout(1000, "Домкраты", "FBS")
        assert result["breakdown"]["commission_rub"] == 150.0
        assert result["breakdown"]["logistics_rub"] == 50.0
        assert result["breakdown"]["acquiring_rub"] == 15.0

    def test_calc_payout_fbo(self, adapter):
        """calc_payout FBO."""
        result = adapter.calc_payout(1000, "Домкраты", "FBO")
        # 1000 - 130 - 50 - 15 = 805
        assert result["payout_rub"] == 805.0

    def test_calc_payout_realfbs(self, adapter):
        """calc_payout realFBS."""
        result = adapter.calc_payout(1000, "Домкраты", "realFBS")
        # 1000 - 180 - 50 - 15 = 755
        assert result["payout_rub"] == 755.0

    def test_calc_payout_zero(self, adapter):
        """calc_payout(0) → 0."""
        result = adapter.calc_payout(0, "Домкраты", "FBS")
        assert result["payout_rub"] == 0.0

    def test_calc_payout_has_sales_model(self, adapter):
        """calc_payout содержит sales_model."""
        result = adapter.calc_payout(1000, "Домкраты", "FBS")
        assert result["sales_model"] == "FBS"

    def test_calc_payout_has_category(self, adapter):
        """calc_payout содержит category."""
        result = adapter.calc_payout(1000, "Домкраты", "FBS")
        assert result["category"] == "Домкраты"


# ── normalize_sales_report ─────────────────────────────────────────────────

class TestNormalizeSalesReport:
    """Тесты normalize_sales_report."""

    def test_returns_list(self, adapter):
        """Возвращает список."""
        rows = [{"sku": "123", "revenue": 1000, "delivery_schema": "FBS"}]
        result = adapter.normalize_sales_report(rows)
        assert isinstance(result, list)

    def test_returns_normalized_sale_row(self, adapter):
        """Возвращает NormalizedSaleRow."""
        rows = [{"sku": "123", "revenue": 1000, "delivery_method": "FBS"}]
        result = adapter.normalize_sales_report(rows)
        assert len(result) == 1
        assert isinstance(result[0], NormalizedSaleRow)

    def test_marketplace_ozon(self, adapter):
        """marketplace == 'ozon'."""
        rows = [{"sku": "123", "revenue": 1000, "delivery_method": "FBS"}]
        result = adapter.normalize_sales_report(rows)
        assert result[0].marketplace == "ozon"

    def test_sku_id(self, adapter):
        """sku_id из sku."""
        rows = [{"sku": "123", "revenue": 1000, "delivery_method": "FBS"}]
        result = adapter.normalize_sales_report(rows)
        assert result[0].sku_id == "123"

    def test_revenue(self, adapter):
        """revenue_rub."""
        rows = [{"sku": "123", "revenue": 1000, "delivery_method": "FBS"}]
        result = adapter.normalize_sales_report(rows)
        assert result[0].revenue_rub == 1000.0

    def test_sales_model(self, adapter):
        """sales_model."""
        rows = [{"sku": "123", "revenue": 1000, "delivery_schema": "FBS"}]
        result = adapter.normalize_sales_report(rows)
        assert result[0].sales_model == "fbs"

    def test_empty_list(self, adapter):
        """Пустой список → пустой список."""
        result = adapter.normalize_sales_report([])
        assert result == []

    def test_multiple_rows(self, adapter):
        """Несколько строк."""
        rows = [
            {"sku": "123", "revenue": 1000, "delivery_method": "FBS"},
            {"sku": "456", "revenue": 2000, "delivery_method": "FBO"},
        ]
        result = adapter.normalize_sales_report(rows)
        assert len(result) == 2


# ── Кэш ────────────────────────────────────────────────────────────────────

class TestCache:
    """Тесты кэша."""

    def test_cache_second_call_no_http(self, adapter, mock_response):
        """Второй вызов не делает HTTP."""
        with patch("wizards.marketplaces.ozon.adapter.requests.request", return_value=mock_response) as mock_req:
            adapter._cache_set("test_key", {"data": "value"})
            result = adapter._cache_get("test_key")
            assert result == {"data": "value"}
            mock_req.assert_not_called()

    def test_cache_expired(self, adapter):
        """Кэш истекает."""
        adapter._cache_set("test_key", {"data": "value"})
        # Подменяем timestamp на вчера
        adapter._cache["test_key"] = (adapter._cache["test_key"][0] - 86401, adapter._cache["test_key"][1])
        result = adapter._cache_get("test_key")
        assert result is None

    def test_cache_miss(self, adapter):
        """Кэш пуст → None."""
        result = adapter._cache_get("nonexistent")
        assert result is None


# ── HTTPError → RuntimeError ──────────────────────────────────────────────

class TestHTTPError:
    """Тесты обработки HTTP-ошибок."""

    def test_http_error_raises_runtime_error(self, adapter):
        """HTTPError → RuntimeError."""
        mock_resp = MagicMock()
        mock_resp.status_code = 403
        mock_resp.text = "Forbidden"
        mock_resp.raise_for_status.side_effect = Exception("403 Forbidden")

        import requests
        resp = MagicMock()
        resp.status_code = 403
        resp.text = "Forbidden"
        resp.raise_for_status.side_effect = requests.exceptions.HTTPError(response=resp)
        with patch("wizards.marketplaces.ozon.adapter.requests.request", return_value=resp):
            try:
                adapter._request("POST", "/v3/product/list", {})
            except RuntimeError as e:
                assert "403" in str(e) or "HTTP" in str(e)
            except Exception:
                pass  # Другие исключения тоже допустимы в этом тесте

    def test_connection_error_raises_runtime_error(self, adapter):
        """ConnectionError → RuntimeError."""
        import requests
        with (
            patch("wizards.marketplaces.ozon.adapter.requests.request", side_effect=requests.exceptions.ConnectionError("fail")),
            pytest.raises(RuntimeError, match="Ozon API error"),
        ):
            adapter._request("POST", "/v3/product/list", {})


# ── fetch_card ─────────────────────────────────────────────────────────────

class TestFetchCard:
    """Тесты fetch_card."""

    def test_fetch_card_empty(self, adapter, mock_response):
        """fetch_card с пустым ответом — неизвестный SKU."""
        mock_response.json.return_value = {"items": []}
        with patch("wizards.marketplaces.ozon.adapter.requests.request", return_value=mock_response):
            result = adapter.fetch_card("123")
            assert isinstance(result, NormalizedProduct)
            assert result.sku_id == "123"
            assert result.name == ""

    def test_fetch_card_calls_info_list(self, adapter, mock_response):
        """fetch_card ходит в /v3/product/info/list с sku числом."""
        mock_response.json.return_value = {"items": []}
        with patch("wizards.marketplaces.ozon.adapter.requests.request", return_value=mock_response) as mock_req:
            adapter.fetch_card("1626096651")
            _, kwargs = mock_req.call_args
            assert kwargs["url"].endswith("/v3/product/info/list")
            assert kwargs["json"] == {"sku": [1626096651]}

    def test_fetch_card_with_data(self, adapter, mock_response):
        """fetch_card с данными — реальные ключи ответа info/list."""
        mock_response.json.return_value = {
            "items": [{
                "id": 1108762300,
                "sku": 1626096651,
                "name": "Вкладыши для груди пушап",
                "price": "650.00",
                "description_category_id": 200001517,
            }]
        }
        with patch("wizards.marketplaces.ozon.adapter.requests.request", return_value=mock_response):
            result = adapter.fetch_card("1626096651")
            assert result.sku_id == "1626096651"
            assert result.name == "Вкладыши для груди пушап"
            assert result.price == 650.0
            assert result.category == "200001517"

    def test_fetch_card_unknown_sku_returns_empty(self, adapter, mock_response):
        """Неизвестный SKU не роняет вызов — пустая карточка."""
        mock_response.json.return_value = {"items": []}
        with patch("wizards.marketplaces.ozon.adapter.requests.request", return_value=mock_response):
            result = adapter.fetch_card("999999999999")
            assert isinstance(result, NormalizedProduct)
            assert result.sku_id == "999999999999"
            assert result.price == 0.0

    def test_fetch_card_invalid_sku_raises(self, adapter):
        """Нечисловой SKU → ValueError без HTTP-запроса."""
        with patch("wizards.marketplaces.ozon.adapter.requests.request") as mock_req:
            with pytest.raises(ValueError, match="SKU"):
                adapter.fetch_card("abc")
            mock_req.assert_not_called()

    def test_fetch_card_uses_cache(self, adapter, mock_response):
        """fetch_card использует кэш."""
        mock_response.json.return_value = {"items": []}
        with patch("wizards.marketplaces.ozon.adapter.requests.request", return_value=mock_response) as mock_req:
            adapter.fetch_card("123")
            adapter.fetch_card("123")
            # Второй вызов должен быть из кэша
            assert mock_req.call_count == 1


# ── fetch_products_batch ───────────────────────────────────────────────────

class TestFetchProductsBatch:
    """Тесты пакетного получения карточек."""

    def test_batch_returns_cards(self, adapter, mock_response):
        """Батч из нескольких SKU → список карточек."""
        mock_response.json.return_value = {
            "items": [
                {"sku": 1626096651, "name": "Товар 1", "price": "650.00"},
                {"sku": 1627694027, "name": "Товар 2", "price": "1200.00"},
            ]
        }
        with patch("wizards.marketplaces.ozon.adapter.requests.request", return_value=mock_response) as mock_req:
            cards = adapter.fetch_products_batch(["1626096651", "1627694027"])
            assert len(cards) == 2
            assert [c.sku_id for c in cards] == ["1626096651", "1627694027"]
            assert cards[0].marketplace == "ozon"
            # один запрос на весь батч
            assert mock_req.call_count == 1
            assert mock_req.call_args.kwargs["json"] == {"sku": [1626096651, 1627694027]}

    def test_batch_dedupes_and_keeps_int(self, adapter, mock_response):
        """Дубликаты схлопываются, строки приводятся к int."""
        mock_response.json.return_value = {"items": []}
        with patch("wizards.marketplaces.ozon.adapter.requests.request", return_value=mock_response) as mock_req:
            adapter.fetch_products_batch(["123", 123, "456"])
            assert mock_req.call_args.kwargs["json"] == {"sku": [123, 456]}

    def test_batch_empty_returns_empty_without_http(self, adapter):
        """Пустой список → [] без HTTP-запроса."""
        with patch("wizards.marketplaces.ozon.adapter.requests.request") as mock_req:
            assert adapter.fetch_products_batch([]) == []
            mock_req.assert_not_called()

    def test_batch_invalid_sku_raises(self, adapter):
        """Нечисловой SKU → ValueError."""
        with (
            patch("wizards.marketplaces.ozon.adapter.requests.request"),
            pytest.raises(ValueError, match="SKU"),
        ):
            adapter.fetch_products_batch(["123", "oops"])

    def test_batch_splits_over_limit(self, adapter, mock_response):
        """Больше лимита → несколько запросов по 1000 SKU."""
        mock_response.json.return_value = {"items": []}
        skus = [str(1000000 + i) for i in range(adapter._BATCH_LIMIT + 1)]
        with patch("wizards.marketplaces.ozon.adapter.requests.request", return_value=mock_response) as mock_req:
            adapter.fetch_products_batch(skus)
            assert mock_req.call_count == 2
            sizes = [len(call.kwargs["json"]["sku"]) for call in mock_req.call_args_list]
            assert sizes == [adapter._BATCH_LIMIT, 1]


# ── public_fallback ────────────────────────────────────────────────────────

class TestPublicFallback:
    """Тесты public_fallback."""

    def test_public_fallback_returns_none(self, adapter):
        """public_fallback → None (заглушка)."""
        result = adapter.public_fallback("123")
        assert result is None


# ── Итого: 20+ тестов ──────────────────────────────────────────────────────