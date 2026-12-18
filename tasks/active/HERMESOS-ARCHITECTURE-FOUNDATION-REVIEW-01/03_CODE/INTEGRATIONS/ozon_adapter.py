"""Ozon-адаптер — реальный адаптер на Seller API.

Авторизация: заголовки Client-Id + Api-Key.
Базовые ставки (TODO: сверить с офертой Ozon):
- Комиссия: FBO ~13%, FBS ~15%, realFBS ~18%
- Логистика: 5% от цены
- Эквайринг: 1.5%
"""

from __future__ import annotations

import os
import time
from collections.abc import Sequence
from typing import Any, ClassVar

import requests
from dotenv import load_dotenv

from operations.wizards.marketplaces.base import (
    MarketplaceAdapter,
    NormalizedProduct,
    NormalizedSaleRow,
)
from operations.wizards.marketplaces.ozon.reviews import (
    fetch_reviews as ozon_fetch_reviews,
)

# Загружаем .env из корня проекта
load_dotenv()


class OzonAdapter(MarketplaceAdapter):
    """Адаптер для Ozon Seller API.

    Базовые ставки:
    - Комиссия: FBO ~13%, FBS ~15%, realFBS ~18%
    - Логистика: 5% от цены
    - Эквайринг: 1.5%
    """

    # Комиссия по моделям (TODO: сверить с офертой Ozon)
    _COMMISSION_PCT: ClassVar[dict[str, float]] = {
        "fbo": 13.0,
        "fbs": 15.0,
        "realfbs": 18.0,
    }

    # Логистика: 5% от цены (TODO: уточнить формулу)
    _LOGISTICS_PCT: float = 5.0

    # Эквайринг: 1.5%
    _ACQUIRING_PCT: float = 1.5

    # Таймаут HTTP-запросов (сек)
    _TIMEOUT: int = 15

    # TTL кэша (сек) — 24 часа
    _CACHE_TTL: int = 86400

    # Лимит SKU на один запрос /v3/product/info/list (ограничение Ozon)
    _BATCH_LIMIT: int = 1000

    def __init__(self) -> None:
        """Инициализация адаптера.

        Загружает креды из .env через dotenv. НЕ делает сетевых вызовов.
        """
        self._client_id: str = os.getenv("OZON_CLIENT_ID", "")
        self._api_key: str = os.getenv("OZON_API_KEY", "")
        self._api_url: str = os.getenv(
            "OZON_API_URL", "https://api-seller.ozon.ru"
        )
        # Кэш: {key: (timestamp, value)}
        self._cache: dict[str, tuple[float, Any]] = {}

    @property
    def name(self) -> str:
        return "ozon"

    @property
    def sales_models(self) -> list[str]:
        return ["FBO", "FBS", "realFBS"]

    def _request(self, method: str, path: str, body: dict | None = None) -> dict:
        """Выполняет HTTP-запрос к Ozon Seller API.

        Args:
            method: HTTP-метод (GET, POST, ...).
            path: Путь API (например, "/v3/product/list").
            body: Тело запроса (для POST).

        Returns:
            Ответ API в виде словаря.

        Raises:
            RuntimeError: При HTTP-ошибке (содержит код и текст).
        """
        url = f"{self._api_url}{path}"
        headers = {
            "Client-Id": self._client_id,
            "Api-Key": self._api_key,
            "Content-Type": "application/json",
        }

        try:
            response = requests.request(
                method=method,
                url=url,
                headers=headers,
                json=body,
                timeout=self._TIMEOUT,
            )
            response.raise_for_status()
            return response.json()
        except requests.exceptions.HTTPError as exc:
            status = exc.response.status_code if exc.response is not None else "?"
            text = exc.response.text[:200] if exc.response is not None else str(exc)
            raise RuntimeError(f"Ozon API HTTP {status}: {text}") from exc
        except requests.exceptions.RequestException as exc:
            raise RuntimeError(f"Ozon API error: {exc}") from exc

    def _cache_get(self, key: str) -> Any | None:
        """Получает значение из кэша, если оно не истекло.

        Args:
            key: Ключ кэша.

        Returns:
            Значение или None, если кэш пуст или истёк.
        """
        if key not in self._cache:
            return None
        ts, value = self._cache[key]
        if time.time() - ts > self._CACHE_TTL:
            del self._cache[key]
            return None
        return value

    def _cache_set(self, key: str, value: Any) -> None:
        """Сохраняет значение в кэш.

        Args:
            key: Ключ кэша.
            value: Значение.
        """
        self._cache[key] = (time.time(), value)

    def get_commission(self, category: str, model: str) -> dict[str, Any]:
        """Возвращает комиссию Ozon.

        Args:
            category: Категория товара.
            model: Модель продаж (FBO, FBS, realFBS).

        Returns:
            Словарь с ключами: value_pct, source, confidence.
        """
        # TODO: сверить с офертой Ozon
        model_lower = model.lower()
        value_pct = self._COMMISSION_PCT.get(model_lower, 15.0)
        return {
            "value_pct": value_pct,
            "source": "estimate",
            "confidence": "low",
        }

    def get_logistics_cost(self, volume_l: float, warehouse: str | None = None) -> float:
        """Возвращает стоимость логистики Ozon.

        Args:
            volume_l: Объём товара в литрах.
            warehouse: Название склада (опционально).

        Returns:
            Стоимость логистики в рублях.
        """
        # TODO: уточнить формулу логистики Ozon
        # Сейчас — заглушка: 5% от цены (объём не используется)
        return 0.0

    def get_acquiring_pct(self) -> float:
        """Возвращает ставку эквайринга Ozon долей.

        Оферта Ozon задаёт 1,5%; контракт адаптеров — доля, поэтому наружу
        отдаём 0.015. Единственный источник правды — ``_ACQUIRING_PCT``.

        Returns:
            0.015 (1,5%)
        """
        return self._ACQUIRING_PCT / 100

    def calc_payout(
        self,
        rrc: float,
        category: str,
        model: str,
        spp_pct: float = 0.0,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Рассчитывает выплату продавцу.

        Args:
            rrc: РРЦ со скидкой (₽).
            category: Категория товара.
            model: Модель продаж.
            spp_pct: СПП в процентах.
            **kwargs: Дополнительные параметры.

        Returns:
            Словарь с ``payout_rub`` и разбивкой по статьям.
        """
        # TODO: сверить с офертой Ozon
        commission_info = self.get_commission(category, model)
        commission_pct = commission_info["value_pct"]

        commission = rrc * commission_pct / 100
        logistics = rrc * self._LOGISTICS_PCT / 100
        acquiring = rrc * self.get_acquiring_pct()  # доля, без /100

        payout = rrc - commission - logistics - acquiring

        return {
            "payout_rub": round(payout, 2),
            "breakdown": {
                "commission_rub": round(commission, 2),
                "logistics_rub": round(logistics, 2),
                "acquiring_rub": round(acquiring, 2),
            },
            "commission_pct": commission_pct,
            "logistics_pct": self._LOGISTICS_PCT,
            #: Проценты — как в оферте (1.5 = 1,5%): поле читает человек и UI.
            "acquiring_pct": self._ACQUIRING_PCT,
            "sales_model": model,
            "category": category,
        }

    def detect_sales_model(self, row: dict[str, Any]) -> str:
        """Определяет модель продаж по строке отчёта.

        Args:
            row: Строка отчёта Ozon.

        Returns:
            Модель продаж ("fbo", "fbs", "realfbs").
        """
        # Ищем в delivery_method / scheme / model
        raw = (
            row.get("delivery_method")
            or row.get("scheme")
            or row.get("model")
            or row.get("sellingProgram")
        )
        if raw is None:
            return "fbo"
        raw_lower = str(raw).lower()
        if "realfbs" in raw_lower or "real_fbs" in raw_lower:
            return "realfbs"
        if "fbs" in raw_lower:
            return "fbs"
        if "fbo" in raw_lower:
            return "fbo"
        return "fbo"

    def normalize_sales_report(
        self, raw_rows: list[dict[str, Any]]
    ) -> list[NormalizedSaleRow]:
        """Нормализует строки отчёта Ozon в единый формат.

        Args:
            raw_rows: Сырые строки отчёта Ozon.

        Returns:
            Список нормализованных строк продаж.
        """
        normalized = []
        for row in raw_rows:
            model = self.detect_sales_model(row)
            revenue = float(row.get("revenue", 0))
            commission = revenue * self.get_commission(
                row.get("category", ""), model
            )["value_pct"] / 100
            logistics = revenue * self._LOGISTICS_PCT / 100
            acquiring = revenue * self._ACQUIRING_PCT / 100
            payout = revenue - commission - logistics - acquiring

            normalized.append(
                NormalizedSaleRow(
                    marketplace="ozon",
                    sku_id=str(row.get("sku", row.get("sku_id", row.get("product_id", "")))),
                    date=str(row.get("date", "")),
                    quantity=int(row.get("quantity", 1)),
                    revenue_rub=revenue,
                    commission_rub=commission,
                    logistics_rub=logistics,
                    acquiring_rub=acquiring,
                    payout_rub=payout,
                    sales_model=model,
                    category=str(row.get("category", "")),
                )
            )
        return normalized

    @staticmethod
    def _to_sku_int(sku_id: str | int) -> int:
        """Приводит SKU к int — Ozon принимает только положительные числа.

        Args:
            sku_id: SKU строкой или числом.

        Returns:
            SKU как int.

        Raises:
            ValueError: Если SKU не является положительным числом.
        """
        try:
            value = int(sku_id)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Ozon SKU должен быть числом: {sku_id!r}") from exc
        if value <= 0:
            raise ValueError(f"Ozon SKU должен быть больше нуля: {sku_id!r}")
        return value

    @staticmethod
    def _card_from_item(item: dict[str, Any]) -> NormalizedProduct:
        """Собирает NormalizedProduct из элемента ответа /v3/product/info/list.

        Args:
            item: Элемент массива items из ответа Ozon.

        Returns:
            Нормализованный товар.
        """
        return NormalizedProduct(
            marketplace="ozon",
            sku_id=str(item.get("sku") or item.get("id") or ""),
            name=str(item.get("name") or ""),
            price=float(item.get("price") or 0),
            # Seller API не отдаёт рейтинг и число отзывов — это публичная витрина.
            rating=0.0,
            reviews_count=0,
            # Карточка принадлежит нашему аккаунту — публичного seller_id у неё нет.
            seller_id="",
            category=str(item.get("description_category_id") or ""),
        )

    def fetch_products_batch(
        self, sku_ids: Sequence[str | int]
    ) -> list[NormalizedProduct]:
        """Пакетно получает карточки через POST /v3/product/info/list.

        Ozon принимает до 1000 SKU за запрос и молча пропускает неизвестные,
        поэтому вызывающий получает только найденные карточки.

        Args:
            sku_ids: Список SKU (строки или числа).

        Returns:
            Список найденных NormalizedProduct в порядке ответа Ozon.

        Raises:
            ValueError: Если какой-то SKU не является положительным числом.
        """
        unique = list(dict.fromkeys(self._to_sku_int(s) for s in sku_ids))
        if not unique:
            return []

        cards: list[NormalizedProduct] = []
        for start in range(0, len(unique), self._BATCH_LIMIT):
            chunk = unique[start : start + self._BATCH_LIMIT]
            result = self._request(
                "POST",
                "/v3/product/info/list",
                body={"sku": chunk},
            )
            cards.extend(
                self._card_from_item(item) for item in result.get("items", [])
            )
        return cards

    def fetch_card(self, sku_id: str) -> dict[str, Any]:
        """Получает данные карточки товара через POST /v3/product/info/list.

        Важно: /v3/product/list фильтр по sku игнорирует — на любой sku
        возвращает начало каталога продавца. Поэтому карточка берётся из
        info/list, который отдаёт название, цену и категорию.

        Args:
            sku_id: Идентификатор товара (SKU Ozon).

        Returns:
            Нормализованный товар (NormalizedProduct).

        Raises:
            ValueError: Если SKU не число или не больше нуля.
        """
        sku = self._to_sku_int(sku_id)
        cache_key = f"card:{sku}"
        cached = self._cache_get(cache_key)
        if cached is not None:
            return cached

        cards = self.fetch_products_batch([sku])
        if cards:
            card = cards[0]
        else:
            # Graceful fallback: неизвестный SKU — пустая карточка.
            card = NormalizedProduct(
                marketplace="ozon",
                sku_id=str(sku),
                name="",
                price=0.0,
                rating=0.0,
                reviews_count=0,
                seller_id="",
                category="",
            )

        self._cache_set(cache_key, card)
        return card

    def public_fallback(self, sku_id: str) -> dict[str, Any] | None:
        """Fallback на публичные данные (TODO: реализация через Playwright).

        Если Seller API недоступен — попробовать публичный парсинг.
        Это первый шаг к двум каналам данных (Seller API + публичный),
        как описано в ADR-010.

        Args:
            sku_id: Идентификатор товара.

        Returns:
            Словарь с данными карточки или None.
        """
        # TODO: Реализовать публичный парсинг через Playwright
        # Сейчас — заглушка
        return None

    def fetch_reviews(self, sku_id: str, limit: int = 100) -> list[dict[str, Any]]:
        """Получает отзывы через Ozon Seller API.

        Args:
            sku_id: Идентификатор товара (SKU Ozon).
            limit: Максимальное количество отзывов.

        Returns:
            Список словарей с отзывами.
        """
        return ozon_fetch_reviews(sku_id, limit)
