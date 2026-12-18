"""YandexMarket-адаптер — работа через API Я.Маркет.

Загружает ключ из .env через dotenv.
Кэш на 24 часа в памяти.
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path
from typing import Any

# Путь к wizards для импорта base
WIZARDS_DIR = Path(__file__).resolve().parents[2]
if str(WIZARDS_DIR) not in sys.path:
    sys.path.insert(0, str(WIZARDS_DIR))

from operations.wizards.marketplaces.base import (  # noqa: E402
    MarketplaceAdapter,
    NormalizedSaleRow,
)
from operations.wizards.marketplaces.yandex_market.reviews import (  # noqa: E402
    fetch_reviews as ym_fetch_reviews,
)

# Путь к .env
ENV_PATH = Path(__file__).resolve().parents[4] / ".env"

# Кэш на 24 часа
_CACHE: dict[str, Any] = {}
_CACHE_TIMESTAMP: dict[str, float] = {}
CACHE_TTL = 24 * 60 * 60  # 24 часа в секундах


class YandexMarketAdapter(MarketplaceAdapter):
    """Адаптер для Я.Маркет.

    Работает через API Я.Маркет:
    - GET /campaigns — список кампаний
    - POST /campaigns/{id}/stats/orders — статистика заказов
    - POST /tariffs/calculate — расчёт тарифов
    - POST /businesses/{id}/offer-mappings — каталог
    """

    def __init__(self) -> None:
        """Инициализация адаптера.

        Загружает ключ из .env. НЕ делает сетевых вызовов.
        """
        self._api_key = self._load_api_key()
        self._base_url = "https://api.partner.market.yandex.ru"

    def _load_api_key(self) -> str:
        """Загружает API-ключ из .env.

        Returns:
            API-ключ Я.Маркет.
        """
        try:
            from dotenv import load_dotenv

            load_dotenv(ENV_PATH)
        except ImportError:
            pass

        api_key = os.getenv("YANDEX_MARKET_API_KEY", "")
        if not api_key:
            raise ValueError(
                "YANDEX_MARKET_API_KEY не найден в .env. "
                "Добавьте ключ в файл .env (chmod 600)."
            )
        return api_key

    def _request(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Выполняет HTTP-запрос к API Я.Маркет.

        Args:
            method: HTTP-метод (GET, POST).
            path: Путь API (например, "/campaigns").
            body: Тело запроса (для POST).

        Returns:
            Ответ API в формате JSON.

        Raises:
            requests.RequestException: При ошибке запроса.
        """
        import requests

        url = f"{self._base_url}{path}"
        headers = {
            "Api-Key": self._api_key,
            "Content-Type": "application/json",
        }

        if method.upper() == "GET":
            response = requests.get(url, headers=headers, timeout=15)
        else:
            response = requests.post(url, headers=headers, json=body, timeout=15)

        response.raise_for_status()
        return response.json()

    def _get_cached(self, key: str, fetch_func) -> Any:
        """Получает данные из кэша или запрашивает API.

        Args:
            key: Ключ кэша.
            fetch_func: Функция для запроса данных.

        Returns:
            Данные из кэша или API.
        """
        now = time.time()
        if key in _CACHE and now - _CACHE_TIMESTAMP.get(key, 0) < CACHE_TTL:
            return _CACHE[key]

        data = fetch_func()
        _CACHE[key] = data
        _CACHE_TIMESTAMP[key] = now
        return data

    @property
    def name(self) -> str:
        return "yandex_market"

    @property
    def sales_models(self) -> list[str]:
        return ["FBY", "FBS", "DBS", "EXPRESS", "LAAS"]

    def get_commission(self, category: str, model: str) -> dict[str, Any]:
        """Возвращает комиссию Я.Маркет через /tariffs/calculate.

        Args:
            category: Категория товара.
            model: Модель продаж.

        Returns:
            Словарь с ключами: value_pct, source, confidence.
        """
        # TODO: Требует верификации формата ответа /tariffs/calculate
        try:
            result = self._get_cached(
                f"tariffs_{category}_{model}",
                lambda: self._request(
                    "POST",
                    "/tariffs/calculate",
                    {"category": category, "model": model},
                ),
            )
            return {
                "value_pct": result.get("commission", 0.0),
                "source": "api:tariffs/calculate",
                "confidence": "api",
            }
        except (KeyError, ValueError, RuntimeError):
            # Fallback при ошибке API
            return {
                "value_pct": 15.0,
                "source": "fallback",
                "confidence": "placeholder",
            }

    def get_logistics_cost(self, volume_l: float, warehouse: str | None = None) -> float:
        """Возвращает стоимость логистики Я.Маркет.

        Args:
            volume_l: Объём товара в литрах.
            warehouse: Название склада.

        Returns:
            Стоимость логистики в рублях.
        """
        # TODO: Требует верификации
        return 0.0

    def get_acquiring_pct(self) -> float:
        """Возвращает ставку эквайринга Я.Маркет долей.

        Returns:
            0.015 (1,5%) — fallback по оферте; требует верификации.
        """
        # TODO: Требует верификации
        return 0.015

    def calc_payout(
        self,
        rrc: float,
        category: str,
        model: str,
        spp_pct: float = 0.0,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Рассчитывает выплату продавцу (базовая формула).

        Args:
            rrc: РРЦ со скидкой (T).
            category: Категория товара.
            model: Модель продаж.
            spp_pct: СПП в процентах.
            **kwargs: Дополнительные параметры.

        Returns:
            Словарь с результатами расчёта.
        """
        commission = self.get_commission(category, model)
        x_pct = commission["value_pct"]
        ac = rrc * self.get_acquiring_pct()  # доля, без /100
        ah = rrc * (1 - x_pct / 100) - ac
        return {
            "payout_rub": round(ah, 2),
            "formula": f"AH = {rrc} × (1 − {x_pct}/100) − {ac:.2f}",
            "source": "yandex_market_api",
            "commission_pct": x_pct,
            "acquiring_pct": self.get_acquiring_pct() * 100,
            "sales_model": model,
        }

    def detect_sales_model(self, row: dict[str, Any]) -> str:
        """Определяет модель продаж из строки отчёта.

        Args:
            row: Строка отчёта Я.Маркет.

        Returns:
            Модель продаж.
        """
        # Поля: sellingProgram, deliveryMethod
        selling_program = row.get("sellingProgram", "")
        delivery_method = row.get("deliveryMethod", "")

        if selling_program:
            return selling_program
        if delivery_method:
            return delivery_method
        return "FBY"  # Default

    def normalize_sales_report(self, raw_rows: list[dict[str, Any]]) -> list[NormalizedSaleRow]:
        """Нормализует строки отчёта Я.Маркет.

        Args:
            raw_rows: Сырые строки отчёта Я.Маркет.

        Returns:
            Список нормализованных строк продаж.
        """
        normalized = []
        for row in raw_rows:
            model = self.detect_sales_model(row)
            for_pay = float(row.get("revenue", 0))
            commission = for_pay * self.get_commission(row.get("category", ""), model)["value_pct"] / 100
            acquiring = for_pay * self.get_acquiring_pct()
            payout = for_pay - commission - acquiring

            normalized.append(
                NormalizedSaleRow(
                    marketplace="yandex_market",
                    sku_id=str(row.get("sku_id", "")),
                    date=str(row.get("date", "")),
                    quantity=int(row.get("quantity", 1)),
                    revenue_rub=for_pay,
                    commission_rub=commission,
                    logistics_rub=0.0,
                    acquiring_rub=acquiring,
                    payout_rub=payout,
                    sales_model=model,
                    category=str(row.get("category", "")),
                )
            )
        return normalized

    def fetch_card(self, sku_id: str) -> dict[str, Any]:
        """Получает данные карточки товара.

        Args:
            sku_id: Идентификатор товара.

        Returns:
            Словарь с данными карточки.
        """
        # TODO: Требует верификации — /businesses/{id}/offer-mappings возвращает 404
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
        """Получает отзывы через Yandex Market Partner API.

        Args:
            sku_id: Идентификатор товара.
            limit: Максимальное количество отзывов.

        Returns:
            Список словарей с отзывами.
        """
        return ym_fetch_reviews(sku_id, limit)
