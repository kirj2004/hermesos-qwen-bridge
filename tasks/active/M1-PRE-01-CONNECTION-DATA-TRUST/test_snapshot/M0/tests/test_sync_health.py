#!/usr/bin/env python3
"""sync_health в live-sales/KPI + strict tenant isolation + finance-стойкость.

Проверяет UX-дефект из аудита: WB statistics-api упал (429) → ledger обязан
вернуть sync_health='partial' с текстом ошибки, а не молча пустой список.

Запуск:
    .venv/bin/pytest tests/test_sync_health.py -q
"""
from __future__ import annotations

import datetime as dt
import json
from unittest.mock import MagicMock

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

from crm_app.db import Base, MarketplaceOrder, Product, Shop, User


@pytest.fixture
async def db_session():
    """Изолированная SQLite БД с полной схемой."""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async_session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with async_session() as session:
        for uid, email in (
            (20, "health_a@example.com"),
            (21, "health_b@example.com"),
        ):
            session.add(User(
                id=uid,
                email=email,
                password_hash="hashed",
                name=f"User {uid}",
                agreed_to_terms=True,
                pdn_consent=True,
            ))
        await session.commit()
        yield session
    await engine.dispose()


pytestmark = pytest.mark.usefixtures("fixed_live_sales_clock")


def _mock_user(user_id: int) -> MagicMock:
    mock = MagicMock()
    mock.id = user_id
    return mock


async def _add_shop_with_sale(
    session: AsyncSession,
    *,
    user_id: int,
    shop_uid: str,
) -> Shop:
    """Магазин владельца user_id + одна продажа (raw_data как у statistics-api)."""
    shop = Shop(
        user_id=f"user_{user_id}",
        shop_uid=shop_uid,
        marketplace="wb",
        shop_name=f"Shop {shop_uid}",
        status="active",
    )
    session.add(shop)
    await session.commit()

    session.add(Product(
        shop_id=shop.id,
        external_id="123456",
        name="Товар",
        cost_json=json.dumps({"cost": 100.0}),
    ))
    session.add(MarketplaceOrder(
        shop_uid=shop_uid,
        marketplace="wb",
        order_id="sale-1",
        record_type="sale",
        nm_id=123456,
        price=1000.0,
        order_date=dt.datetime(2026, 10, 15, 12, 0, 0, tzinfo=dt.UTC),
        raw_data=json.dumps({
            "date": "2026-10-15",
            "srid": "eAB.sale1.0.0",
            "priceWithDisc": 1000.0,
            "totalPrice": 1000.0,
            "discountPercent": 10.0,
            "spp": 5.0,
            "forPay": 850.0,
        }),
    ))
    await session.commit()
    return shop


async def _set_sync_state(
    session: AsyncSession,
    *,
    shop_uid: str,
    user_id: int,
    metadata: dict,
    status: str = "active",
) -> None:
    """Пишет sync_state напрямую (как это делает run_sync через _persist_state)."""
    from crm_app.sync import SyncJob, _ensure_table, _persist_state

    await _ensure_table(session)
    job = SyncJob(
        shop_id="1",
        shop_uid=shop_uid,
        marketplace="wb",
        user_id=f"user_{user_id}",
        status=status,
        finished_at=dt.datetime.now(dt.UTC),
        metadata_json=json.dumps(metadata, ensure_ascii=False),
    )
    await _persist_state(session, job)


# ── sync_health в live-sales ─────────────────────────────────────────────────


class TestLiveSalesSyncHealth:
    @pytest.mark.asyncio
    async def test_ok_when_no_state(self, db_session):
        """Нет sync_state → sync_health='ok' (магазин никогда не синкался)."""
        from crm_app.api.modules import get_live_sales

        await _add_shop_with_sale(
            db_session, user_id=20, shop_uid="shop_ok",
        )
        await db_session.commit()

        result = await get_live_sales(
            shop_id="shop_ok",
            period_days=30,
            current_user=_mock_user(20),
            db=db_session,
        )

        assert result["sync_health"]["status"] == "ok"
        assert result["sync_health"]["errors"] == []

    @pytest.mark.asyncio
    async def test_partial_on_sales_error_429(self, db_session):
        """WB statistics-api упал с 429 → sync_health='partial' + текст ошибки."""
        from crm_app.api.modules import get_live_sales

        shop = await _add_shop_with_sale(
            db_session, user_id=20, shop_uid="shop_429",
        )
        await db_session.commit()

        # Как это сохраняет run_sync: stage_metadata["orders"]["sales_error"]
        await _set_sync_state(
            db_session,
            shop_uid=shop.shop_uid,
            user_id=20,
            metadata={
                "stages": {
                    "orders": {
                        "ok": True,
                        "count": 5,
                        "sales_error": "429 Too Many Requests",
                        "sales_unavailable": True,
                    },
                },
            },
        )
        await db_session.commit()

        result = await get_live_sales(
            shop_id="shop_429",
            period_days=30,
            current_user=_mock_user(20),
            db=db_session,
        )

        assert result["sync_health"]["status"] == "partial"
        assert result["sync_health"]["errors"]
        assert "orders" in result["sync_health"]["errors"][0]
        assert "429" in result["sync_health"]["errors"][0]

    @pytest.mark.asyncio
    async def test_partial_on_stage_error(self, db_session):
        """Падение любой стадии (error в stage-метадате) → partial."""
        from crm_app.api.modules import get_live_sales

        shop = await _add_shop_with_sale(
            db_session, user_id=20, shop_uid="shop_stage_err",
        )
        await db_session.commit()
        await _set_sync_state(
            db_session,
            shop_uid=shop.shop_uid,
            user_id=20,
            metadata={
                "stages": {
                    # Реальная сигнатура провала _stage_finance при 429
                    "finance": {"ok": True, "skipped": True, "complete": False,
                                "message": "429 Too Many Requests"},
                },
            },
        )
        await db_session.commit()

        result = await get_live_sales(
            shop_id="shop_stage_err",
            period_days=30,
            current_user=_mock_user(20),
            db=db_session,
        )

        assert result["sync_health"]["status"] == "partial"


# ── tenant isolation в live-sales ────────────────────────────────────────────


class TestLiveSalesTenantIsolation:
    @pytest.mark.asyncio
    async def test_shop_of_other_user_returns_403(self, db_session):
        """Чужой существующий магазин по shop_uid → 403, данные не утекают."""
        from fastapi import HTTPException

        from crm_app.api.modules import get_live_sales

        await _add_shop_with_sale(
            db_session, user_id=21, shop_uid="shop_alien",
        )
        await db_session.commit()

        with pytest.raises(HTTPException) as exc_info:
            await get_live_sales(
                shop_id="shop_alien",
                period_days=30,
                current_user=_mock_user(20),  # другой пользователь
                db=db_session,
            )

        assert exc_info.value.status_code == 403

    @pytest.mark.asyncio
    async def test_shop_of_other_user_by_numeric_id_returns_403(self, db_session):
        """Чужой существующий магазин по числовому id → 403 (обе ветки lookup закрыты)."""
        from fastapi import HTTPException

        from crm_app.api.modules import get_live_sales

        shop = await _add_shop_with_sale(
            db_session, user_id=21, shop_uid="shop_alien_num",
        )
        await db_session.commit()

        with pytest.raises(HTTPException) as exc_info:
            await get_live_sales(
                shop_id=str(shop.id),
                period_days=30,
                current_user=_mock_user(20),
                db=db_session,
            )

        assert exc_info.value.status_code == 403

    @pytest.mark.asyncio
    async def test_owner_still_sees_his_shop(self, db_session):
        """Владелец по-прежнему видит свой магазин после ужесточения."""
        from crm_app.api.modules import get_live_sales

        await _add_shop_with_sale(
            db_session, user_id=20, shop_uid="shop_mine",
        )
        await db_session.commit()

        result = await get_live_sales(
            shop_id="shop_mine",
            period_days=30,
            current_user=_mock_user(20),
            db=db_session,
        )

        assert result["total"] == 1
        # Без finance-детализации прибыль — оценка: null, не 750 и не 0.
        assert result["sales"][0]["is_estimated"] is True
        assert result["sales"][0]["net_profit"] is None


# ── KPI sync_health ──────────────────────────────────────────────────────────


class TestKpiSyncHealth:
    @pytest.mark.asyncio
    async def test_kpi_sync_health_partial(self, db_session, monkeypatch):
        """KPI возвращает sync_health='partial', если у магазина sales_error."""
        from crm_app.api import dashboard

        shop = await _add_shop_with_sale(
            db_session, user_id=20, shop_uid="shop_kpi429",
        )
        await db_session.commit()
        await _set_sync_state(
            db_session,
            shop_uid=shop.shop_uid,
            user_id=20,
            metadata={
                "stages": {
                    "orders": {
                        "ok": True,
                        "sales_error": "HTTP 429",
                        "sales_unavailable": True,
                    },
                },
            },
        )
        await db_session.commit()

        # KPI берёт сессию через Depends(_get_session) — подменяем dependency.
        async def _fake_session():
            yield db_session

        monkeypatch.setattr(
            dashboard, "_get_session", lambda: _fake_session(),
        )

        response = await dashboard.get_kpi(
            current_user=_mock_user(20),
            db=db_session,
            shop_id="all",
            period_days=30,
        )

        assert response["sync_health"]["status"] == "partial"
        assert any("shop_kpi429" in err for err in response["sync_health"]["errors"])

    @pytest.mark.asyncio
    async def test_kpi_sync_health_ok(self, db_session, monkeypatch):
        """KPI без ошибок синка → sync_health='ok'."""
        from crm_app.api import dashboard

        await _add_shop_with_sale(
            db_session, user_id=20, shop_uid="shop_kpi_ok",
        )
        await db_session.commit()

        async def _fake_session():
            yield db_session

        monkeypatch.setattr(
            dashboard, "_get_session", lambda: _fake_session(),
        )

        response = await dashboard.get_kpi(
            current_user=_mock_user(20),
            db=db_session,
            shop_id="all",
            period_days=30,
        )

        assert response["sync_health"]["status"] == "ok"
        assert response["sync_health"]["errors"] == []


# ── finance sync не затирает данные при ошибке ───────────────────────────────


class TestFinanceSyncPreservesData:
    @pytest.mark.asyncio
    async def test_finance_api_failure_keeps_old_rows(self, db_session, monkeypatch):
        """WB finance-api упал (429) → старые строки отчёта остаются в БД."""
        from sqlalchemy import select

        from crm_app.db import WbFinanceReport

        shop = await _add_shop_with_sale(
            db_session, user_id=20, shop_uid="shop_fin_fail",
        )
        await db_session.commit()

        # Магазин с WB-токеном, чтобы стадия дошла до fetch (и получила 429)
        from crm_app.shop_store import encrypt_secret

        shop.api_key_encrypted = encrypt_secret("test_wb_token")
        await db_session.commit()

        # Старые данные от прошлого успешного синка
        db_session.add(WbFinanceReport(
            shop_uid=shop.shop_uid,
            owner_id="user_20",
            marketplace="wb",
            date_from="2026-10-01",
            date_to="2026-10-31",
            period="weekly",
            report_id=835103438,
            srid="eAB.sale1.0.0",
            nm_id=123456,
            sale_dt="2026-10-15T12:00:00Z",
            seller_oper_name="Продажа",
            for_pay="850.0",
            penalty="0",
            paid_storage="0",
            delivery_service="0",
            deduction="0",
            delivery_amount=1,
            raw_data="{}",
        ))
        await db_session.commit()

        def fail_fetch(*args, **kwargs):
            # sync вызывает через asyncio.to_thread — мок обязан быть sync-функцией
            raise RuntimeError("429 Too Many Requests")

        monkeypatch.setattr(
            "tools.wb_api.fetch_finance_report", fail_fetch,
        )

        from crm_app.sync import SyncJob, _stage_finance

        job = SyncJob(
            shop_id=str(shop.id),
            shop_uid=shop.shop_uid,
            marketplace="wb",
            user_id="user_20",
        )

        result = await _stage_finance(db_session, job, shop, None)

        # Стадия деградирует мягко: ok=True, skipped, complete=False
        assert result["ok"] is True
        assert result.get("skipped") is True
        assert result.get("complete") is False

        # Главное: старые строки не затёрты
        remaining = (
            (await db_session.execute(
                select(WbFinanceReport).where(
                    WbFinanceReport.shop_uid == shop.shop_uid,
                )
            ))
            .scalars()
            .all()
        )
        assert len(remaining) == 1
        assert remaining[0].for_pay == 850.0

    @pytest.mark.asyncio
    async def test_persist_finance_rows_never_deletes(self, db_session):
        """_persist_finance_rows — только upsert: DELETE строк в коде нет."""
        import inspect

        import crm_app.sync as sync_mod

        source = inspect.getsource(sync_mod._persist_finance_rows)
        assert ".delete(" not in source
        assert "DELETE FROM" not in source