"""Коллизия ключей marketplace_orders в _persist_marketplace_orders.

Регрессия класса a850b1e (WB): sale-строка, перезаписывающая order по тем же
ключам. Для ozon/yam строк приходит только record_type='order', но функция
общая — персистит и sale/return, и потому требует тех же гарантий:

  1. order N и sale N с одним числовым id сосуществуют (ключ sale не пересекается).
  2. Для sale приоритет saleID над srid — иначе osag-ключи совпадают с заказами.
  3. Повторный upsert не дублирует и не сбивает record_type.
"""
from __future__ import annotations

from sqlalchemy import select

from crm_app import sync as sync_mod
from crm_app.db import MarketplaceOrder, create_db, get_engine, get_session_maker


def _sale_row(sale_id: str, srid: str | None = None, price: float = 500.0) -> dict:
    """Sale-строка в схеме WB статистики: saleID главный, srid за ним."""
    row: dict = {"record_type": "sale", "saleID": sale_id, "price": price,
                 "quantity": 1, "status": "sold", "date": "2026-10-10T08:00:00Z"}
    if srid is not None:
        row["srid"] = srid
    return row


def _order_row(order_id: str, price: float = 1200.0) -> dict:
    return {"record_type": "order", "srid": order_id, "price": price, "quantity": 1,
            "status": "active", "isCancel": False, "date": "2026-10-09T08:00:00Z"}


async def _persist(db_path, rows, shop_uid="shopC", marketplace="wb"):
    engine = get_engine(db_path)
    try:
        async with get_session_maker(engine)() as db:
            saved = await sync_mod._persist_marketplace_orders(db, shop_uid, marketplace, rows)
            stored = (await db.execute(
                select(MarketplaceOrder).where(MarketplaceOrder.shop_uid == shop_uid)
                .order_by(MarketplaceOrder.order_id)
            )).scalars().all()
        return saved, stored
    finally:
        await engine.dispose()


async def test_order_and_sale_same_numeric_id_coexist(tmp_path):
    db_path = tmp_path / "collision.db"
    await create_db(db_path)
    # один и тот же числовой id пришёл и как заказ, и как продажа (данные WB)
    await _persist(db_path, [_order_row("777")], shop_uid="shopC1")

    engine = get_engine(db_path)
    try:
        async with get_session_maker(engine)() as db:
            await sync_mod._persist_marketplace_orders(db, "shopC1", "wb", [_sale_row("777")])
            stored = (await db.execute(
                select(MarketplaceOrder).where(MarketplaceOrder.shop_uid == "shopC1")
                .order_by(MarketplaceOrder.order_id)
            )).scalars().all()
    finally:
        await engine.dispose()

    keys = [(o.order_id, o.record_type) for o in stored]
    assert ("777", "order") in keys
    assert ("sale:777", "sale") in keys
    assert len(keys) == 2  # ни одна строка не затёрла другую


async def test_sale_prefers_saleid_over_srid(tmp_path):
    db_path = tmp_path / "saleid_priority.db"
    await create_db(db_path)
    # заказ занял ключ srid=999; sale с тем же srid, но своим saleID="A5"
    await _persist(db_path, [_order_row("999")], shop_uid="shopC2")
    saved, stored = await _persist(
        db_path, [{"record_type": "sale", "srid": "999", "saleID": "A5", "price": 700.0,
                   "quantity": 1, "status": "sold", "date": "2026-10-10T08:00:00Z"}],
        shop_uid="shopC2",
    )
    assert saved == 1
    types = {(o.order_id, o.record_type, o.price) for o in stored}
    assert ("999", "order", 1200.0) in types      # заказ жив
    assert ("sale:A5", "sale", 700.0) in types    # sale keyed by saleID, не srid


async def test_repeat_sale_upsert_no_duplicate_no_type_flip(tmp_path):
    db_path = tmp_path / "upsert.db"
    await create_db(db_path)
    await _persist(db_path, _sale_row("A1"), shop_uid="shopC3")
    # повторный синк, обновлённая цена
    saved, stored = await _persist(
        db_path, [_sale_row("A1", price=800.0)], shop_uid="shopC3",
    )
    assert saved == 1
    assert len(stored) == 1
    one = stored[0]
    assert one.order_id == "sale:A1"
    assert one.record_type == "sale"
    assert one.price == 800.0


async def test_ozon_yam_rows_own_a_single_keyspace(tmp_path):
    """Ozon/ЯМ: только order; ключи id не конфликтуют со sale-префиксом."""
    db_path = tmp_path / "ozonyam.db"
    await create_db(db_path)
    rows = [
        {"record_type": "order", "id": "P-123", "price": 2500.0, "quantity": 1,
         "status": "awaiting_deliver", "date": "2026-10-10T08:00:00Z"},
    ]
    saved, stored = await _persist(db_path, rows, shop_uid="shopO1", marketplace="ozon")
    assert saved == 1
    assert [(o.marketplace, o.order_id, o.record_type) for o in stored] == [
        ("ozon", "P-123", "order"),
    ]