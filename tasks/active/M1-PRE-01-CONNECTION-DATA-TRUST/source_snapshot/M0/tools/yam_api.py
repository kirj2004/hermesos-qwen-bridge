"""Яндекс.Марket Partner API v2 — методы для Free+Базовый тариф.

Методы:
  1. fetch_campaigns() — список кампаний (§14: автоопределение campaign_id, business_id)
  2. fetch_orders(campaign_id, limit) — заказы кампании (POST /v2/campaigns/{cid}/stats/orders)
  3. fetch_order_statuses(campaign_id) — статусы заказов (GET /v2/campaigns/{cid}/orders)
  4. fetch_offerings(business_id, offer_ids) — товары по SKU (POST /v2/businesses/{bid}/offer-mappings)
  5. fetch_order_prices(campaign_id) — обновления цен предложений
  6. fetch_reports(campaign_id) — генерация отчётов

Использование:
    from tools.yam_api import fetch_orders, load_api_key
    api_key = load_api_key()
    data = fetch_orders(campaign_id="123", api_key=api_key)
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import pathlib
import sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

# Путь к operations
OPS = pathlib.Path(__file__).resolve().parent.parent
if str(OPS) not in sys.path:
    sys.path.insert(0, str(OPS))

from tools.yam_http_client import YamHttpClient, token_refresh_hint

logger = logging.getLogger("yam_api")

# ── Загрузка конфигурации ────────────────────────────────────────────────────


def load_api_key() -> str:
    """Загружает Api-Key Яндекс.Маркета из .env или переменной окружения."""
    api_key = os.getenv("YANDEX_MARKET_API_KEY", "")
    if not api_key:
        env_path = OPS / ".env"
        if env_path.exists():
            for line in env_path.read_text().splitlines():
                line = line.strip()
                if line.startswith("YANDEX_MARKET_API_KEY="):
                    api_key = line.split("=", 1)[1].strip().strip('"').strip("'")
                    break
    if not api_key:
        raise ValueError("YANDEX_MARKET_API_KEY not found in .env or environment")
    return api_key


def load_business_id() -> str:
    """Загружает business_id из .env или переменной окружения."""
    bid = os.getenv("YANDEX_MARKET_BUSINESS_ID", "")
    if not bid:
        env_path = OPS / ".env"
        if env_path.exists():
            for line in env_path.read_text().splitlines():
                line = line.strip()
                if line.startswith("YANDEX_MARKET_BUSINESS_ID="):
                    bid = line.split("=", 1)[1].strip().strip('"').strip("'")
                    break
    if not bid:
        raise ValueError("YANDEX_MARKET_BUSINESS_ID not found in .env or environment")
    return bid


def load_campaign_id() -> str:
    """Загружает campaign_id из .env или переменной окружения."""
    cid = os.getenv("YANDEX_MARKET_CAMPAIGN_ID", "")
    if not cid:
        env_path = OPS / ".env"
        if env_path.exists():
            for line in env_path.read_text().splitlines():
                line = line.strip()
                if line.startswith("YANDEX_MARKET_CAMPAIGN_ID="):
                    cid = line.split("=", 1)[1].strip().strip('"').strip("'")
                    break
    if not cid:
        raise ValueError("YANDEX_MARKET_CAMPAIGN_ID not found in .env or environment")
    return cid


def load_api_url() -> str:
    """Загружает API URL из .env или переменной окружения."""
    url = os.getenv("YANDEX_MARKET_API_URL", "")
    if not url:
        env_path = OPS / ".env"
        if env_path.exists():
            for line in env_path.read_text().splitlines():
                line = line.strip()
                if line.startswith("YANDEX_MARKET_API_URL="):
                    url = line.split("=", 1)[1].strip().strip('"').strip("'")
                    break
    url = url or os.getenv("YAM_API_BASE_URL") or "https://api.partner.market.yandex.ru"
    return url


# ── Вспомогательные функции ─────────────────────────────────────────────────


def _rows(raw: Any) -> list:
    """Извлекает список строк из ответа API."""
    if isinstance(raw, list):
        return raw
    if isinstance(raw, dict):
        for key in ("data", "rows", "offers", "orders", "items", "result", "prices", "mappings", "reports"):
            val = raw.get(key)
            if isinstance(val, list):
                return val
    return []


def _money(val: Any) -> Decimal | None:
    """Конвертирует значение в Decimal (для денег)."""
    if val is None:
        return None
    try:
        return Decimal(str(val))
    except Exception:
        return None


def _run_async(coro: Any) -> Any:
    """Запускает асинхронную корутину в синхронном контексте."""
    try:
        loop = asyncio.get_event_loop()
        if loop.is_running():
            import concurrent.futures
            with concurrent.futures.ThreadPoolExecutor() as pool:
                return pool.submit(asyncio.run, coro).result()
        return loop.run_until_complete(coro)
    except RuntimeError:
        return asyncio.run(coro)


# ── 6 методов API ───────────────────────────────────────────────────────────


async def _fetch_campaigns(api_key: str, api_url: str) -> dict:
    """§14: Список кампаний с автоопределением campaign_id и business_id."""
    async with YamHttpClient(api_key=api_key, api_url=api_url) as client:
        data = await client.get("/v2/campaigns")
    if not data:
        return {"ok": False, "error": "no data", "campaigns": []}
    campaigns = data.get("campaigns", [])
    if not isinstance(campaigns, list):
        campaigns = []
    return {"ok": True, "campaigns": campaigns, "count": len(campaigns)}


async def _fetch_orders(campaign_id: str, api_key: str, api_url: str, limit: int = 50) -> dict:
    """2. Заказы кампании (POST /v2/campaigns/{cid}/stats/orders)."""
    async with YamHttpClient(api_key=api_key, api_url=api_url) as client:
        data = await client.post(f"/v2/campaigns/{campaign_id}/stats/orders", body={"limit": limit})
    if not data:
        return {"ok": False, "error": "no data", "orders": []}
    result = data.get("result", {})
    orders = result.get("orders", []) if isinstance(result, dict) else []
    return {"ok": True, "orders": orders, "count": len(orders)}


async def _fetch_order_statuses(campaign_id: str, api_key: str, api_url: str) -> dict:
    """3. Статусы заказов (GET /v2/campaigns/{cid}/orders)."""
    async with YamHttpClient(api_key=api_key, api_url=api_url) as client:
        data = await client.get(f"/v2/campaigns/{campaign_id}/orders", params={"limit": 1})
    if not data:
        return {"ok": False, "error": "no data", "statuses": []}
    orders = _rows(data)
    statuses = set()
    for order in orders:
        if isinstance(order, dict) and "status" in order:
            statuses.add(order["status"])
    return {"ok": True, "statuses": list(statuses), "count": len(statuses)}


async def _fetch_offerings(business_id: str, offer_ids: list[str], api_key: str, api_url: str) -> dict:
    """4. Товары по SKU (POST /v2/businesses/{bid}/offer-mappings)."""
    async with YamHttpClient(api_key=api_key, api_url=api_url) as client:
        data = await client.post(
            f"/v2/businesses/{business_id}/offer-mappings",
            body={"offerIds": offer_ids},
        )
    if not data:
        return {"ok": False, "error": "no data", "offerings": []}
    result = data.get("result", {})
    offerings = result.get("offerMappings", []) if isinstance(result, dict) else []
    return {"ok": True, "offerings": offerings, "count": len(offerings)}


async def _fetch_order_prices(campaign_id: str, api_key: str, api_url: str) -> dict:
    """5. Обновления цен предложений."""
    async with YamHttpClient(api_key=api_key, api_url=api_url) as client:
        data = await client.get(f"/v2/campaigns/{campaign_id}/offer-prices/updates", params={"limit": 100})
    if not data:
        return {"ok": False, "error": "no data", "prices": []}
    prices = _rows(data)
    return {"ok": True, "prices": prices, "count": len(prices)}


async def _fetch_reports(campaign_id: str, api_key: str, api_url: str) -> dict:
    """6. Генерация отчётов."""
    async with YamHttpClient(api_key=api_key, api_url=api_url) as client:
        data = await client.post("/v2/reports/generation", body={"campaignId": campaign_id})
    if not data:
        return {"ok": False, "error": "no data", "reports": []}
    reports = _rows(data)
    return {"ok": True, "reports": reports, "count": len(reports)}


async def _calculate_tariffs(
    campaign_id: str,
    items: list[dict],
    api_key: str,
    api_url: str,
    selling_program: str | None = None,
) -> dict:
    """7. Расчёт стоимости услуг (POST /v2/tariffs/calculate).

    Официальный калькулятор Яндекс.Маркета. Возвращает стоимость услуг
    (обработка, логистика, хранение, комиссия) для каждого товара.

    Args:
        campaign_id: ID кампании (обязательный параметр API).
        items: Список товаров с полями offerId, price, categoryId,
              length, width, height, weight, quantity.
        selling_program: Модель продаж (LaaS, FBY, FBS, DBS). Если None —
             только campaignId (автоопределение модели магазином).

    Returns:
        {"ok": True, "offers": [...], "count": N} при успехе,
        {"ok": False, "error": "..."} при ошибке.
    """
    if not items:
        return {"ok": False, "error": "empty items list", "offers": []}
    if not campaign_id:
        return {"ok": False, "error": "campaign_id is required", "offers": []}

    # Формат запроса: parameters (campaignId/sellingProgram) + offers на верхнем уровне
    parameters = {"campaignId": int(campaign_id)}
    if selling_program:
        parameters["sellingProgram"] = selling_program

    body = {"parameters": parameters, "offers": items}
    async with YamHttpClient(api_key=api_key, api_url=api_url) as client:
        data = await client.post("/v2/tariffs/calculate", body=body)
    if not data:
        return {"ok": False, "error": "no data from tariffs API", "offers": []}

    result = data.get("result", {})
    offers = result.get("offers", []) if isinstance(result, dict) else []
    if not isinstance(offers, list):
        offers = []
    return {"ok": True, "offers": offers, "count": len(offers)}


# ── Заказы кампании за период для Live Ledger ───────────────────────────────

YAM_ORDERS_PAGE_SIZE = 50
YAM_ORDERS_MAX_PAGES = 100
YAM_BUSINESS_ORDERS_MAX_CAMPAIGNS = 50
_YAM_TZ = timezone(timedelta(hours=3))  # ЯМ отдаёт даты по Москве


def _yam_fromdate(date_from: str) -> str:
    """'YYYY-MM-DD' → 'DD-MM-YYYY' (формат fromDate в ЯМ)."""
    return datetime.strptime(date_from[:10], "%Y-%m-%d").strftime("%d-%m-%Y")


def _normalize_yam_order(order: dict[str, Any]) -> dict[str, Any]:
    """Заказ ЯМ → строка в единой схеме Live Ledger."""
    items = order.get("items") or []
    quantity = sum(int(item.get("count") or 1) for item in items) or 1
    price = order.get("itemsTotal")
    if price is None:
        price = sum(float(item.get("price") or 0) * int(item.get("count") or 1) for item in items)
    date_value = order.get("creationDate")
    if date_value:
        # при неизвестном формате оставляем исходную строку, как пришла из ЯМ
        with contextlib.suppress(ValueError):
            date_value = (
                datetime.strptime(date_value, "%d-%m-%Y %H:%M:%S")
                .replace(tzinfo=_YAM_TZ)
                .isoformat()
            )
    return {
        "id": str(order.get("id") or order.get("orderId") or ""),
        "record_type": "order",
        "price": round(float(price), 2),
        "quantity": quantity,
        "status": order.get("status"),
        "date": date_value,
        "raw": order,
        "_hermes_source_operation": "GET /v2/campaigns/{campaignId}/orders",
    }


async def fetch_orders_since(
    date_from: str,
    campaign_id: str,
    client: YamHttpClient,
) -> list[dict[str, Any]]:
    """Заказы кампании с date_from через GET /v2/campaigns/{campaignId}/orders.

    Пагинация page/pageSize по pager.pagesCount. Кэш отключён: статусы заказов меняются.
    Имя отличается от fetch_orders(campaign_id, ...) — та функция используется CLI и тестами.

    Ключ ``raw`` в каждой строке — исходный JSON заказа ЯМ, чтобы экономика
    удержания читала его из ``raw_data``, а не из нормализации.
    """
    rows: list[dict[str, Any]] = []
    async with client:
        page = 1
        for _ in range(YAM_ORDERS_MAX_PAGES):
            data = await client.get(
                f"/v2/campaigns/{campaign_id}/orders",
                params={
                    "fromDate": _yam_fromdate(date_from),
                    "page": page,
                    "pageSize": YAM_ORDERS_PAGE_SIZE,
                },
                cache=False,
            )
            if not data:
                break
            orders = [o for o in (data.get("orders") or []) if isinstance(o, dict)]
            rows.extend(_normalize_yam_order(o) for o in orders)
            pages_count = int((data.get("pager") or {}).get("pagesCount") or 1)
            if not orders or page >= pages_count:
                break
            page += 1
    return rows


async def fetch_business_orders_since(
    date_from: str,
    business_id: str,
    campaign_ids: list[str | int] | str | int | None,
    client: YamHttpClient,
    date_to: str | None = None,
) -> list[dict[str, Any]]:
    """Fetch business-level orders with the official order-level model fields.

    Unlike campaign-level OrderDTO, BusinessOrderDTO exposes `programType` and
    `sourcePlatform`, so this is the preferred source when normalizing model
    and upstream source. The date interval is bounded to at most 30 days by the
    caller and the vendor API contract.
    """
    rows: list[dict[str, Any]] = []
    seen_order_ids: set[str] = set()
    if campaign_ids is None:
        campaign_batches: list[list[int] | None] = [None]
    else:
        raw_campaign_ids = (
            [campaign_ids] if isinstance(campaign_ids, (str, int)) else campaign_ids
        )
        normalized_campaign_ids: list[int] = []
        seen_campaign_ids: set[int] = set()
        for value in raw_campaign_ids:
            campaign_id_text = str(value).strip()
            if not campaign_id_text.isdecimal():
                raise ValueError(f"Invalid Yandex Market campaign ID: {value!r}")
            campaign_id = int(campaign_id_text)
            if campaign_id <= 0 or campaign_id > 9_223_372_036_854_775_807:
                raise ValueError(f"Invalid Yandex Market campaign ID: {value!r}")
            if campaign_id not in seen_campaign_ids:
                seen_campaign_ids.add(campaign_id)
                normalized_campaign_ids.append(campaign_id)
        campaign_batches = [
            normalized_campaign_ids[index:index + YAM_BUSINESS_ORDERS_MAX_CAMPAIGNS]
            for index in range(0, len(normalized_campaign_ids), YAM_BUSINESS_ORDERS_MAX_CAMPAIGNS)
        ] or [None]

    async with client:
        for campaign_batch in campaign_batches:
            page_token: str | None = None
            for page_number in range(YAM_ORDERS_MAX_PAGES):
                body: dict[str, Any] = {
                    "dates": {"creationDateFrom": date_from[:10]},
                    "fake": False,
                }
                if date_to:
                    body["dates"]["creationDateTo"] = date_to[:10]
                if campaign_batch:
                    body["campaignIds"] = campaign_batch
                params: dict[str, Any] = {"limit": YAM_ORDERS_PAGE_SIZE}
                if page_token:
                    params["pageToken"] = page_token
                data = await client.post(
                    f"/v1/businesses/{business_id}/orders",
                    body=body,
                    params=params,
                    cache=False,
                )
                if not data:
                    break
                orders = [order for order in (data.get("orders") or []) if isinstance(order, dict)]
                for order in orders:
                    normalized = _normalize_yam_order(order)
                    order_id = normalized["id"]
                    if order_id and order_id in seen_order_ids:
                        continue
                    if order_id:
                        seen_order_ids.add(order_id)
                    rows.append({
                        **normalized,
                        "_hermes_source_operation": "POST /v1/businesses/{businessId}/orders",
                    })
                paging = data.get("paging") or {}
                next_page_token = paging.get("nextPageToken") if isinstance(paging, dict) else None
                if not orders or not next_page_token:
                    break
                if page_number + 1 == YAM_ORDERS_MAX_PAGES:
                    raise RuntimeError(
                        "Yandex business orders exceeded the 100-page safety limit"
                    )
                page_token = str(next_page_token)
    return rows


# ── Синхронные обёртки ──────────────────────────────────────────────────────


def fetch_campaigns(api_key: str | None = None) -> dict:
    """§14: Список кампаний (синхронная обёртка)."""
    api_key = api_key or load_api_key()
    api_url = load_api_url()
    return _run_async(_fetch_campaigns(api_key, api_url))


def fetch_orders(campaign_id: str, api_key: str | None = None, limit: int = 50) -> dict:
    """2. Заказы кампании (синхронная обёртка)."""
    api_key = api_key or load_api_key()
    api_url = load_api_url()
    return _run_async(_fetch_orders(campaign_id, api_key, api_url, limit))


def fetch_order_statuses(campaign_id: str, api_key: str | None = None) -> dict:
    """3. Статусы заказов (синхронная обёртка)."""
    api_key = api_key or load_api_key()
    api_url = load_api_url()
    return _run_async(_fetch_order_statuses(campaign_id, api_key, api_url))


def fetch_offerings(business_id: str, offer_ids: list[str], api_key: str | None = None) -> dict:
    """4. Товары по SKU (синхронная обёртка)."""
    api_key = api_key or load_api_key()
    api_url = load_api_url()
    return _run_async(_fetch_offerings(business_id, offer_ids, api_key, api_url))


def fetch_order_prices(campaign_id: str, api_key: str | None = None) -> dict:
    """5. Обновления цен предложений (синхронная обёртка)."""
    api_key = api_key or load_api_key()
    api_url = load_api_url()
    return _run_async(_fetch_order_prices(campaign_id, api_key, api_url))


def fetch_reports(campaign_id: str, api_key: str | None = None) -> dict:
    """6. Генерация отчётов (синхронная обёртка)."""
    api_key = api_key or load_api_key()
    api_url = load_api_url()
    return _run_async(_fetch_reports(campaign_id, api_key, api_url))


def calculate_tariffs(
    campaign_id: str,
    items: list[dict],
    api_key: str | None = None,
    selling_program: str | None = None,
) -> dict:
    """7. Расчёт стоимости услуг (синхронная обёртка).

    Официальный калькулятор Яндекс.Маркета через POST /v2/tariffs/calculate.
    Возвращает стоимость услуг (обработка, логистика, хранение, комиссия)
    для каждого товара.

    Args:
        campaign_id: ID кампании.
        items: Список товаров. Каждый товар — dict с полями:
            offerId (str), price (Decimal|int|float), categoryId (int),
            length (int), width (int), height (int),
            weight (float), quantity (int).
        selling_program: Модель продаж (LaaS, FBY, FBS, DBS). Если None —
            только campaignId (автоопределение модели магазином).

    Returns:
        {"ok": True, "offers": [...], "count": N} при успехе,
        {"ok": False, "error": "..."} при ошибке.

    Example:
        >>> items = [{
        ...     "offerId": "SKU-001",
        ...     "price": 1500,
        ...     "categoryId": 12345,
        ...     "length": 30, "width": 20, "height": 10,
        ...     "weight": 0.5, "quantity": 1,
        ... }]
        >>> result = calculate_tariffs("144267655", items)
    """
    api_key = api_key or load_api_key()
    api_url = load_api_url()
    return _run_async(_calculate_tariffs(campaign_id, items, api_key, api_url, selling_program))


# ── Selftest ────────────────────────────────────────────────────────────────


def selftest() -> int:
    """Проверка работоспособности API-клиента."""
    try:
        api_key = load_api_key()
        business_id = load_business_id()
        campaign_id = load_campaign_id()
    except ValueError as e:
        print(f"CONFIG ERROR: {e}")
        return 1

    print(f"Api-Key: {api_key[:10]}...")
    print(f"Business ID: {business_id}")
    print(f"Campaign ID: {campaign_id}")
    print(f"API URL: {load_api_url()}")
    print()

    # Smoke: campaigns (§14)
    result = fetch_campaigns(api_key)
    if result.get("ok"):
        print(f"✓ Campaigns: {result['count']} items")
    else:
        print(f"✗ Campaigns: {result.get('error', 'unknown error')}")

    # Smoke: orders
    result = fetch_orders(campaign_id, api_key)
    if result.get("ok"):
        print(f"✓ Orders: {result['count']} items")
    else:
        print(f"✗ Orders: {result.get('error', 'unknown error')}")

    return 0


def main() -> int:
    """CLI-точка входа."""
    import argparse

    parser = argparse.ArgumentParser(description="Яндекс.Маркет Partner API v2")
    parser.add_argument("--selftest", action="store_true", help="Проверка конфигурации")
    parser.add_argument("--campaigns", action="store_true", help="Список кампаний (§14)")
    parser.add_argument("--orders", action="store_true", help="Заказы кампании")
    parser.add_argument("--statuses", action="store_true", help="Статусы заказов")
    parser.add_argument("--offerings", action="store_true", help="Товары по SKU")
    parser.add_argument("--prices", action="store_true", help="Обновления цен")
    parser.add_argument("--reports", action="store_true", help="Генерация отчётов")
    parser.add_argument("--token-hint", action="store_true", help="Подсказка обновления Api-Key")
    args = parser.parse_args()

    if args.selftest:
        return selftest()

    if args.token_hint:
        print(token_refresh_hint())
        return 0

    api_key = load_api_key()
    business_id = load_business_id()
    campaign_id = load_campaign_id()

    if args.campaigns:
        result = fetch_campaigns(api_key)
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    elif args.orders:
        result = fetch_orders(campaign_id, api_key)
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    elif args.statuses:
        result = fetch_order_statuses(campaign_id, api_key)
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    elif args.offerings:
        # Для offerings нужен список offer_ids — берём из заказов
        orders_result = fetch_orders(campaign_id, api_key, limit=50)
        offer_ids = []
        for order in orders_result.get("orders", []):
            for item in order.get("items", []):
                sku = item.get("shopSku")
                if sku:
                    offer_ids.append(sku)
        if not offer_ids:
            print(json.dumps({"ok": False, "error": "no offer_ids from orders"}, ensure_ascii=False))
            return 1
        result = fetch_offerings(business_id, offer_ids, api_key)
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    elif args.prices:
        result = fetch_order_prices(campaign_id, api_key)
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    elif args.reports:
        result = fetch_reports(campaign_id, api_key)
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    else:
        parser.print_help()

    return 0


if __name__ == "__main__":
    sys.exit(main())