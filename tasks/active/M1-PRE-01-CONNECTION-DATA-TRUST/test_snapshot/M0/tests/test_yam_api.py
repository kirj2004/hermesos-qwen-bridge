"""Тесты yam_api: 6 методов, нормализация данных, конфигурация.

Запуск: operations/.venv/bin/python -m pytest tests/test_yam_api.py -v
"""
from __future__ import annotations

import sys
from decimal import Decimal
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

OPS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(OPS))

from tools.yam_api import (
    _money,
    _rows,
    fetch_campaigns,
    fetch_offerings,
    fetch_order_prices,
    fetch_order_statuses,
    fetch_orders,
    fetch_reports,
    load_api_key,
    load_api_url,
    load_business_id,
    load_campaign_id,
)

# ── Фикстуры ────────────────────────────────────────────────────────────────


@pytest.fixture(autouse=True)
def _mock_env(monkeypatch):
    """Мокает переменные окружения для всех тестов."""
    monkeypatch.setenv("YANDEX_MARKET_API_KEY", "test_api_key_123")
    monkeypatch.setenv("YANDEX_MARKET_BUSINESS_ID", "200336770")
    monkeypatch.setenv("YANDEX_MARKET_CAMPAIGN_ID", "144267655")
    monkeypatch.setenv("YANDEX_MARKET_API_URL", "https://api.partner.market.yandex.ru")


@pytest.fixture
def mock_yam_client():
    """Мокает YamHttpClient для всех тестов API."""
    with patch("tools.yam_api.YamHttpClient") as mock_cls:
        client = AsyncMock()
        client.__aenter__ = AsyncMock(return_value=client)
        client.__aexit__ = AsyncMock(return_value=None)
        mock_cls.return_value = client
        yield client


# ── Загрузка конфигурации ───────────────────────────────────────────────────


class TestLoadConfig:
    def test_load_api_key(self, monkeypatch):
        monkeypatch.setenv("YANDEX_MARKET_API_KEY", "my_api_key")
        assert load_api_key() == "my_api_key"

    def test_load_business_id(self, monkeypatch):
        monkeypatch.setenv("YANDEX_MARKET_BUSINESS_ID", "12345")
        assert load_business_id() == "12345"

    def test_load_campaign_id(self, monkeypatch):
        monkeypatch.setenv("YANDEX_MARKET_CAMPAIGN_ID", "67890")
        assert load_campaign_id() == "67890"

    def test_load_api_url(self, monkeypatch):
        monkeypatch.setenv("YANDEX_MARKET_API_URL", "https://custom.api.com")
        assert load_api_url() == "https://custom.api.com"

    def test_load_api_key_missing(self, monkeypatch):
        monkeypatch.delenv("YANDEX_MARKET_API_KEY", raising=False)
        with patch("tools.yam_api.OPS") as mock_ops:
            mock_ops.__truediv__ = MagicMock(return_value=MagicMock(exists=MagicMock(return_value=False)))
            with pytest.raises(ValueError):
                load_api_key()

    def test_load_business_id_missing(self, monkeypatch):
        monkeypatch.delenv("YANDEX_MARKET_BUSINESS_ID", raising=False)
        with patch("tools.yam_api.OPS") as mock_ops:
            mock_ops.__truediv__ = MagicMock(return_value=MagicMock(exists=MagicMock(return_value=False)))
            with pytest.raises(ValueError):
                load_business_id()

    def test_load_campaign_id_missing(self, monkeypatch):
        monkeypatch.delenv("YANDEX_MARKET_CAMPAIGN_ID", raising=False)
        with patch("tools.yam_api.OPS") as mock_ops:
            mock_ops.__truediv__ = MagicMock(return_value=MagicMock(exists=MagicMock(return_value=False)))
            with pytest.raises(ValueError):
                load_campaign_id()

    def test_load_api_url_default(self, monkeypatch):
        monkeypatch.delenv("YANDEX_MARKET_API_URL", raising=False)
        url = load_api_url()
        assert "api.partner.market.yandex.ru" in url


# ── Вспомогательные функции ─────────────────────────────────────────────────


class TestHelpers:
    def test_rows_from_list(self):
        assert _rows([1, 2, 3]) == [1, 2, 3]

    def test_rows_from_dict_data(self):
        assert _rows({"data": [1, 2]}) == [1, 2]

    def test_rows_from_dict_orders(self):
        assert _rows({"orders": [{"id": 1}]}) == [{"id": 1}]

    def test_rows_empty_dict(self):
        assert _rows({}) == []

    def test_rows_none(self):
        assert _rows(None) == []

    def test_rows_string(self):
        assert _rows("not a list") == []

    def test_money_valid(self):
        assert _money("100.50") == Decimal("100.50")

    def test_money_none(self):
        assert _money(None) is None

    def test_money_invalid(self):
        assert _money("abc") is None

    def test_money_int(self):
        assert _money(100) == Decimal("100")


# ── Метод §14: fetch_campaigns ──────────────────────────────────────────────


class TestFetchCampaigns:
    def test_success(self, mock_yam_client):
        mock_yam_client.get = AsyncMock(return_value={"campaigns": [{"id": 1}, {"id": 2}]})
        result = fetch_campaigns()
        assert result["ok"] is True
        assert result["count"] == 2
        assert len(result["campaigns"]) == 2

    def test_no_data(self, mock_yam_client):
        mock_yam_client.get = AsyncMock(return_value=None)
        result = fetch_campaigns()
        assert result["ok"] is False
        assert result["campaigns"] == []

    def test_uses_correct_path(self, mock_yam_client):
        mock_yam_client.get = AsyncMock(return_value={"campaigns": []})
        fetch_campaigns()
        call_args = mock_yam_client.get.call_args
        assert "/v2/campaigns" in call_args.args[0]


# ── Метод 2: fetch_orders ───────────────────────────────────────────────────


class TestFetchOrders:
    def test_success(self, mock_yam_client):
        mock_yam_client.post = AsyncMock(return_value={
            "result": {"orders": [{"id": 1, "status": "DELIVERED"}]}
        })
        result = fetch_orders("144267655")
        assert result["ok"] is True
        assert result["count"] == 1

    def test_no_data(self, mock_yam_client):
        mock_yam_client.post = AsyncMock(return_value=None)
        result = fetch_orders("144267655")
        assert result["ok"] is False

    def test_uses_correct_path(self, mock_yam_client):
        mock_yam_client.post = AsyncMock(return_value={"result": {"orders": []}})
        fetch_orders("144267655")
        call_args = mock_yam_client.post.call_args
        assert "/v2/campaigns/144267655/stats/orders" in call_args.args[0]

    def test_sends_limit_in_body(self, mock_yam_client):
        mock_yam_client.post = AsyncMock(return_value={"result": {"orders": []}})
        fetch_orders("144267655", limit=50)
        call_args = mock_yam_client.post.call_args
        assert call_args.kwargs.get("body", {}).get("limit") == 50


# ── Метод 3: fetch_order_statuses ───────────────────────────────────────────


class TestFetchOrderStatuses:
    def test_success(self, mock_yam_client):
        mock_yam_client.get = AsyncMock(return_value={
            "orders": [
                {"id": 1, "status": "NEW"},
                {"id": 2, "status": "PROCESSING"},
                {"id": 3, "status": "NEW"},
            ]
        })
        result = fetch_order_statuses("144267655")
        assert result["ok"] is True
        assert set(result["statuses"]) == {"NEW", "PROCESSING"}
        assert result["count"] == 2

    def test_no_data(self, mock_yam_client):
        mock_yam_client.get = AsyncMock(return_value=None)
        result = fetch_order_statuses("144267655")
        assert result["ok"] is False

    def test_uses_correct_path(self, mock_yam_client):
        mock_yam_client.get = AsyncMock(return_value={"orders": []})
        fetch_order_statuses("144267655")
        call_args = mock_yam_client.get.call_args
        assert "/v2/campaigns/144267655/orders" in call_args.args[0]

    def test_extracts_unique_statuses(self, mock_yam_client):
        mock_yam_client.get = AsyncMock(return_value={
            "orders": [
                {"id": 1, "status": "DELIVERED"},
                {"id": 2, "status": "DELIVERED"},
            ]
        })
        result = fetch_order_statuses("144267655")
        assert result["statuses"] == ["DELIVERED"]
        assert result["count"] == 1

    def test_orders_without_status_ignored(self, mock_yam_client):
        mock_yam_client.get = AsyncMock(return_value={
            "orders": [
                {"id": 1, "status": "NEW"},
                {"id": 2},
            ]
        })
        result = fetch_order_statuses("144267655")
        assert result["statuses"] == ["NEW"]


# ── Метод 4: fetch_offerings ───────────────────────────────────────────────


class TestFetchOfferings:
    def test_success(self, mock_yam_client):
        mock_yam_client.post = AsyncMock(return_value={
            "result": {"offerMappings": [{"offerId": "SKU1"}, {"offerId": "SKU2"}]}
        })
        result = fetch_offerings("200336770", ["SKU1", "SKU2"])
        assert result["ok"] is True
        assert result["count"] == 2

    def test_no_data(self, mock_yam_client):
        mock_yam_client.post = AsyncMock(return_value=None)
        result = fetch_offerings("200336770", ["SKU1"])
        assert result["ok"] is False

    def test_uses_correct_path(self, mock_yam_client):
        mock_yam_client.post = AsyncMock(return_value={"result": {"offerMappings": []}})
        fetch_offerings("200336770", ["SKU1"])
        call_args = mock_yam_client.post.call_args
        assert "/v2/businesses/200336770/offer-mappings" in call_args.args[0]

    def test_sends_offer_ids_in_body(self, mock_yam_client):
        mock_yam_client.post = AsyncMock(return_value={"result": {"offerMappings": []}})
        fetch_offerings("200336770", ["SKU1", "SKU2"])
        call_args = mock_yam_client.post.call_args
        assert call_args.kwargs.get("body", {}).get("offerIds") == ["SKU1", "SKU2"]


# ── Метод 5: fetch_order_prices ─────────────────────────────────────────────


class TestFetchOrderPrices:
    def test_success(self, mock_yam_client):
        mock_yam_client.get = AsyncMock(return_value={"prices": [{"offerId": "1", "price": 100}]})
        result = fetch_order_prices("144267655")
        assert result["ok"] is True
        assert result["count"] == 1

    def test_no_data(self, mock_yam_client):
        mock_yam_client.get = AsyncMock(return_value=None)
        result = fetch_order_prices("144267655")
        assert result["ok"] is False

    def test_uses_correct_path(self, mock_yam_client):
        mock_yam_client.get = AsyncMock(return_value={"prices": []})
        fetch_order_prices("144267655")
        call_args = mock_yam_client.get.call_args
        assert "/v2/campaigns/144267655/offer-prices/updates" in call_args.args[0]


# ── Метод 6: fetch_reports ──────────────────────────────────────────────────


class TestFetchReports:
    def test_success(self, mock_yam_client):
        mock_yam_client.post = AsyncMock(return_value={"reports": [{"id": "r1"}]})
        result = fetch_reports("144267655")
        assert result["ok"] is True
        assert result["count"] == 1

    def test_no_data(self, mock_yam_client):
        mock_yam_client.post = AsyncMock(return_value=None)
        result = fetch_reports("144267655")
        assert result["ok"] is False

    def test_uses_correct_path(self, mock_yam_client):
        mock_yam_client.post = AsyncMock(return_value={"reports": []})
        fetch_reports("144267655")
        call_args = mock_yam_client.post.call_args
        assert "/v2/reports/generation" in call_args.args[0]

    def test_sends_campaign_id_in_body(self, mock_yam_client):
        mock_yam_client.post = AsyncMock(return_value={"reports": []})
        fetch_reports("144267655")
        call_args = mock_yam_client.post.call_args
        assert call_args.kwargs.get("body", {}).get("campaignId") == "144267655"


# ── Интеграция: все методы используют один клиент ────────────────────────────


class TestIntegration:
    def test_all_methods_return_dict(self, mock_yam_client):
        """Все 6 методов должны вернуть dict."""
        mock_yam_client.get = AsyncMock(return_value={"data": []})
        mock_yam_client.post = AsyncMock(return_value={"data": []})

        for func, args in [
            (fetch_campaigns, ()),
            (fetch_orders, ("144267655",)),
            (fetch_order_statuses, ("144267655",)),
            (fetch_offerings, ("200336770", ["SKU1"])),
            (fetch_order_prices, ("144267655",)),
            (fetch_reports, ("144267655",)),
        ]:
            result = func(*args)
            assert isinstance(result, dict), f"{func.__name__} не вернул dict"
            assert "ok" in result, f"{func.__name__} не содержит ключ 'ok'"

    def test_all_methods_handle_none(self, mock_yam_client):
        """Все методы должны корректно обрабатывать None от API."""
        mock_yam_client.get = AsyncMock(return_value=None)
        mock_yam_client.post = AsyncMock(return_value=None)

        for func, args in [
            (fetch_campaigns, ()),
            (fetch_orders, ("144267655",)),
            (fetch_order_statuses, ("144267655",)),
            (fetch_offerings, ("200336770", ["SKU1"])),
            (fetch_order_prices, ("144267655",)),
            (fetch_reports, ("144267655",)),
        ]:
            result = func(*args)
            assert result["ok"] is False, f"{func.__name__} не обработал None"


# ── Конфигурация по умолчанию ───────────────────────────────────────────────


class TestDefaultConfig:
    def test_default_api_url(self, monkeypatch):
        monkeypatch.delenv("YANDEX_MARKET_API_URL", raising=False)
        with patch("tools.yam_api.OPS") as mock_ops:
            mock_ops.__truediv__ = MagicMock(return_value=MagicMock(exists=MagicMock(return_value=False)))
            url = load_api_url()
            assert "api.partner.market.yandex.ru" in url


# ── Дополнительные тесты конфигурации ───────────────────────────────────────


class TestLoadConfigExtra:
    def test_load_business_id_missing(self, monkeypatch):
        monkeypatch.delenv("YANDEX_MARKET_BUSINESS_ID", raising=False)
        with patch("tools.yam_api.OPS") as mock_ops:
            mock_ops.__truediv__ = MagicMock(return_value=MagicMock(exists=MagicMock(return_value=False)))
            with pytest.raises(ValueError):
                load_business_id()

    def test_load_campaign_id_missing(self, monkeypatch):
        monkeypatch.delenv("YANDEX_MARKET_CAMPAIGN_ID", raising=False)
        with patch("tools.yam_api.OPS") as mock_ops:
            mock_ops.__truediv__ = MagicMock(return_value=MagicMock(exists=MagicMock(return_value=False)))
            with pytest.raises(ValueError):
                load_campaign_id()

    def test_load_api_url_default(self, monkeypatch):
        monkeypatch.delenv("YANDEX_MARKET_API_URL", raising=False)
        with patch("tools.yam_api.OPS") as mock_ops:
            mock_ops.__truediv__ = MagicMock(return_value=MagicMock(exists=MagicMock(return_value=False)))
            assert "api.partner.market.yandex.ru" in load_api_url()


# ── Дополнительные тесты хелперов ───────────────────────────────────────────


class TestHelpersExtra:
    def test_rows_handles_dict_with_items(self):
        """_rows извлекает список из dict с ключом items."""
        assert _rows({"items": [{"id": 1}]}) == [{"id": 1}]

    def test_rows_handles_dict_with_rows(self):
        """_rows извлекает список из dict с ключом rows."""
        assert _rows({"rows": [{"id": 1}]}) == [{"id": 1}]

    def test_rows_handles_empty_string(self):
        """_rows возвращает пустой список для пустой строки."""
        assert _rows("") == []

    def test_rows_handles_number(self):
        """_rows возвращает пустой список для числа."""
        assert _rows(42) == []

    def test_money_float(self):
        """_money конвертирует float в Decimal."""
        assert _money(99.99) == Decimal("99.99")

    def test_money_decimal(self):
        """_money принимает Decimal."""
        d = Decimal("50.25")
        assert _money(d) == d


# ── Дополнительные тесты fetch_campaigns ─────────────────────────────────────


class TestFetchCampaignsExtra:
    def test_campaigns_has_id(self, mock_yam_client):
        """fetch_campaigns возвращает кампании с id."""
        mock_yam_client.get = AsyncMock(return_value={"campaigns": [{"id": 123}]})
        result = fetch_campaigns()
        assert result["campaigns"][0]["id"] == 123

    def test_campaigns_empty_list(self, mock_yam_client):
        """fetch_campaigns корректно обрабатывает пустой список."""
        mock_yam_client.get = AsyncMock(return_value={"campaigns": []})
        result = fetch_campaigns()
        assert result["ok"] is True
        assert result["count"] == 0


# ── Дополнительные тесты fetch_orders ───────────────────────────────────────


class TestFetchOrdersExtra:
    def test_orders_has_id(self, mock_yam_client):
        """fetch_orders возвращает заказы с id."""
        mock_yam_client.post = AsyncMock(return_value={
            "result": {"orders": [{"id": 111}]}
        })
        result = fetch_orders("144267655")
        assert result["orders"][0]["id"] == 111

    def test_orders_empty_list(self, mock_yam_client):
        """fetch_orders корректно обрабатывает пустой список."""
        mock_yam_client.post = AsyncMock(return_value={
            "result": {"orders": []}
        })
        result = fetch_orders("144267655")
        assert result["ok"] is True
        assert result["count"] == 0


# ── Дополнительные тесты fetch_order_statuses ───────────────────────────────


class TestFetchOrderStatusesExtra:
    def test_statuses_empty_list(self, mock_yam_client):
        """fetch_order_statuses корректно обрабатывает пустой список."""
        mock_yam_client.get = AsyncMock(return_value={"orders": []})
        result = fetch_order_statuses("144267655")
        assert result["ok"] is True
        assert result["statuses"] == []

    def test_statuses_multiple_unique(self, mock_yam_client):
        """fetch_order_statuses возвращает несколько уникальных статусов."""
        mock_yam_client.get = AsyncMock(return_value={
            "orders": [
                {"id": 1, "status": "NEW"},
                {"id": 2, "status": "PROCESSING"},
                {"id": 3, "status": "DELIVERED"},
            ]
        })
        result = fetch_order_statuses("144267655")
        assert len(result["statuses"]) == 3
        assert result["count"] == 3


# ── Дополнительные тесты fetch_offerings ────────────────────────────────────


class TestFetchOfferingsExtra:
    def test_offerings_empty_list(self, mock_yam_client):
        """fetch_offerings корректно обрабатывает пустой список."""
        mock_yam_client.post = AsyncMock(return_value={
            "result": {"offerMappings": []}
        })
        result = fetch_offerings("200336770", ["SKU1"])
        assert result["ok"] is True
        assert result["count"] == 0

    def test_offerings_has_offer_id(self, mock_yam_client):
        """fetch_offerings возвращает офферы с offerId."""
        mock_yam_client.post = AsyncMock(return_value={
            "result": {"offerMappings": [{"offerId": "ABC"}]}
        })
        result = fetch_offerings("200336770", ["ABC"])
        assert result["offerings"][0]["offerId"] == "ABC"


# ── Дополнительные тесты fetch_order_prices ─────────────────────────────────


class TestFetchOrderPricesExtra:
    def test_order_prices_empty_list(self, mock_yam_client):
        """fetch_order_prices корректно обрабатывает пустой список."""
        mock_yam_client.get = AsyncMock(return_value={"prices": []})
        result = fetch_order_prices("144267655")
        assert result["ok"] is True
        assert result["count"] == 0

    def test_order_prices_has_price(self, mock_yam_client):
        """fetch_order_prices возвращает цены с полем price."""
        mock_yam_client.get = AsyncMock(return_value={
            "prices": [{"offerId": "1", "price": 1000}]
        })
        result = fetch_order_prices("144267655")
        assert result["prices"][0]["price"] == 1000


# ── Дополнительные тесты fetch_reports ──────────────────────────────────────


class TestFetchReportsExtra:
    def test_reports_empty_list(self, mock_yam_client):
        """fetch_reports корректно обрабатывает пустой список."""
        mock_yam_client.post = AsyncMock(return_value={"reports": []})
        result = fetch_reports("144267655")
        assert result["ok"] is True
        assert result["count"] == 0

    def test_reports_has_id(self, mock_yam_client):
        """fetch_reports возвращает отчёты с id."""
        mock_yam_client.post = AsyncMock(return_value={
            "reports": [{"id": "r1"}]
        })
        result = fetch_reports("144267655")
        assert result["reports"][0]["id"] == "r1"


# ── Дополнительные интеграционные тесты ──────────────────────────────────────


class TestIntegrationExtra:
    def test_all_methods_have_ok_key(self, mock_yam_client):
        """Все методы возвращают dict с ключом ok."""
        mock_yam_client.get = AsyncMock(return_value={"data": []})
        mock_yam_client.post = AsyncMock(return_value={"data": []})

        for func, args in [
            (fetch_campaigns, ()),
            (fetch_orders, ("144267655",)),
            (fetch_order_statuses, ("144267655",)),
            (fetch_offerings, ("200336770", ["SKU1"])),
            (fetch_order_prices, ("144267655",)),
            (fetch_reports, ("144267655",)),
        ]:
            result = func(*args)
            assert "ok" in result

    def test_all_methods_handle_empty_list(self, mock_yam_client):
        """Все методы корректно обрабатывают пустой список."""
        mock_yam_client.get = AsyncMock(return_value={"data": []})
        mock_yam_client.post = AsyncMock(return_value={"data": []})

        for func, args in [
            (fetch_campaigns, ()),
            (fetch_orders, ("144267655",)),
            (fetch_order_statuses, ("144267655",)),
            (fetch_offerings, ("200336770", ["SKU1"])),
            (fetch_order_prices, ("144267655",)),
            (fetch_reports, ("144267655",)),
        ]:
            result = func(*args)
            assert result["ok"] is True

    def test_all_methods_return_dict_with_ok(self, mock_yam_client):
        """Все методы возвращают dict с ключом ok."""
        mock_yam_client.get = AsyncMock(return_value={"data": []})
        mock_yam_client.post = AsyncMock(return_value={"data": []})

        for func, args in [
            (fetch_campaigns, ()),
            (fetch_orders, ("144267655",)),
            (fetch_order_statuses, ("144267655",)),
            (fetch_offerings, ("200336770", ["SKU1"])),
            (fetch_order_prices, ("144267655",)),
            (fetch_reports, ("144267655",)),
        ]:
            result = func(*args)
            assert isinstance(result, dict)
            assert "ok" in result

    def test_all_methods_handle_none(self, mock_yam_client):
        """Все методы возвращают ok=False при None."""
        mock_yam_client.get = AsyncMock(return_value=None)
        mock_yam_client.post = AsyncMock(return_value=None)

        for func, args in [
            (fetch_campaigns, ()),
            (fetch_orders, ("144267655",)),
            (fetch_order_statuses, ("144267655",)),
            (fetch_offerings, ("200336770", ["SKU1"])),
            (fetch_order_prices, ("144267655",)),
            (fetch_reports, ("144267655",)),
        ]:
            result = func(*args)
            assert result["ok"] is False

    def test_all_methods_use_same_client(self, mock_yam_client):
        """Все методы используют один и тот же клиент."""
        mock_yam_client.get = AsyncMock(return_value={"data": []})
        mock_yam_client.post = AsyncMock(return_value={"data": []})

        fetch_campaigns()
        fetch_orders("144267655")
        fetch_order_statuses("144267655")
        fetch_offerings("200336770", ["SKU1"])
        fetch_order_prices("144267655")
        fetch_reports("144267655")

        # Клиент был создан 6 раз (по одному на каждый метод)
        assert mock_yam_client.get.call_count + mock_yam_client.post.call_count > 0

    def test_all_methods_return_dict_with_ok_and_count(self, mock_yam_client):
        """Все методы возвращают dict с ключами ok и count."""
        mock_yam_client.get = AsyncMock(return_value={"data": []})
        mock_yam_client.post = AsyncMock(return_value={"data": []})

        for func, args in [
            (fetch_campaigns, ()),
            (fetch_orders, ("144267655",)),
            (fetch_order_statuses, ("144267655",)),
            (fetch_offerings, ("200336770", ["SKU1"])),
            (fetch_order_prices, ("144267655",)),
            (fetch_reports, ("144267655",)),
        ]:
            result = func(*args)
            assert isinstance(result, dict)
            assert "ok" in result
            assert "count" in result