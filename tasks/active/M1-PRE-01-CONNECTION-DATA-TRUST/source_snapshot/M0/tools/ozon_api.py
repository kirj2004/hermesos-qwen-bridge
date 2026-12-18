"""Ozon Seller API — 7 методов с нормализацией.

Методы:
    fetch_cards — POST /v3/product/list (карточки товаров)
    card_details — POST /v3/product/info/list (детали по SKU)
    prices — POST /v1/product/import/prices (обновление цен)
    orders — POST /v3/posting/fbo/list (заказы FBO)
    analytics — POST /v1/analytics/data (аналитика продаж)
    finance — POST /v1/finance/accrual/by-day (транзакции)
    reviews — POST /v2/review/list (отзывы)

Все функции асинхронные, принимают OzonHttpClient.
"""
from __future__ import annotations

import os
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from dotenv import load_dotenv

from crm_app.marketplace_validation import normalize_ozon_sku_id

from .ozon_http_client import OzonHttpClient

load_dotenv()


def _get_client() -> OzonHttpClient:
    """Создаёт OzonHttpClient из переменных окружения."""
    client_id = os.getenv("OZON_CLIENT_ID", "")
    api_key = os.getenv("OZON_API_KEY", "")
    base_url = (
        os.getenv("OZON_API_URL")
        or os.getenv("OZON_API_BASE_URL")
        or "https://api-seller.ozon.ru"
    )
    return OzonHttpClient(
        client_id=client_id,
        api_key=api_key,
        base_url=base_url,
        rate_limit=0.5,
        cache_ttl=3600,
        timeout=30.0,
    )


async def fetch_cards(
    limit: int = 100,
    cursor: str | None = None,
) -> dict[str, Any]:
    """Получает карточки товаров через POST /v3/product/list.

    Args:
        limit: Количество карточек (макс. 1000).
        cursor: last_id для пагинации (None → первая страница).

    Returns:
        {
            "items": [{sku_id, name, price, category, ...}, ...],
            "total_items": int,
            "last_id": str | None,
        }
    """
    async with _get_client() as client:
        data = await client.post(
            "/v3/product/list",
            body={
                "filter": {"visibility": "ALL"},
                "limit": limit,
                "last_id": cursor or "",
            },
        )

    if data is None:
        return {"items": [], "total_items": 0, "last_id": None}

    result = data.get("result") or {}
    items = result.get("items") or []
    return {
        "items": [_normalize_card(item) for item in items],
        "total_items": result.get("total_items", 0),
        "last_id": result.get("last_id"),
    }


async def card_details(
    sku_ids: list[int],
) -> list[dict[str, Any]]:
    """Получает детали товаров через POST /v5/product/info/list.

    Args:
        sku_ids: Список SKU (до 1000 за запрос).

    Returns:
        Список деталей в нормализованном формате:
        [{sku_id, name, price, description, attributes, ...}, ...]
    """
    if not sku_ids:
        return []

    async with _get_client() as client:
        data = await client.post(
            "/v3/product/info/list",
            body={"sku": [int(s) for s in sku_ids]},
        )

    if data is None:
        return []

    items = data.get("result", {}).get("items") or data.get("items") or []
    return [_normalize_card_detail(item) for item in items]


async def prices(
    prices: list[dict[str, Any]],
) -> dict[str, Any]:
    """Обновляет цены через POST /v1/product/import/prices.

    Args:
        prices: Список цен [{product_id, price, old_price, ...}, ...]

    Returns:
        {success: bool, count: int, error: str | None}
    """
    if not prices:
        return {"success": True, "count": 0, "error": None}

    async with _get_client() as client:
        data = await client.post(
            "/v1/product/import/prices",
            body={"prices": prices},
        )

    if data is None:
        return {"success": False, "count": 0, "error": "API returned None"}

    return {
        "success": True,
        "count": len(prices),
        "error": None,
    }


async def orders(
    limit: int = 100,
    offset: int = 0,
    date_from: str | None = None,
    date_to: str | None = None,
) -> list[dict[str, Any]]:
    """Получает заказы FBO через актуальный POST /v3/posting/fbo/list.

    Args:
        limit: Количество заказов (макс. 500).
        offset: Смещение.
        date_from: Дата начала (ISO).
        date_to: Дата конца (ISO).

    Returns:
        Список заказов в нормализованном формате:
        [{order_id, sku_id, status, price, quantity, date}, ...]
    """
    body: dict[str, Any] = {"limit": limit, "offset": offset}
    if date_from:
        body["date_from"] = date_from
    if date_to:
        body["date_to"] = date_to

    async with _get_client() as client:
        data = await client.post(
            "/v3/posting/fbo/list",
            body=body,
        )

    if data is None:
        return []

    items = data.get("result", {}).get("items") or data.get("items") or []
    return [
        {**_normalize_order(item), "_hermes_source_operation": "POST /v3/posting/fbo/list"}
        for item in items
    ]


# ── FBS-отправления для Live Ledger ─────────────────────────────────────────

FBS_PAGE_LIMIT = 100  # OpenAPI PostingFbsListRequest.limit maximum is 100.
FBS_MAX_PAGES = 50  # Bounded sync; incomplete pagination raises instead of returning partial data.
FINANCE_ACCRUAL_MAX_PAGES_PER_DAY = 100  # Cursor expires after 15 minutes; requests remain sequential.


def _iso_utc_start(date_from: str) -> str:
    """Normalize a date-only value to the UTC start of day."""
    return f"{date_from}T00:00:00Z" if len(date_from) == 10 else date_from


FBS_POSTING_RESPONSE_FIELDS = frozenset({
    "addressee", "analytics_data", "available_actions", "barcodes", "cancellation",
    "customer", "container", "container_sort_type", "delivering_date", "delivery_method",
    "delivery_schema", "destination_place_id", "destination_place_name", "external_order",
    "financial_data", "in_process_at", "is_click_and_collect", "is_express", "is_multibox",
    "is_presortable", "integration_type_flow", "legal_info", "multi_box_qty", "optional",
    "order_id", "order_number", "parent_posting_number", "pickup_code_verified_at",
    "posting_number", "prr_option", "products", "quantum_id", "require_blr_traceable_attrs", "requirements",
    "scanit", "shipment_date", "shipment_date_without_delay", "sorting_center", "status",
    "substatus", "tariffication", "tariffication_steps", "tpl_integration_type",
    "tracking_number", "volume_weight",
})
FBS_DELIVERY_METHOD_FIELDS = frozenset({"id", "name", "tpl_provider", "tpl_provider_id", "warehouse", "warehouse_id"})
FBS_PRODUCT_FIELDS = frozenset({
    "imei", "is_blr_traceable", "is_marketplace_buyout", "name", "offer_id", "price",
    "product_color", "quantity", "sealing_allowed", "sku", "weight",
})


def _minimal_fbs_posting(posting: dict[str, Any]) -> dict[str, Any]:
    """Project the owner-confirmed v4 response schema onto the minimum order dataset.

    Unknown fields fail closed so vendor schema drift cannot silently expand storage.
    Known but unnecessary fields are deliberately discarded.
    """
    unknown = set(posting) - FBS_POSTING_RESPONSE_FIELDS
    if unknown:
        raise ValueError(f"Ozon FBS response contains unreviewed top-level fields: {sorted(unknown)}")

    allowed_top_level = ("posting_number", "status", "substatus", "in_process_at", "delivery_schema")
    string_fields = {"posting_number", "status", "substatus", "in_process_at", "delivery_schema"}
    safe = {}
    posting_number = posting.get("posting_number")
    if not isinstance(posting_number, str) or not posting_number.strip():
        raise ValueError("Ozon FBS posting_number is required and must be a non-empty string")
    for key in allowed_top_level:
        if key not in posting:
            continue
        value = posting[key]
        if value is not None and key in string_fields and not isinstance(value, str):
            raise ValueError(f"Ozon FBS field {key} must be a string")
        if key == "in_process_at" and value is not None:
            try:
                parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            except ValueError as exc:
                raise ValueError("Ozon FBS in_process_at must be an ISO date-time") from exc
            # Day-level precision is sufficient for seller order ageing and reduces linkability.
            value = parsed.date().isoformat()
        safe[key] = value

    delivery = posting.get("delivery_method")
    if delivery is not None:
        if not isinstance(delivery, dict):
            raise ValueError("Ozon FBS delivery_method must be an object")
        unknown_delivery = set(delivery) - FBS_DELIVERY_METHOD_FIELDS
        if unknown_delivery:
            raise ValueError(f"Ozon FBS delivery_method contains unreviewed fields: {sorted(unknown_delivery)}")
        safe_delivery = {}
        for key in ("id", "warehouse_id"):
            if key not in delivery or delivery[key] is None:
                continue
            if type(delivery[key]) is not int:
                raise ValueError(f"Ozon FBS delivery_method.{key} must be an integer")
            safe_delivery[key] = delivery[key]
        safe["delivery_method"] = safe_delivery

    products = posting.get("products")
    if products is not None:
        if not isinstance(products, list):
            raise ValueError("Ozon FBS products must be an array")
        safe_products = []
        for product in products:
            if not isinstance(product, dict):
                raise ValueError("Ozon FBS product entry must be an object")
            unknown_product = set(product) - FBS_PRODUCT_FIELDS
            if unknown_product:
                raise ValueError(f"Ozon FBS product contains unreviewed fields: {sorted(unknown_product)}")
            safe_product = {}
            for key in ("sku", "offer_id", "quantity"):
                if key not in product or product[key] is None:
                    continue
                if key == "offer_id" and not isinstance(product[key], str):
                    raise ValueError("Ozon FBS products[].offer_id must be a string")
                if key in {"sku", "quantity"} and type(product[key]) is not int:
                    raise ValueError(f"Ozon FBS products[].{key} must be an integer")
                safe_product[key] = product[key]
            safe_products.append(safe_product)
        safe["products"] = safe_products
    return safe


def _normalize_fbs_posting(posting: dict[str, Any]) -> dict[str, Any]:
    """Normalize an FBS posting and retain only an explicit PII-minimized payload."""
    safe_posting = _minimal_fbs_posting(posting)
    products = safe_posting.get("products") or []
    quantity = sum(int(product.get("quantity") or 0) for product in products)
    return {
        "id": str(safe_posting.get("posting_number") or ""),
        "record_type": "order",
        # FBS listing is not a confirmed financial source; leave price absent/unknown.
        "quantity": quantity,
        "status": safe_posting.get("status"),
        "date": safe_posting.get("in_process_at"),
        "raw": safe_posting,
        "_hermes_source_operation": "POST /v4/posting/fbs/list",
    }


async def fetch_orders(
    date_from: str,
    date_to: str | None = None,
    client: OzonHttpClient | None = None,
) -> list[dict[str, Any]]:
    """Fetch FBS postings through the documented opaque cursor pagination contract.

    Any API error, missing cursor, repeated cursor, or exhausted page budget raises;
    callers must not persist a partial result as a complete synchronization.
    """
    since = _iso_utc_start(date_from)
    to = date_to or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    rows: list[dict[str, Any]] = []
    client = client or _get_client()
    cursor: str | None = None
    seen_cursors: set[str] = set()
    async with client:
        for page_number in range(FBS_MAX_PAGES):
            body: dict[str, Any] = {
                "sort_dir": "ASC",
                "filter": {"since": since, "to": to},
                "limit": FBS_PAGE_LIMIT,
                "with": {"analytics_data": False, "barcodes": False, "financial_data": False, "legal_info": False},
            }
            if cursor:
                body["cursor"] = cursor
            data = await client.post("/v4/posting/fbs/list", body=body)
            if data is None:
                raise RuntimeError(f"Ozon FBS page {page_number + 1} failed; synchronization is incomplete")
            if not isinstance(data, dict) or set(data) - {"postings", "has_next", "cursor"}:
                raise ValueError("Ozon FBS v4 response must use the reviewed top-level response schema")
            postings = data.get("postings")
            if not isinstance(postings, list):
                raise ValueError("Ozon FBS response is missing the postings array")
            if any(not isinstance(posting, dict) for posting in postings):
                raise ValueError("Ozon FBS response contains a malformed posting")
            has_next = data.get("has_next")
            if type(has_next) is not bool:
                raise ValueError("Ozon FBS response has_next must be a boolean")
            response_cursor = data.get("cursor")
            if response_cursor is not None and not isinstance(response_cursor, str):
                raise ValueError("Ozon FBS response cursor must be a string")
            rows.extend(_normalize_fbs_posting(posting) for posting in postings)
            if not has_next:
                return rows
            next_cursor = response_cursor
            if not isinstance(next_cursor, str) or not next_cursor:
                raise RuntimeError("Ozon FBS has_next=true but response cursor is missing")
            if next_cursor == cursor or next_cursor in seen_cursors:
                raise RuntimeError("Ozon FBS pagination cursor did not advance")
            seen_cursors.add(next_cursor)
            cursor = next_cursor
    raise RuntimeError(f"Ozon FBS page budget exhausted ({FBS_MAX_PAGES}); synchronization is incomplete")


async def analytics(
    date_from: str,
    date_to: str,
    metrics: list[str] | None = None,
) -> dict[str, Any]:
    """Получает аналитику продаж через POST /v1/analytics/data.

    Args:
        date_from: Дата начала (ISO).
        date_to: Дата конца (ISO).
        metrics: Список метрик (по умолчанию: revenue, orders, units).

    Returns:
        Аналитика в нормализованном формате:
        {date, revenue, orders, units, ...}
    """
    if metrics is None:
        metrics = ["revenue", "orders", "units"]

    async with _get_client() as client:
        data = await client.post(
            "/v1/analytics/data",
            body={
                "date_from": date_from,
                "date_to": date_to,
                "metrics": metrics,
                "dimension": ["day"],
                "limit": 100,
                "offset": 0,
            },
        )

    if data is None:
        return {}

    return _normalize_analytics(data)


def _validated_accrual_rows(
    data: Any,
    *,
    field: str,
    operation: str,
) -> list[dict[str, Any]]:
    """Validate an Ozon finance response without silently dropping rows."""
    if not isinstance(data, dict) or not isinstance(data.get(field), list):
        raise ValueError(
            f"Ozon {operation} response does not match the documented top-level schema"
        )
    rows = data[field]
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            raise ValueError(
                f"Ozon {operation} response field {field}[{index}] must be an object"
            )
    return [dict(row) for row in rows]


async def _finance_accrual_by_day_request(
    client: OzonHttpClient,
    accrual_date: str,
    last_id: str = "",
) -> dict[str, Any]:
    data = await client.post(
        "/v1/finance/accrual/by-day",
        body={"date": accrual_date, "last_id": last_id or ""},
    )
    if data is None:
        raise RuntimeError("Ozon finance accrual-by-day request failed; result is unknown")
    rows = _validated_accrual_rows(
        data, field="accruals", operation="accrual-by-day"
    )
    if "last_id" in data and not isinstance(data["last_id"], str):
        raise ValueError("Ozon accrual-by-day response last_id must be a string when present")
    cursor = data.get("last_id", "")
    return {
        "accruals": rows,
        "last_id": cursor,
        "has_more": bool(cursor),
        "source_operation": "POST /v1/finance/accrual/by-day",
    }


async def finance_accrual_by_day(
    accrual_date: str,
    last_id: str = "",
    *,
    client: OzonHttpClient | None = None,
    allow_beta: bool = False,
) -> dict[str, Any]:
    """Fetch one page using an explicitly supplied shop-scoped client."""
    if not allow_beta:
        raise RuntimeError("Ozon finance accrual-by-day is tagged BetaMethod; explicit allow_beta=True is required")
    if client is None:
        raise RuntimeError("Shop-scoped Ozon client is required; finance result is unknown")
    date.fromisoformat(accrual_date)
    if not isinstance(last_id, str):
        raise ValueError("Ozon accrual-by-day last_id cursor must be a string")
    async with client:
        return await _finance_accrual_by_day_request(client, accrual_date, last_id)


async def finance_accrual_types(
    *, client: OzonHttpClient | None = None, allow_beta: bool = False
) -> list[dict[str, Any]]:
    """Fetch the Ozon accrual type dictionary with a shop-scoped client."""
    if not allow_beta:
        raise RuntimeError("Ozon finance accrual-types is tagged BetaMethod; explicit allow_beta=True is required")
    if client is None:
        raise RuntimeError("Shop-scoped Ozon client is required; finance result is unknown")
    async with client:
        data = await client.post("/v1/finance/accrual/types")
    if data is None:
        raise RuntimeError("Ozon finance accrual-types request failed; result is unknown")
    return _validated_accrual_rows(
        data, field="accrual_types", operation="accrual-types"
    )


async def finance_accrual_postings(
    posting_numbers: list[str],
    *,
    client: OzonHttpClient | None = None,
    allow_beta: bool = False,
) -> list[dict[str, Any]]:
    """Fetch posting-level accrual detail with a shop-scoped client."""
    numbers = [str(number).strip() for number in posting_numbers if str(number).strip()]
    if not 1 <= len(numbers) <= 200:
        raise ValueError("Ozon accrual posting_numbers must contain between 1 and 200 values")
    if not allow_beta:
        raise RuntimeError("Ozon finance accrual-postings is tagged BetaMethod; explicit allow_beta=True is required")
    if client is None:
        raise RuntimeError("Shop-scoped Ozon client is required; finance result is unknown")
    async with client:
        data = await client.post(
            "/v1/finance/accrual/postings",
            body={"posting_numbers": numbers},
        )
    if data is None:
        raise RuntimeError("Ozon finance accrual-postings request failed; result is unknown")
    return _validated_accrual_rows(
        data, field="posting_accruals", operation="accrual-postings"
    )


async def finance(
    date_from: str,
    date_to: str,
    *,
    client: OzonHttpClient | None = None,
    allow_beta: bool = False,
) -> list[dict[str, Any]]:
    """Fetch daily accruals sequentially through one explicitly scoped client.

    These are Ozon accrual records, not bank payouts, net settlement, SKU profit,
    or a reconstructed legacy transaction list. Global environment credentials
    are deliberately not a fallback for finance operations.
    """
    if not allow_beta:
        raise RuntimeError("Ozon finance accrual endpoints are tagged BetaMethod; explicit allow_beta=True is required")
    if client is None:
        raise RuntimeError("Shop-scoped Ozon client is required; finance result is unknown")
    start = date.fromisoformat(date_from[:10])
    end = date.fromisoformat(date_to[:10])
    if start > end:
        raise ValueError("date_from must not be later than date_to")
    rows: list[dict[str, Any]] = []
    async with client:
        day = start
        while day <= end:
            cursor = ""
            seen_cursors: set[str] = set()
            for _ in range(FINANCE_ACCRUAL_MAX_PAGES_PER_DAY):
                page = await _finance_accrual_by_day_request(client, day.isoformat(), cursor)
                rows.extend(page["accruals"])
                next_cursor = page["last_id"]
                if not next_cursor:
                    break
                if next_cursor == cursor or next_cursor in seen_cursors:
                    raise RuntimeError(f"Ozon finance cursor did not advance for {day.isoformat()}")
                seen_cursors.add(next_cursor)
                cursor = next_cursor
            else:
                raise RuntimeError(
                    f"Ozon finance page budget exhausted for {day.isoformat()}; result is incomplete"
                )
            day += timedelta(days=1)
    return rows


def _aggregate_review_metrics(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Aggregate transient review rows by seller SKU and calendar month."""
    grouped: dict[tuple[str, str], dict[str, Any]] = {}
    for row in rows:
        sku_id = str(row.get("sku_id") or "")
        month = str(row.get("date") or "")
        if not sku_id or not month:
            raise ValueError("Ozon aggregate review row requires SKU and published month")
        key = (sku_id, month)
        group = grouped.setdefault(key, {
            "sku_id": sku_id, "date": month, "rating_sum": 0.0, "review_count": 0,
            "comments_amount": 0, "photos_amount": 0, "videos_amount": 0,
            "comments_amount_complete": True, "photos_amount_complete": True,
            "videos_amount_complete": True,
            "positive_count": 0, "neutral_count": 0, "negative_count": 0,
        })
        rating = int(row["rating"])
        group["rating_sum"] += rating
        group["review_count"] += 1
        if rating >= 4:
            group["positive_count"] += 1
        elif rating == 3:
            group["neutral_count"] += 1
        else:
            group["negative_count"] += 1
        for field in ("comments_amount", "photos_amount", "videos_amount"):
            value = row.get(field)
            if value is None:
                group[f"{field}_complete"] = False
            else:
                group[field] += value
    output = []
    for key in sorted(grouped):
        group = grouped[key]
        count = group.pop("review_count")
        rating_sum = group.pop("rating_sum")
        metric = {
            **group,
            "rating": round(rating_sum / count, 2),
            "review_count": count,
            "rating_basis": "sample_average_returned_reviews",
        }
        for field in ("comments_amount", "photos_amount", "videos_amount"):
            is_known = metric.pop(f"{field}_complete")
            if not is_known:
                metric[field] = None
        output.append(metric)
    return output


async def reviews(
    sku_id: int,
    limit: int = 1000,
    *,
    client: OzonHttpClient | None = None,
) -> dict[str, Any]:
    """Fetch minimized Reviews v2 data through a caller-supplied shop-scoped client."""
    if client is None:
        raise RuntimeError("Shop-scoped Ozon client is required; review result is unknown")
    sku_id_text = normalize_ozon_sku_id(sku_id)
    if type(limit) is not int or not 1 <= limit <= 1000:
        raise ValueError("limit must be an integer between 1 and 1000")
    target = limit
    page_limit = max(20, min(target, 100))
    output: list[dict[str, Any]] = []
    cursor = ""
    seen_cursors: set[str] = set()
    async with client as client:
        for _ in range(50):
            body: dict[str, Any] = {
                "filters": {"skus": [sku_id_text]},
                "limit": page_limit,
                "sort_dir": "DESC",
            }
            if cursor:
                body["last_id"] = cursor
            data = await client.post("/v2/review/list", body=body)
            if data is None:
                raise RuntimeError("Ozon review list request failed; result is unknown")
            if not isinstance(data, dict) or set(data) - {"reviews", "has_next", "last_id"}:
                raise ValueError("Ozon v2 review response must use the reviewed top-level response schema")
            review_rows = data.get("reviews")
            if not isinstance(review_rows, list) or any(not isinstance(item, dict) for item in review_rows):
                raise ValueError("Ozon v2 review response does not match the documented schema")
            has_next = data.get("has_next")
            if type(has_next) is not bool:
                raise ValueError("Ozon v2 review response has_next must be a boolean")
            response_cursor = data.get("last_id")
            if response_cursor is not None and not isinstance(response_cursor, str):
                raise ValueError("Ozon v2 review response last_id must be a string")
            output.extend(
                _normalize_review(
                    item,
                    fallback_sku_id=sku_id_text,
                    expected_sku_id=int(sku_id_text),
                )
                for item in review_rows
            )
            if len(output) >= target or not has_next:
                selected = output[:target]
                limit_truncated = len(output) > target or has_next
                is_complete = not limit_truncated
                return {
                    "metrics": _aggregate_review_metrics(selected),
                    "is_complete": is_complete,
                    "processed_count": len(selected),
                    "requested_limit": target,
                    "truncation_reason": "result_limit_reached" if limit_truncated else None,
                }
            next_cursor = response_cursor
            if not isinstance(next_cursor, str) or not next_cursor:
                raise RuntimeError("Ozon review has_next=true but last_id is missing")
            if next_cursor == cursor or next_cursor in seen_cursors:
                raise RuntimeError("Ozon review pagination cursor did not advance")
            seen_cursors.add(next_cursor)
            cursor = next_cursor
    selected = output[:target]
    return {
        "metrics": _aggregate_review_metrics(selected),
        "is_complete": False,
        "processed_count": len(selected),
        "requested_limit": target,
        "truncation_reason": "page_budget_exhausted",
    }


# ── Нормализация ─────────────────────────────────────────────────────────────


def _normalize_card(item: dict[str, Any]) -> dict[str, Any]:
    """Нормализует карточку товара."""
    return {
        "sku_id": str(item.get("product_id") or item.get("sku") or ""),
        "name": str(item.get("name") or ""),
        "price": _to_decimal(item.get("price", 0)),
        "category": str(item.get("description_category_id") or ""),
        "barcode": str(item.get("barcode") or ""),
    }


def _normalize_card_detail(item: dict[str, Any]) -> dict[str, Any]:
    """Нормализует детали товара."""
    return {
        "sku_id": str(item.get("sku") or fallback_sku_id),
        "name": str(item.get("name") or ""),
        "price": _to_decimal(item.get("price", 0)),
        "description": str(item.get("description") or ""),
        "attributes": item.get("attributes") or [],
    }


def _normalize_order(item: dict[str, Any]) -> dict[str, Any]:
    """Нормализует заказ."""
    return {
        "order_id": str(item.get("order_id") or ""),
        "sku_id": str(item.get("product_id") or ""),
        "status": str(item.get("status") or ""),
        "price": _to_decimal(item.get("price", 0)),
        "quantity": int(item.get("quantity", 1)),
        "date": str(item.get("created_at") or ""),
    }


def _normalize_analytics(data: dict[str, Any]) -> dict[str, Any]:
    """Нормализует аналитику."""
    return {
        "data": data.get("result") or data.get("data") or [],
    }



OZON_REVIEW_RESPONSE_FIELDS = frozenset({
    "comments_amount", "id", "is_rating_participant", "order_status", "photos_amount",
    "published_at", "rating", "sku", "status", "text", "videos_amount",
})


def _normalize_review(
    item: dict[str, Any],
    *,
    fallback_sku_id: str = "",
    expected_sku_id: int | None = None,
) -> dict[str, Any]:
    """Return aggregate-only review metrics; never retain free text or stable review IDs."""
    unknown = set(item) - OZON_REVIEW_RESPONSE_FIELDS
    if unknown:
        raise ValueError(f"Ozon review response contains unreviewed fields: {sorted(unknown)}")
    published_at = item.get("published_at")
    month_bucket = ""
    if isinstance(published_at, str) and len(published_at) >= 7:
        try:
            parsed = datetime.fromisoformat(published_at.replace("Z", "+00:00"))
            month_bucket = parsed.strftime("%Y-%m-01")
        except ValueError as exc:
            raise ValueError("Ozon review published_at does not match the documented date-time shape") from exc
    if not month_bucket:
        raise ValueError("Ozon review published_at is missing; aggregate month is unknown")
    rating_value = item.get("rating")
    if type(rating_value) is not int or not 1 <= rating_value <= 5:
        raise ValueError("Ozon review rating must be an integer between 1 and 5")
    rating = rating_value
    for field in ("comments_amount", "photos_amount", "videos_amount"):
        value = item.get(field)
        if value is not None and (type(value) is not int or value < 0):
            raise ValueError(f"Ozon review {field} must be a non-negative integer")
    sku_value = item.get("sku")
    if sku_value is not None and type(sku_value) is not int:
        raise ValueError("Ozon review sku must be an integer")
    if expected_sku_id is not None and sku_value is not None and sku_value != expected_sku_id:
        raise ValueError("Ozon review sku does not match the requested SKU")
    return {
        "rating": rating,
        "date": month_bucket,
        "sku_id": str(item.get("sku") or fallback_sku_id),
        "comments_amount": item.get("comments_amount"),
        "photos_amount": item.get("photos_amount"),
        "videos_amount": item.get("videos_amount"),
    }



def _to_decimal(value: Any) -> Decimal:
    """Приводит значение к Decimal."""
    try:
        return Decimal(str(value))
    except Exception:
        return Decimal("0")


# ── Smoke helper ────────────────────────────────────────────────────────────


async def fetch_limits() -> dict[str, Any]:
    """Остатки лимитов через POST /v4/product/info/limit.

    Returns:
        {daily_create: {usage, limit}, daily_update: {usage, limit}, total: {usage, limit}}
    """
    async with _get_client() as client:
        data = await client.post("/v4/product/info/limit", body={})

    if data is None:
        return {}

    return {
        "daily_create": data.get("daily_create") or {},
        "daily_update": data.get("daily_update") or {},
        "total": data.get("total") or {},
    }


async def smoke() -> dict[str, Any]:
    """Smoke-тест: fetch_cards(5)."""
    result = await fetch_cards(limit=5)
    items = result.get("items") or []
    return {
        "cards": len(items),
        "total_items": result.get("total_items", 0),
        "first": items[0] if items else None,
    }