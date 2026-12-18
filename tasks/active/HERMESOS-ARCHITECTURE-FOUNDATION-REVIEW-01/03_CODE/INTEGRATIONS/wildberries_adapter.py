"""Wildberries-адаптер — обёртка над существующими модулями kvv_spp.

Ключевой принцип: адаптер НЕ дублирует код, а вызывает существующие модули.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

# Путь к wizards для импорта core
WIZARDS_DIR = Path(__file__).resolve().parents[2]
if str(WIZARDS_DIR) not in sys.path:
    sys.path.insert(0, str(WIZARDS_DIR))

from operations.wizards.marketplaces.base import (  # noqa: E402
    MarketplaceAdapter,
    NormalizedSaleRow,
)
from operations.wizards.marketplaces.wildberries.reviews import (  # noqa: E402
    fetch_reviews as wb_fetch_reviews,
)


class WildberriesAdapter(MarketplaceAdapter):
    """Адаптер для Wildberries.

    Обёртка над kvv_spp.py — не дублирует формулы, а вызывает существующие функции.
    """

    @property
    def name(self) -> str:
        return "wildberries"

    @property
    def sales_models(self) -> list[str]:
        return ["FBS", "FBW", "EDBS", "DBS", "C&C", "Booking"]

    def get_commission(self, category: str, model: str) -> dict[str, Any]:
        """Возвращает комиссию WB через kvv_spp.get_base_kvv.

        Args:
            category: Категория товара.
            model: Модель продаж (fbs, fbw, ...).

        Returns:
            Словарь с ключами: value_pct, source, confidence.
        """
        from operations.wizards.core import kvv_spp

        # Приводим модель к нижнему регистру для kvv_spp
        model_lower = model.lower()
        result = kvv_spp.get_base_kvv(category, model_lower)
        return {
            "value_pct": result["value"],
            "source": result.get("source", ""),
            "confidence": result.get("confidence", ""),
        }

    def get_logistics_cost(self, volume_l: float, warehouse: str | None = None) -> float:
        """Возвращает стоимость логистики WB.

        Упрощённая модель: 6% от цены (заглушка, нужна верификация).

        Args:
            volume_l: Объём товара в литрах.
            warehouse: Название склада (опционально).

        Returns:
            Стоимость логистики в рублях.
        """
        # TODO: Уточнить формулу логистики WB
        # Сейчас — заглушка: 6% от цены
        # В реальности: (46 + 14 × дм³) × коэф_склада
        return 0.0  # Заглушка

    def get_acquiring_pct(self) -> float:
        """Возвращает процент эквайринга WB.

        Returns:
            0.023 (2.3%)
        """
        from operations.wizards.core import kvv_spp

        return kvv_spp.ACQUIRING_DEFAULT_PCT

    def calc_payout(
        self,
        rrc: float,
        category: str,
        model: str,
        spp_pct: float = 0.0,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Рассчитывает выплату продавцу через kvv_spp.calc_payout.

        Args:
            rrc: РРЦ со скидкой (T).
            category: Категория товара.
            model: Модель продаж.
            spp_pct: СПП в процентах.
            **kwargs: Дополнительные параметры.

        Returns:
            Словарь с ``payout_rub``, ``formula``, ``source``, ``sales_model``.
        """
        from operations.wizards.core import kvv_spp

        # Получаем кВВ по категории и модели
        kvv_info = self.get_commission(category, model)
        base_kvv = kvv_info["value_pct"]

        # Канон v3 живёт в kvv_spp и отдаёт выплату в ключе ``value``;
        # наружу адаптер обязан отдать единый ``payout_rub``.
        core = kvv_spp.calc_payout(rrc, base_kvv, sales_model=model.lower())
        return {
            "payout_rub": core["value"],
            "formula": core.get("formula", ""),
            "source": core.get("source", ""),
            "sales_model": core.get("sales_model", model.lower()),
        }

    def detect_sales_model(self, row: dict[str, Any]) -> str:
        """Определяет модель продаж через kvv_spp.detect_sales_model.

        Args:
            row: Строка отчёта WB.

        Returns:
            Модель продаж (например, "fbs", "fbw").
        """
        from operations.wizards.core import kvv_spp

        delivery_method = row.get("delivery_method")
        warehouse_name = row.get("warehouse_name")
        order_type = row.get("order_type")

        model, _confidence = kvv_spp.detect_sales_model(
            delivery_method, warehouse_name, order_type
        )
        return model

    def normalize_sales_report(self, raw_rows: list[dict[str, Any]]) -> list[NormalizedSaleRow]:
        """Нормализует строки отчёта WB в единый формат.

        Args:
            raw_rows: Сырые строки отчёта WB.

        Returns:
            Список нормализованных строк продаж.
        """
        from operations.wizards.core import kvv_spp

        normalized = []
        for row in raw_rows:
            model = self.detect_sales_model(row)
            kvv_info = self.get_commission(row.get("category", ""), model)
            x_pct = kvv_info["value_pct"]

            for_pay = float(row.get("forPay", 0))
            payout_result = kvv_spp.calc_payout(for_pay, x_pct, sales_model=model)
            fee_result = kvv_spp.calc_wb_fee(for_pay, x_pct, 0)

            normalized.append(
                NormalizedSaleRow(
                    marketplace="wildberries",
                    sku_id=str(row.get("sku", row.get("nmId", ""))),
                    date=str(row.get("date", "")),
                    quantity=int(row.get("quantity", 1)),
                    revenue_rub=for_pay,
                    commission_rub=fee_result["value"],
                    logistics_rub=0.0,  # TODO: Уточнить логистику
                    acquiring_rub=for_pay * self.get_acquiring_pct(),
                    payout_rub=payout_result["value"],
                    sales_model=model,
                    category=str(row.get("category", "")),
                )
            )
        return normalized

    def fetch_card(self, sku_id: str) -> dict[str, Any]:
        """Получает данные карточки товара через wb_cdn.

        Args:
            sku_id: Идентификатор товара (nmId).

        Returns:
            Словарь с данными карточки.
        """
        # TODO: Реализовать через tools/wb_cdn.py
        # Сейчас — заглушка
        return {
            "sku_id": sku_id,
            "name": "",
            "price": 0.0,
            "rating": 0.0,
            "reviews_count": 0,
            "seller_id": "",
            "category": "",
        }

    def fetch_reviews(self, sku_id: str, limit: int = 100) -> list[dict[str, Any]]:
        """Получает отзывы через публичный API WB.

        Args:
            sku_id: Идентификатор товара (nmId).
            limit: Максимальное количество отзывов.

        Returns:
            Список словарей с отзывами.
        """
        return wb_fetch_reviews(sku_id, limit)
