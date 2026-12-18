"""Заказы Ozon (FBS) и Яндекс Маркета → marketplace_orders.

Все HTTP-вызовы заменены фейковыми клиентами: реальный API не дергается.
"""
from __future__ import annotations

from types import SimpleNamespace
import json

import pytest
from sqlalchemy import select

from crm_app import sync as sync_mod
from crm_app.db import MarketplaceOrder, create_db, get_engine, get_session_maker
from tools import ozon_api, yam_api
from tools.ozon_http_client import OzonHttpClient


class FakeOzonClient:
    def __init__(self, pages):
        self._pages = list(pages)
        self.calls: list[tuple[str, dict]] = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return None

    async def post(self, path, body=None, cache=False):
        self.calls.append((path, body))
        return self._pages.pop(0)


class FakeYamClient:
    def __init__(self, pages):
        self._pages = list(pages)
        self.calls: list[tuple[str, dict, bool]] = []
        self.post_calls: list[tuple[str, dict, dict, bool]] = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return None

    async def get(self, path, params=None, cache=True):
        self.calls.append((path, params, cache))
        return self._pages.pop(0)

    async def post(self, path, body=None, params=None, cache=False):
        self.post_calls.append((path, body, params, cache))
        return self._pages.pop(0)


def _posting(number, products, status="awaiting_deliver"):
    return {
        "posting_number": number,
        "status": status,
        "in_process_at": "2026-10-10T08:00:00Z",
        "delivery_schema": "FBS",
        "delivery_method": {"id": 7, "name": "Courier", "warehouse_id": 9, "warehouse": "Seller warehouse"},
        "customer": {"name": "Buyer Name", "phone": "+7 999 123-45-67", "customer_email": "buyer@example.com"},
        "addressee": {"name": "Recipient Name"},
        "analytics_data": {"city": "Sensitive city", "address": "Sensitive address"},
        "financial_data": {"products": [{"payout": "999"}]},
        "products": products,
    }


def test_stage_metadata_preserves_stage_completion_time():
    completed_at = "2026-12-03T14:00:00+00:00"
    metadata = sync_mod._stage_metadata({
        "orders": {"ok": True, "count": 0, "completed_at": completed_at},
    })

    assert metadata["orders"]["ok"] is True
    assert metadata["orders"]["completed_at"] == completed_at


# ── Ozon FBS ────────────────────────────────────────────────────────────────


async def test_ozon_fetch_orders_paginates_while_has_next():
    client = FakeOzonClient([
        {
            "postings": [
                _posting("A-1", [{"price": "1000.00", "quantity": 2}]),
                _posting("A-2", [{"price": "500", "quantity": 1}]),
            ],
            "has_next": True,
            "cursor": "fbs-next-page",
        },
        {
            "postings": [_posting("A-3", [{"price": "250.5", "quantity": 1}])],
            "has_next": False,
            "cursor": "",
        },
    ])

    rows = await ozon_api.fetch_orders(
        "2026-10-01", date_to="2026-10-19T23:59:59Z", client=client,
    )

    assert [path for path, _ in client.calls] == ["/v4/posting/fbs/list"] * 2
    first_body = client.calls[0][1]
    assert first_body["filter"] == {"since": "2026-10-01T00:00:00Z", "to": "2026-10-19T23:59:59Z"}
    assert first_body["sort_dir"] == "ASC"
    assert "dir" not in first_body
    assert "offset" not in first_body
    assert first_body["limit"] == ozon_api.FBS_PAGE_LIMIT == 100
    assert first_body["with"] == {
        "analytics_data": False, "barcodes": False, "financial_data": False, "legal_info": False,
    }
    assert "cursor" not in first_body
    assert client.calls[1][1]["cursor"] == "fbs-next-page"
    assert "offset" not in client.calls[1][1]
    assert [r["id"] for r in rows] == ["A-1", "A-2", "A-3"]


async def test_ozon_fetch_orders_stops_without_has_next():
    client = FakeOzonClient([
        {"postings": [_posting("B-1", [{"price": "10", "quantity": 1}])], "has_next": False, "cursor": ""},
    ])

    rows = await ozon_api.fetch_orders("2026-10-01", date_to="2026-10-02T00:00:00Z", client=client)

    assert len(client.calls) == 1
    assert len(rows) == 1


async def test_ozon_fetch_orders_raises_when_later_page_fails():
    client = FakeOzonClient([
        {"postings": [_posting("C-1", [{"price": "10", "quantity": 1}])], "has_next": True, "cursor": "next"},
        None,
    ])

    with pytest.raises(RuntimeError, match="synchronization is incomplete"):
        await ozon_api.fetch_orders("2026-10-01", date_to="2026-10-02T00:00:00Z", client=client)


async def test_ozon_fetch_orders_rejects_missing_or_repeated_cursor():
    missing = FakeOzonClient([{"postings": [_posting("D-1", [])], "has_next": True}])
    with pytest.raises(RuntimeError, match="cursor is missing"):
        await ozon_api.fetch_orders("2026-10-01", date_to="2026-10-02T00:00:00Z", client=missing)

    repeated = FakeOzonClient([
        {"postings": [_posting("E-1", [])], "has_next": True, "cursor": "same"},
        {"postings": [_posting("E-2", [])], "has_next": True, "cursor": "same"},
    ])
    with pytest.raises(RuntimeError, match="did not advance"):
        await ozon_api.fetch_orders("2026-10-01", date_to="2026-10-02T00:00:00Z", client=repeated)


async def test_ozon_fetch_orders_normalizes_to_unified_schema():
    client = FakeOzonClient([
        {
            "postings": [_posting("A-1", [{"price": "1000.00", "quantity": 2}, {"price": "500", "quantity": 1}])],
            "has_next": False,
            "cursor": "",
        },
    ])

    rows = await ozon_api.fetch_orders("2026-10-01", date_to="2026-10-02T00:00:00Z", client=client)

    # Нормализованная схема + ключ raw (исходный JSON Ozon, попадает в raw_data)
    assert rows[0]["id"] == "A-1"
    assert rows[0]["record_type"] == "order"
    assert "price" not in rows[0]
    assert rows[0]["quantity"] == 3
    assert rows[0]["status"] == "awaiting_deliver"
    assert rows[0]["date"] == "2026-10-10"
    assert rows[0]["raw"]["posting_number"] == "A-1"
    assert rows[0]["raw"]["products"][0] == {"quantity": 2}
    assert set(rows[0]["raw"]) <= {
        "posting_number", "status", "substatus", "in_process_at", "delivery_schema",
        "delivery_method", "products",
    }
    # Запрос идёт с financial_data=True — иначе экономика удержания пустая
    assert client.calls[0][1]["with"]["financial_data"] is False


# ── Яндекс Маркет ───────────────────────────────────────────────────────────


async def test_yam_fetch_orders_since_pages_by_pager_without_cache():
    client = FakeYamClient([
        {
            "orders": [{
                "id": 9001, "status": "DELIVERED", "creationDate": "10-10-2026 12:30:00",
                "itemsTotal": 1500.0, "items": [{"offerId": "x", "count": 2, "price": 750}],
            }],
            "pager": {"pagesCount": 2, "currentPage": 1},
        },
        {
            "orders": [{
                "id": 9002, "status": "PROCESSING", "creationDate": "11-10-2026 09:00:00",
                "items": [{"offerId": "y", "count": 1, "price": 300}, {"offerId": "z", "count": 2, "price": 100}],
            }],
            "pager": {"pagesCount": 2, "currentPage": 2},
        },
    ])

    rows = await yam_api.fetch_orders_since("2026-10-01", "555", client=client)

    assert len(client.calls) == 2
    path, params, cache = client.calls[0]
    assert path == "/v2/campaigns/555/orders"
    assert params == {"fromDate": "01-10-2026", "page": 1, "pageSize": yam_api.YAM_ORDERS_PAGE_SIZE}
    assert cache is False
    assert client.calls[1][1]["page"] == 2
    assert rows[0]["id"] == "9001"
    assert rows[0]["record_type"] == "order"
    assert rows[0]["price"] == 1500.0
    assert rows[0]["quantity"] == 2
    assert rows[0]["status"] == "DELIVERED"
    assert rows[0]["date"] == "2026-10-10T12:30:00+03:00"
    # Сырой JSON ЯМ сохранён для raw_data
    assert rows[0]["raw"]["id"] == 9001
    assert rows[0]["raw"]["itemsTotal"] == 1500.0
    # itemsTotal отсутствует → сумма по позициям: 300×1 + 100×2 = 500
    assert rows[1]["id"] == "9002"
    assert rows[1]["price"] == 500.0
    assert rows[1]["quantity"] == 3
    assert rows[1]["raw"]["items"][0]["offerId"] == "y"


async def test_yam_business_orders_paginates_and_captures_program_and_source():
    client = FakeYamClient([
        {
            "orders": [{
                "orderId": 9011,
                "status": "PROCESSING",
                "creationDate": "2026-10-10T12:30:00+03:00",
                "programType": "EXPRESS",
                "sourcePlatform": "OZON",
                "delivery": {"type": "DELIVERY", "deliveryPartnerType": "MARKET"},
                "items": [{"count": 2, "prices": {"payment": {"value": 250}}}],
            }],
            "paging": {"nextPageToken": "next-page"},
        },
        {"orders": [{"orderId": 9012, "programType": "FBY", "items": []}], "paging": {}},
    ])

    rows = await yam_api.fetch_business_orders_since(
        "2026-10-01", "777", ["555", "556"], client=client,
    )

    assert [call[0] for call in client.post_calls] == [
        "/v1/businesses/777/orders", "/v1/businesses/777/orders",
    ]
    assert client.post_calls[0][1] == {
        "dates": {"creationDateFrom": "2026-10-01"},
        "fake": False,
        "campaignIds": [555, 556],
    }
    assert client.post_calls[0][2] == {"limit": 50}
    assert client.post_calls[1][2] == {"limit": 50, "pageToken": "next-page"}
    assert client.post_calls[0][3] is False
    assert [row["id"] for row in rows] == ["9011", "9012"]
    assert rows[0]["_hermes_source_operation"] == "POST /v1/businesses/{businessId}/orders"
    assert rows[0]["raw"]["programType"] == "EXPRESS"
    assert rows[0]["raw"]["sourcePlatform"] == "OZON"


async def test_yam_business_orders_chunks_campaign_ids_at_api_limit():
    campaign_ids = [str(campaign_id) for campaign_id in range(1, 52)]
    client = FakeYamClient([
        {"orders": [{"orderId": 9901, "programType": "FBY"}], "paging": {}},
        {"orders": [{"orderId": 9902, "programType": "DBS"}], "paging": {}},
    ])

    rows = await yam_api.fetch_business_orders_since(
        "2026-10-01", "777", campaign_ids, client=client,
    )

    assert len(client.post_calls) == 2
    assert client.post_calls[0][1]["campaignIds"] == list(range(1, 51))
    assert client.post_calls[1][1]["campaignIds"] == [51]
    assert [row["id"] for row in rows] == ["9901", "9902"]


async def test_yam_business_orders_fails_if_page_safety_cap_truncates_results(monkeypatch):
    monkeypatch.setattr(yam_api, "YAM_ORDERS_MAX_PAGES", 1)
    client = FakeYamClient([
        {"orders": [{"orderId": 9901}], "paging": {"nextPageToken": "more"}},
    ])

    with pytest.raises(RuntimeError, match="100-page safety limit"):
        await yam_api.fetch_business_orders_since(
            "2026-10-01", "777", ["555"], client=client,
        )


# ── Запись в marketplace_orders (реальная SQLite во временной папке) ───────


async def test_ozon_and_yam_rows_persist_to_marketplace_orders(tmp_path):
    db_path = tmp_path / "marketplace_orders.db"
    await create_db(db_path)
    engine = get_engine(db_path)
    ozon_rows = [{
        "id": "A-1", "record_type": "order", "quantity": 3,
        "status": "awaiting_deliver", "date": "2026-10-10",
        "raw": {
            "posting_number": "A-1", "status": "awaiting_deliver", "in_process_at": "2026-10-10",
            "delivery_schema": "FBS", "products": [{"sku": 123, "offer_id": "SELLER-SKU", "quantity": 3}],
        },
        "_hermes_source_operation": "POST /v4/posting/fbs/list",
    }]
    yam_rows = [{
        "id": "9001", "record_type": "order", "price": 1500.0, "quantity": 2,
        "status": "DELIVERED", "date": "2026-10-10T12:30:00+03:00",
        "raw": {
            "orderId": 9001, "programType": "EXPRESS", "sourcePlatform": "WILDBERRIES",
            "delivery": {"type": "PICKUP"},
        },
        "_hermes_source_operation": "POST /v1/businesses/{businessId}/orders",
    }]
    try:
        maker = get_session_maker(engine)
        async with maker() as db:
            assert await sync_mod._persist_marketplace_orders(db, "shopX", "ozon", ozon_rows) == 1
            assert await sync_mod._persist_marketplace_orders(db, "shopX", "yam", yam_rows) == 1
            # повторный синк не дублирует строки (upsert по shop_uid + order_id)
            await sync_mod._persist_marketplace_orders(db, "shopX", "ozon", ozon_rows)

        async with maker() as db:
            result = await db.execute(
                select(MarketplaceOrder).where(MarketplaceOrder.shop_uid == "shopX").order_by(MarketplaceOrder.order_id)
            )
            stored = result.scalars().all()
    finally:
        await engine.dispose()

    # сортировка по order_id: "9001" < "A-1" лексикографически
    assert [(o.marketplace, o.order_id, o.record_type, o.price) for o in stored] == [
        ("yam", "9001", "order", 1500.0),
        ("ozon", "A-1", "order", 0.0),
    ]
    ozon_order = next(order for order in stored if order.marketplace == "ozon")
    assert ozon_order.price_basis_status == "missing_price_basis"
    assert ozon_order.seller_price_basis is None
    assert ozon_order.buyer_paid_price is None
    ozon_raw = json.loads(ozon_order.raw_data)
    assert ozon_raw["products"] == [{"sku": 123, "offer_id": "SELLER-SKU", "quantity": 3}]
    assert "price" not in ozon_raw
    assert "customer" not in ozon_raw
    assert "addressee" not in ozon_raw
    yam_order = next(order for order in stored if order.marketplace == "yam")
    assert yam_order.fulfillment_model == "EXPRESS"
    assert yam_order.fulfillment_variant is None
    assert yam_order.model_resolution == "EXACT"
    assert yam_order.vendor_model_value == "EXPRESS"
    assert yam_order.source_operation == "POST /v1/businesses/{businessId}/orders"
    assert yam_order.source_platform == "WILDBERRIES"
    assert yam_order.delivery_route == "PICKUP"


async def test_wb_fulfillment_variant_and_source_operation_round_trip(tmp_path):
    db_path = tmp_path / "wb_fulfillment_provenance.db"
    await create_db(db_path)
    engine = get_engine(db_path)
    try:
        maker = get_session_maker(engine)
        async with maker() as db:
            assert await sync_mod._persist_marketplace_orders(
                db,
                "shopWB",
                "wb",
                [{
                    "id": 88,
                    "deliveryType": "edbs",
                    "record_type": "order",
                    "_hermes_source_operation": "GET /api/v3/dbs/orders/new",
                }],
            ) == 1
        async with maker() as db:
            stored = await db.scalar(
                select(MarketplaceOrder).where(
                    MarketplaceOrder.shop_uid == "shopWB",
                    MarketplaceOrder.order_id == "88",
                )
            )
    finally:
        await engine.dispose()

    assert stored is not None
    assert stored.fulfillment_model == "DBS"
    assert stored.fulfillment_variant == "EDBS"
    assert stored.model_resolution == "EXACT"
    assert stored.vendor_model_value == "edbs"
    assert stored.source_operation == "GET /api/v3/dbs/orders/new"


# ── Ветвление _stage_orders ─────────────────────────────────────────────────


@pytest.fixture
def stage_env(tmp_path, monkeypatch):
    """Подменяет получение секрета и доступ к данным магазина; возвращает db-сессию."""
    monkeypatch.setattr(sync_mod, "shop_access_data", lambda shop: shop.access)
    monkeypatch.setattr(
        "crm_app.portal_onboarding.resolve_marketplace_secret",
        lambda marketplace, access: "test-api-key",
    )
    return tmp_path / "stage_orders.db"


async def test_stage_orders_ozon_fetches_and_saves(stage_env, monkeypatch):
    await create_db(stage_env)
    engine = get_engine(stage_env)
    captured = {}

    async def fake_fetch(date_from, date_to=None, client=None):
        captured["date_from"] = date_from
        captured["client"] = client
        return [{"id": "A-1", "record_type": "order", "price": 100.0, "quantity": 1,
                 "status": "delivered", "date": "2026-10-10T08:00:00Z"}]

    monkeypatch.setattr(ozon_api, "fetch_orders", fake_fetch)
    job = SimpleNamespace(marketplace="ozon", shop_uid="shopO")
    shop = SimpleNamespace(access={"client_id": "cid-1"})
    try:
        async with get_session_maker(engine)() as db:
            result = await sync_mod._stage_orders(db, job, shop, None)
        async with get_session_maker(engine)() as db:
            stored = (await db.execute(select(MarketplaceOrder))).scalars().all()
    finally:
        await engine.dispose()

    assert result == {"ok": True, "count": 1, "saved": 1}
    assert isinstance(captured["client"], OzonHttpClient)
    assert len(captured["date_from"]) == 10  # YYYY-MM-DD, окно 30 дней
    assert [(o.marketplace, o.order_id, o.shop_uid) for o in stored] == [("ozon", "A-1", "shopO")]


async def test_stage_orders_yam_fetches_and_saves(stage_env, monkeypatch):
    await create_db(stage_env)
    engine = get_engine(stage_env)
    captured = {}

    async def fake_fetch(date_from, business_id, campaign_ids, client=None):
        captured["business_id"] = business_id
        captured["campaign_ids"] = campaign_ids
        return [{
            "id": "9001", "record_type": "order", "price": 1500.0, "quantity": 2,
            "status": "DELIVERED", "date": "2026-10-10T12:30:00+03:00",
            "raw": {"orderId": 9001, "programType": "FBY"},
            "_hermes_source_operation": "POST /v1/businesses/{businessId}/orders",
        }]

    monkeypatch.setattr(yam_api, "fetch_business_orders_since", fake_fetch)
    job = SimpleNamespace(marketplace="yam", shop_uid="shopY")
    shop = SimpleNamespace(access={"business_id": 777, "campaign_id": 555,
                                   "campaign_ids": ["555", "556"]})
    try:
        async with get_session_maker(engine)() as db:
            result = await sync_mod._stage_orders(db, job, shop, None)
        async with get_session_maker(engine)() as db:
            stored = (await db.execute(select(MarketplaceOrder))).scalars().all()
    finally:
        await engine.dispose()

    assert result == {"ok": True, "count": 1, "saved": 1}
    assert captured["business_id"] == "777"
    assert captured["campaign_ids"] == ["555", "556"]
    assert [(o.marketplace, o.order_id) for o in stored] == [("yam", "9001")]
    assert stored[0].fulfillment_model == "FBY"
    assert stored[0].model_resolution == "EXACT"


async def test_stage_orders_skips_fetch_without_credentials(stage_env, monkeypatch):
    await create_db(stage_env)
    engine = get_engine(stage_env)

    async def must_not_call(*args, **kwargs):
        raise AssertionError("fetch must not run without campaign_id")

    monkeypatch.setattr(yam_api, "fetch_business_orders_since", must_not_call)
    job = SimpleNamespace(marketplace="yam", shop_uid="shopY")
    shop = SimpleNamespace(access={})
    try:
        async with get_session_maker(engine)() as db:
            result = await sync_mod._stage_orders(db, job, shop, None)
    finally:
        await engine.dispose()

    assert result["ok"] is False