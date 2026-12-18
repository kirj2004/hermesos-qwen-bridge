"""Базовый интерфейс для мультимаркетплейсной архитектуры.

Определяет:
- NormalizedSaleRow — нормализованная строка продаж
- NormalizedProduct — нормализованный товар
- MarketplaceAdapter — абстрактный класс адаптера маркетплейса
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any


@dataclass
class NormalizedSaleRow:
    """Нормализованная строка продаж из отчёта маркетплейса.

    Унифицированный формат для всех маркетплейсов (WB, Ozon, Я.Маркет).
    """

    marketplace: str
    sku_id: str
    date: str
    quantity: int
    revenue_rub: float
    commission_rub: float
    logistics_rub: float
    acquiring_rub: float
    payout_rub: float
    sales_model: str
    category: str


@dataclass
class NormalizedProduct:
    """Нормализованный товар из каталога маркетплейса.

    Унифицированный формат для всех маркетплейсов.
    """

    marketplace: str
    sku_id: str
    name: str
    price: float
    rating: float
    reviews_count: int
    seller_id: str
    category: str


class MarketplaceAdapter(ABC):
    """Абстрактный адаптер маркетплейса.

    Определяет единый интерфейс для работы с разными маркетплейсами.
    Все конкретные адаптеры (WB, Ozon, Я.Маркет) должны реализовать
    этот интерфейс.
    """

    @property
    @abstractmethod
    def name(self) -> str:
        """Название маркетплейса (например, "wildberries")."""
        ...

    @property
    @abstractmethod
    def sales_models(self) -> list[str]:
        """Список поддерживаемых моделей продаж."""
        ...

    @abstractmethod
    def get_commission(self, category: str, model: str) -> dict[str, Any]:
        """Возвращает комиссию маркетплейса.

        Args:
            category: Категория товара.
            model: Модель продаж (FBS, FBW, ...).

        Returns:
            Словарь с ключами: value_pct, source, confidence.
        """
        ...

    @abstractmethod
    def get_logistics_cost(self, volume_l: float, warehouse: str | None = None) -> float:
        """Возвращает стоимость логистики.

        Args:
            volume_l: Объём товара в литрах.
            warehouse: Название склада (опционально).

        Returns:
            Стоимость логистики в рублях.
        """
        ...

    @abstractmethod
    def get_acquiring_pct(self) -> float:
        """Возвращает ставку эквайринга маркетплейса **долей**, не процентами.

        Единый формат для всех адаптеров: 0.023 = 2,3%. Умножать на сумму
        можно напрямую (``rrc * get_acquiring_pct()``), без деления на 100.
        Если площадка документирует ставку в процентах (Ozon: 1,5%), адаптер
        обязан перевести её в долю сам.

        Returns:
            Ставка эквайринга долей (например, 0.023).
        """
        ...

    @abstractmethod
    def calc_payout(
        self,
        rrc: float,
        category: str,
        model: str,
        spp_pct: float = 0.0,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Рассчитывает выплату продавцу.

        Контракт ответа един для всех адаптеров: выплата лежит в ключе
        ``payout_rub`` (float, ₽). Остальные ключи (``formula``, ``breakdown``,
        ``sales_model``, ``category``) — пояснительные и площадко-специфичные;
        потребители не должны читать выплату ни из какого другого ключа.

        Args:
            rrc: РРЦ со скидкой (T).
            category: Категория товара.
            model: Модель продаж.
            spp_pct: СПП в процентах.
            **kwargs: Дополнительные параметры.

        Returns:
            Словарь с ``payout_rub`` и разбивкой по статьям.
        """
        ...

    @abstractmethod
    def detect_sales_model(self, row: dict[str, Any]) -> str:
        """Определяет модель продаж по строке отчёта.

        Args:
            row: Строка отчёта маркетплейса.

        Returns:
            Модель продаж (например, "fbs", "fbw").
        """
        ...

    @abstractmethod
    def normalize_sales_report(self, raw_rows: list[dict[str, Any]]) -> list[NormalizedSaleRow]:
        """Нормализует строки отчёта в единый формат.

        Args:
            raw_rows: Сырые строки отчёта маркетплейса.

        Returns:
            Список нормализованных строк продаж.
        """
        ...

    @abstractmethod
    def fetch_card(self, sku_id: str) -> dict[str, Any]:
        """Получает данные карточки товара.

        Args:
            sku_id: Идентификатор товара.

        Returns:
            Словарь с данными карточки.
        """
        ...
