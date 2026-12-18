#!/usr/bin/env python3
"""Тесты для кросс-маркетплейс P&L.

Все тесты — БЕЗ сети (mock adapters).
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

from operations.wizards.core.multi_marketplace import (
    aggregate_sales,
    build_comparison_report,
    compare_niche,
    compare_pnl,
    find_same_product,
)
# ruff: noqa: I001


# ═══════════════════════════════════════════════════════════════════════════════
# ТЕСТЫ: compare_pnl
# ═══════════════════════════════════════════════════════════════════════════════


class TestComparePnl:
    """Тесты для compare_pnl."""

    @pytest.fixture
    def mock_adapters(self):
        """Создаёт mock-адаптеры для всех маркетплейсов."""
        with patch(
            "operations.wizards.core.multi_marketplace.get_adapter"
        ) as mock_get:
            # WB adapter
            wb = MagicMock()
            wb.calc_payout.return_value = {"payout_rub": 1436.73}
            wb.get_commission.return_value = {"value_pct": 40.0}
            wb.get_logistics_cost.return_value = 50.0
            wb.get_acquiring_pct.return_value = 0.023

            # Ozon adapter
            ozon = MagicMock()
            ozon.calc_payout.return_value = {"payout_rub": 1800.0}
            ozon.get_commission.return_value = {"value_pct": 15.0}
            ozon.get_logistics_cost.return_value = 30.0
            ozon.get_acquiring_pct.return_value = 0.015

            # Yandex Market adapter
            ym = MagicMock()
            ym.calc_payout.return_value = {"payout_rub": 1600.0}
            ym.get_commission.return_value = {"value_pct": 20.0}
            ym.get_logistics_cost.return_value = 40.0
            ym.get_acquiring_pct.return_value = 0.015

            def side_effect(name):
                return {"wildberries": wb, "ozon": ozon, "yandex_market": ym}.get(
                    name, MagicMock()
                )

            mock_get.side_effect = side_effect
            yield mock_get

    def test_compare_pnl_returns_dict(self, mock_adapters):
        """compare_pnl возвращает словарь."""
        result = compare_pnl("12345")
        assert isinstance(result, dict)

    def test_compare_pnl_contains_all_marketplaces(self, mock_adapters):
        """compare_pnl содержит все маркетплейсы."""
        result = compare_pnl("12345")
        assert "wildberries" in result
        assert "ozon" in result
        assert "yandex_market" in result

    def test_compare_pnl_best_payout(self, mock_adapters):
        """compare_pnl определяет best_payout."""
        result = compare_pnl("12345")
        assert result["best_payout"] == "ozon"

    def test_compare_pnl_savings_if_switch(self, mock_adapters):
        """compare_pnl вычисляет savings_if_switch."""
        result = compare_pnl("12345")
        assert "savings_if_switch" in result
        assert isinstance(result["savings_if_switch"], float)

    def test_compare_pnl_payout_values(self, mock_adapters):
        """compare_pnl возвращает корректные значения payout."""
        result = compare_pnl("12345")
        assert result["wildberries"]["payout"] == 1436.73
        assert result["ozon"]["payout"] == 1800.0
        assert result["yandex_market"]["payout"] == 1600.0

    def test_compare_pnl_commission_values(self, mock_adapters):
        """compare_pnl возвращает корректные значения commission."""
        result = compare_pnl("12345")
        assert result["wildberries"]["commission"] == 996.0  # 2490 * 0.4
        assert result["ozon"]["commission"] == 373.5  # 2490 * 0.15
        assert result["yandex_market"]["commission"] == 498.0  # 2490 * 0.2

    def test_compare_pnl_logistics_values(self, mock_adapters):
        """compare_pnl возвращает корректные значения logistics."""
        result = compare_pnl("12345")
        assert result["wildberries"]["logistics"] == 50.0
        assert result["ozon"]["logistics"] == 30.0
        assert result["yandex_market"]["logistics"] == 40.0

    def test_compare_pnl_acquiring_values(self, mock_adapters):
        """compare_pnl возвращает корректные значения acquiring."""
        result = compare_pnl("12345")
        assert result["wildberries"]["acquiring"] == pytest.approx(57.27, abs=0.01)
        assert result["ozon"]["acquiring"] == pytest.approx(37.35, abs=0.01)
        assert result["yandex_market"]["acquiring"] == pytest.approx(37.35, abs=0.01)

    def test_compare_pnl_custom_marketplaces(self, mock_adapters):
        """compare_pnl работает с подмножеством маркетплейсов."""
        result = compare_pnl("12345", marketplaces=["wildberries", "ozon"])
        assert "wildberries" in result
        assert "ozon" in result
        assert "yandex_market" not in result

    def test_compare_pnl_custom_rrc(self, mock_adapters):
        """compare_pnl работает с пользовательским РРЦ."""
        result = compare_pnl("12345", rrc=5000.0)
        assert result["wildberries"]["commission"] == 2000.0  # 5000 * 0.4

    def test_compare_pnl_adapter_error(self, mock_adapters):
        """compare_pnl обрабатывает ошибки адаптера."""
        mock_adapters.side_effect = Exception("API error")
        result = compare_pnl("12345")
        assert "wildberries" in result
        assert result["wildberries"].get("error") is True


# ═══════════════════════════════════════════════════════════════════════════════
# ТЕСТЫ: find_same_product
# ═══════════════════════════════════════════════════════════════════════════════


class TestFindSameProduct:
    """Тесты для find_same_product."""

    @pytest.fixture
    def mock_adapters(self):
        """Создаёт mock-адаптеры для поиска товаров."""
        with patch(
            "operations.wizards.core.multi_marketplace.get_adapter"
        ) as mock_get:
            # WB adapter
            wb = MagicMock()
            wb.fetch_card.return_value = {
                "name": "Домкрат гидравлический 2т",
                "price": 2490.0,
            }

            # Ozon adapter
            ozon = MagicMock()
            ozon.fetch_card.return_value = {
                "name": "Домкрат гидравлический 2 тонны",
                "price": 2300.0,
            }

            # Yandex Market adapter
            ym = MagicMock()
            ym.fetch_card.return_value = {
                "name": "Домкрат гидравлический 2т профессиональный",
                "price": 2600.0,
            }

            def side_effect(name):
                return {"wildberries": wb, "ozon": ozon, "yandex_market": ym}.get(
                    name, MagicMock()
                )

            mock_get.side_effect = side_effect
            yield mock_get

    def test_find_same_product_returns_list(self, mock_adapters):
        """find_same_product возвращает список."""
        result = find_same_product("12345", "wildberries", ["ozon", "yandex_market"])
        assert isinstance(result, list)

    def test_find_same_product_finds_matches(self, mock_adapters):
        """find_same_product находит совпадения."""
        result = find_same_product("12345", "wildberries", ["ozon", "yandex_market"])
        assert len(result) >= 1

    def test_find_same_product_result_structure(self, mock_adapters):
        """find_same_product возвращает корректную структуру."""
        result = find_same_product("12345", "wildberries", ["ozon", "yandex_market"])
        if result:
            item = result[0]
            assert "marketplace" in item
            assert "sku_id" in item
            assert "name" in item
            assert "price" in item
            assert "confidence" in item

    def test_find_same_product_confidence_range(self, mock_adapters):
        """find_same_product возвращает confidence в диапазоне [0, 1]."""
        result = find_same_product("12345", "wildberries", ["ozon", "yandex_market"])
        for item in result:
            assert 0.0 <= item["confidence"] <= 1.0

    def test_find_same_product_empty_source_name(self, mock_adapters):
        """find_same_product возвращает пустой список при пустом имени."""
        mock_adapters.return_value.fetch_card.return_value = {"name": ""}
        result = find_same_product("12345", "wildberries", ["ozon"])
        assert result == []

    def test_find_same_product_adapter_error(self, mock_adapters):
        """find_same_product обрабатывает ошибки адаптера."""
        mock_adapters.side_effect = Exception("API error")
        result = find_same_product("12345", "wildberries", ["ozon"])
        assert result == []


# ═══════════════════════════════════════════════════════════════════════════════
# ТЕСТЫ: compare_niche
# ═══════════════════════════════════════════════════════════════════════════════


class TestCompareNiche:
    """Тесты для compare_niche."""

    @pytest.fixture
    def mock_adapters(self):
        """Создаёт mock-адаптеров для сравнения ниш."""
        with patch(
            "operations.wizards.core.multi_marketplace.get_adapter"
        ) as mock_get:
            # WB adapter
            wb = MagicMock()
            wb.get_commission.return_value = {"value_pct": 40.0}

            # Ozon adapter
            ozon = MagicMock()
            ozon.get_commission.return_value = {"value_pct": 15.0}

            # Yandex Market adapter
            ym = MagicMock()
            ym.get_commission.return_value = {"value_pct": 20.0}

            def side_effect(name):
                return {"wildberries": wb, "ozon": ozon, "yandex_market": ym}.get(
                    name, MagicMock()
                )

            mock_get.side_effect = side_effect
            yield mock_get

    def test_compare_niche_returns_dict(self, mock_adapters):
        """compare_niche возвращает словарь."""
        result = compare_niche("Домкраты")
        assert isinstance(result, dict)

    def test_compare_niche_contains_all_marketplaces(self, mock_adapters):
        """compare_niche содержит все маркетплейсы."""
        result = compare_niche("Домкраты")
        assert "wildberries" in result
        assert "ozon" in result
        assert "yandex_market" in result

    def test_compare_niche_best_entry(self, mock_adapters):
        """compare_niche определяет best_entry."""
        result = compare_niche("Домкраты")
        assert "best_entry" in result
        assert result["best_entry"] in ["wildberries", "ozon", "yandex_market"]

    def test_compare_niche_size_rub(self, mock_adapters):
        """compare_niche возвращает размер ниши."""
        result = compare_niche("Домкраты")
        assert result["wildberries"]["size_rub"] > 0
        assert result["ozon"]["size_rub"] > 0
        assert result["yandex_market"]["size_rub"] > 0

    def test_compare_niche_competition(self, mock_adapters):
        """compare_niche возвращает конкуренцию."""
        result = compare_niche("Домкраты")
        assert 0.0 <= result["wildberries"]["competition"] <= 1.0
        assert 0.0 <= result["ozon"]["competition"] <= 1.0
        assert 0.0 <= result["yandex_market"]["competition"] <= 1.0

    def test_compare_niche_avg_margin(self, mock_adapters):
        """compare_niche возвращает среднюю маржу."""
        result = compare_niche("Домкраты")
        assert result["wildberries"]["avg_margin"] >= 0
        assert result["ozon"]["avg_margin"] >= 0
        assert result["yandex_market"]["avg_margin"] >= 0

    def test_compare_niche_entry_score(self, mock_adapters):
        """compare_niche возвращает entry_score."""
        result = compare_niche("Домкраты")
        assert "entry_score" in result["wildberries"]
        assert "entry_score" in result["ozon"]
        assert "entry_score" in result["yandex_market"]

    def test_compare_niche_custom_marketplaces(self, mock_adapters):
        """compare_niche работает с подмножеством маркетплейсов."""
        result = compare_niche("Домкраты", marketplaces=["wildberries", "ozon"])
        assert "wildberries" in result
        assert "ozon" in result
        assert "yandex_market" not in result

    def test_compare_niche_adapter_error(self, mock_adapters):
        """compare_niche обрабатывает ошибки адаптера."""
        mock_adapters.side_effect = Exception("API error")
        result = compare_niche("Домкраты")
        assert "wildberries" in result
        assert result["wildberries"].get("error") is True


# ═══════════════════════════════════════════════════════════════════════════════
# ТЕСТЫ: aggregate_sales
# ═══════════════════════════════════════════════════════════════════════════════


class TestAggregateSales:
    """Тесты для aggregate_sales."""

    @pytest.fixture
    def mock_adapters(self):
        """Создаёт mock-адаптеров для агрегации продаж."""
        with patch(
            "operations.wizards.core.multi_marketplace.get_adapter"
        ) as mock_get:
            # WB adapter
            wb = MagicMock()
            wb.normalize_sales_report.return_value = []

            # Ozon adapter
            ozon = MagicMock()
            ozon.normalize_sales_report.return_value = []

            # Yandex Market adapter
            ym = MagicMock()
            ym.normalize_sales_report.return_value = []

            def side_effect(name):
                return {"wildberries": wb, "ozon": ozon, "yandex_market": ym}.get(
                    name, MagicMock()
                )

            mock_get.side_effect = side_effect
            yield mock_get

    def test_aggregate_sales_returns_dict(self, mock_adapters):
        """aggregate_sales возвращает словарь."""
        result = aggregate_sales("seller_123")
        assert isinstance(result, dict)

    def test_aggregate_sales_contains_by_marketplace(self, mock_adapters):
        """aggregate_sales содержит by_marketplace."""
        result = aggregate_sales("seller_123")
        assert "by_marketplace" in result
        assert "wildberries" in result["by_marketplace"]
        assert "ozon" in result["by_marketplace"]
        assert "yandex_market" in result["by_marketplace"]

    def test_aggregate_sales_total_revenue(self, mock_adapters):
        """aggregate_sales вычисляет total_revenue."""
        result = aggregate_sales("seller_123")
        assert "total_revenue" in result
        assert isinstance(result["total_revenue"], float)

    def test_aggregate_sales_total_profit(self, mock_adapters):
        """aggregate_sales вычисляет total_profit."""
        result = aggregate_sales("seller_123")
        assert "total_profit" in result
        assert isinstance(result["total_profit"], float)

    def test_aggregate_sales_best_marketplace(self, mock_adapters):
        """aggregate_sales определяет best_marketplace."""
        result = aggregate_sales("seller_123")
        assert "best_marketplace" in result

    def test_aggregate_sales_period_days(self, mock_adapters):
        """aggregate_sales использует period_days."""
        result = aggregate_sales("seller_123", period_days=7)
        assert result["by_marketplace"]["wildberries"]["period_days"] == 7

    def test_aggregate_sales_custom_marketplaces(self, mock_adapters):
        """aggregate_sales работает с подмножеством маркетплейсов."""
        result = aggregate_sales("seller_123", marketplaces=["wildberries", "ozon"])
        assert "wildberries" in result["by_marketplace"]
        assert "ozon" in result["by_marketplace"]
        assert "yandex_market" not in result["by_marketplace"]

    def test_aggregate_sales_adapter_error(self, mock_adapters):
        """aggregate_sales обрабатывает ошибки адаптера."""
        mock_adapters.side_effect = Exception("API error")
        result = aggregate_sales("seller_123")
        assert "wildberries" in result["by_marketplace"]
        assert result["by_marketplace"]["wildberries"].get("error") is True


# ═══════════════════════════════════════════════════════════════════════════════
# ТЕСТЫ: build_comparison_report
# ═══════════════════════════════════════════════════════════════════════════════


class TestBuildComparisonReport:
    """Тесты для build_comparison_report."""

    def test_build_comparison_report_returns_dict(self):
        """build_comparison_report возвращает словарь."""
        data = {
            "compare_pnl": {
                "wildberries": {"payout": 1000.0},
                "ozon": {"payout": 1500.0},
                "best_payout": "ozon",
                "savings_if_switch": 500.0,
            },
            "compare_niche": {
                "wildberries": {"size_rub": 5000000.0},
                "ozon": {"size_rub": 3000000.0},
                "best_entry": "ozon",
            },
            "aggregate_sales": {
                "by_marketplace": {
                    "wildberries": {"revenue": 100000.0},
                    "ozon": {"revenue": 80000.0},
                },
                "best_marketplace": "wildberries",
            },
        }
        result = build_comparison_report(data)
        assert isinstance(result, dict)

    def test_build_comparison_report_main(self):
        """build_comparison_report заполняет main."""
        data = {
            "compare_pnl": {
                "wildberries": {"payout": 1000.0},
                "ozon": {"payout": 1500.0},
                "best_payout": "ozon",
                "savings_if_switch": 500.0,
            },
            "compare_niche": {
                "wildberries": {"size_rub": 5000000.0},
                "ozon": {"size_rub": 3000000.0},
                "best_entry": "ozon",
            },
        }
        result = build_comparison_report(data)
        assert "main" in result
        assert result["main"]["best_payout"] == "ozon"
        assert result["main"]["best_entry"] == "ozon"

    def test_build_comparison_report_actions(self):
        """build_comparison_report заполняет actions."""
        data = {
            "compare_pnl": {
                "wildberries": {"payout": 1000.0},
                "ozon": {"payout": 1500.0},
                "best_payout": "ozon",
                "savings_if_switch": 500.0,
            },
            "compare_niche": {
                "wildberries": {"size_rub": 5000000.0},
                "ozon": {"size_rub": 3000000.0},
                "best_entry": "ozon",
            },
            "aggregate_sales": {
                "by_marketplace": {
                    "wildberries": {"revenue": 100000.0},
                    "ozon": {"revenue": 80000.0},
                },
                "best_marketplace": "wildberries",
            },
        }
        result = build_comparison_report(data)
        assert "actions" in result
        assert len(result["actions"]) >= 1

    def test_build_comparison_report_why_us(self):
        """build_comparison_report заполняет why_us."""
        data = {
            "compare_pnl": {
                "wildberries": {"payout": 1000.0},
                "ozon": {"payout": 1500.0},
                "best_payout": "ozon",
                "savings_if_switch": 500.0,
            },
        }
        result = build_comparison_report(data)
        assert "why_us" in result
        assert result["why_us"]["marketplaces_count"] == 3

    def test_build_comparison_report_fear_of_loss(self):
        """build_comparison_report заполняет fear_of_loss."""
        data = {
            "compare_pnl": {
                "wildberries": {"payout": 1000.0},
                "ozon": {"payout": 1500.0},
                "best_payout": "ozon",
                "savings_if_switch": 500.0,
            },
        }
        result = build_comparison_report(data)
        assert "fear_of_loss" in result
        assert "savings_lost" in result["fear_of_loss"]

    def test_build_comparison_report_details(self):
        """build_comparison_report заполняет details."""
        data = {
            "compare_pnl": {
                "wildberries": {"payout": 1000.0},
                "ozon": {"payout": 1500.0},
                "best_payout": "ozon",
                "savings_if_switch": 500.0,
            },
            "compare_niche": {
                "wildberries": {"size_rub": 5000000.0},
                "ozon": {"size_rub": 3000000.0},
                "best_entry": "ozon",
            },
            "aggregate_sales": {
                "by_marketplace": {
                    "wildberries": {"revenue": 100000.0},
                    "ozon": {"revenue": 80000.0},
                },
                "best_marketplace": "wildberries",
            },
        }
        result = build_comparison_report(data)
        assert "details" in result
        assert "pnl" in result["details"]
        assert "niche" in result["details"]
        assert "sales" in result["details"]

    def test_build_comparison_report_empty_data(self):
        """build_comparison_report работает с пустыми данными."""
        result = build_comparison_report({})
        assert isinstance(result, dict)
        assert "main" in result
        assert "actions" in result
        assert "why_us" in result
        assert "fear_of_loss" in result
        assert "details" in result


# ═══════════════════════════════════════════════════════════════════════════════
# ТЕСТЫ: Импорт
# ═══════════════════════════════════════════════════════════════════════════════


class TestImport:
    """Тесты импорта."""

    def test_import_multi_marketplace(self):
        """Импорт multi_marketplace работает."""
        from operations.wizards.core import multi_marketplace

        assert multi_marketplace is not None

    def test_import_functions(self):
        """Импорт всех функций работает."""
        from operations.wizards.core.multi_marketplace import (
            aggregate_sales,
            build_comparison_report,
            compare_niche,
            compare_pnl,
            find_same_product,
        )

        assert callable(compare_pnl)
        assert callable(find_same_product)
        assert callable(compare_niche)
        assert callable(aggregate_sales)
        assert callable(build_comparison_report)


# ═══════════════════════════════════════════════════════════════════════════════
# ТЕСТЫ: strict-режим и errors
# ═══════════════════════════════════════════════════════════════════════════════


class TestStrictMode:
    """Тесты для strict-режима и errors в compare_pnl."""

    @pytest.fixture
    def mock_adapters(self):
        """Создаёт mock-адаптеры для всех маркетплейсов."""
        with patch(
            "operations.wizards.core.multi_marketplace.get_adapter"
        ) as mock_get:
            wb = MagicMock()
            wb.calc_payout.return_value = {"payout_rub": 1436.73}
            wb.get_commission.return_value = {"value_pct": 40.0}
            wb.get_logistics_cost.return_value = 50.0
            wb.get_acquiring_pct.return_value = 0.023

            ozon = MagicMock()
            ozon.calc_payout.return_value = {"payout_rub": 1800.0}
            ozon.get_commission.return_value = {"value_pct": 15.0}
            ozon.get_logistics_cost.return_value = 30.0
            ozon.get_acquiring_pct.return_value = 0.015

            ym = MagicMock()
            ym.calc_payout.return_value = {"payout_rub": 1600.0}
            ym.get_commission.return_value = {"value_pct": 20.0}
            ym.get_logistics_cost.return_value = 40.0
            ym.get_acquiring_pct.return_value = 0.015

            def side_effect(name):
                return {"wildberries": wb, "ozon": ozon, "yandex_market": ym}.get(
                    name, MagicMock()
                )

            mock_get.side_effect = side_effect
            yield mock_get

    def test_strict_false_returns_errors(self, mock_adapters):
        """strict=False — возвращает errors без падения."""
        mock_adapters.side_effect = Exception("API error")
        result = compare_pnl("12345", strict=False)
        assert "errors" in result
        assert len(result["errors"]) == 3
        assert result["errors"][0]["marketplace"] == "wildberries"
        assert result["errors"][0]["error_type"] == "Exception"
        assert "API error" in result["errors"][0]["message"]

    def test_strict_true_raises(self, mock_adapters):
        """strict=True — пробрасывает исключение."""
        mock_adapters.side_effect = Exception("API error")
        with pytest.raises(Exception, match="API error"):
            compare_pnl("12345", strict=True)

    def test_strict_false_partial_result(self, mock_adapters):
        """strict=False — частичный результат при ошибке одного адаптера."""
        def side_effect(name):
            if name == "wildberries":
                raise Exception("WB API down")
            ozon = MagicMock()
            ozon.calc_payout.return_value = {"payout_rub": 1800.0}
            ozon.get_commission.return_value = {"value_pct": 15.0}
            ozon.get_logistics_cost.return_value = 30.0
            ozon.get_acquiring_pct.return_value = 0.015
            return ozon

        mock_adapters.side_effect = side_effect
        result = compare_pnl("12345", marketplaces=["wildberries", "ozon"], strict=False)
        assert "wildberries" in result
        assert result["wildberries"].get("error") is True
        assert "ozon" in result
        assert result["ozon"]["payout"] == 1800.0
        assert len(result["errors"]) == 1
        assert result["errors"][0]["marketplace"] == "wildberries"

    def test_strict_false_all_adapters_fail(self, mock_adapters):
        """Все адаптеры упали — errors содержит все, результат без падения."""
        mock_adapters.side_effect = Exception("Network down")
        result = compare_pnl("12345", strict=False)
        assert "errors" in result
        assert len(result["errors"]) == 3
        assert result["best_payout"] == ""
        assert result["savings_if_switch"] == 0.0

    def test_strict_false_no_errors(self, mock_adapters):
        """Нет ошибок — errors пустой."""
        result = compare_pnl("12345", strict=False)
        assert "errors" in result
        assert result["errors"] == []

    def test_strict_false_logs_warning(self, mock_adapters, caplog):
        """strict=False — warnings залогированы."""
        import logging
        mock_adapters.side_effect = Exception("API error")
        with caplog.at_level(logging.WARNING):
            compare_pnl("12345", strict=False)
        assert any("compare_pnl" in record.message for record in caplog.records)
        assert any("wildberries" in record.message for record in caplog.records)

    def test_errors_format(self, mock_adapters):
        """errors имеют формат {marketplace, error_type, message}."""
        mock_adapters.side_effect = Exception("Test error")
        result = compare_pnl("12345", strict=False)
        for error in result["errors"]:
            assert "marketplace" in error
            assert "error_type" in error
            assert "message" in error
            assert isinstance(error["marketplace"], str)
            assert isinstance(error["error_type"], str)
            assert isinstance(error["message"], str)


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
