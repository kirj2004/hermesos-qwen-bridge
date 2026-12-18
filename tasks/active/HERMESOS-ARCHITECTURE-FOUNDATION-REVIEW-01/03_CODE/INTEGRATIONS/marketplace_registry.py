"""Реестр адаптеров маркетплейсов.

Позволяет получить адаптер по имени и список всех доступных маркетплейсов.
"""

from __future__ import annotations

from operations.wizards.marketplaces.base import MarketplaceAdapter
from operations.wizards.marketplaces.ozon.adapter import OzonAdapter
from operations.wizards.marketplaces.wildberries.adapter import WildberriesAdapter
from operations.wizards.marketplaces.yandex_market.adapter import YandexMarketAdapter

_MARKETPLACES: dict[str, type[MarketplaceAdapter]] = {
    "wildberries": WildberriesAdapter,
    "ozon": OzonAdapter,
    "yandex_market": YandexMarketAdapter,
}


def get_adapter(name: str) -> MarketplaceAdapter:
    """Возвращает адаптер маркетплейса по имени.

    Args:
        name: Название маркетплейса ("wildberries", "ozon", "yandex_market").

    Returns:
        Экземпляр адаптера.

    Raises:
        ValueError: Если маркетплейс не найден.
    """
    if name not in _MARKETPLACES:
        available = ", ".join(_MARKETPLACES.keys())
        raise ValueError(
            f"Маркетплейс '{name}' не найден. Доступные: {available}"
        )
    return _MARKETPLACES[name]()


def list_marketplaces() -> list[str]:
    """Возвращает список доступных маркетплейсов.

    Returns:
        Список названий маркетплейсов.
    """
    return list(_MARKETPLACES.keys())
