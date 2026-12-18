"""Тесты аудита удержаний: GET /api/modules/finance-audit.

Проверяет пейволл (Free → 402), отсутствие WB-магазина (400), агрегаты KPI,
топ-5 товаров по штрафам, недельную динамику, маркер Data Quality
(is_estimated) и тенант-изоляцию.

Запуск:
  cd /root/mp-manager/operations && .venv/bin/python -m pytest tests/test_finance_audit.py -v
"""

from __future__ import annotations

import sys
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

OPS = Path(__file__).resolve().parent.parent
ROOT = OPS.parent
for _path in (str(ROOT), str(OPS)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from crm_app.app import app as fastapi_app
from crm_app.auth import create_access_token
from crm_app.db import (
    Shop,
    Subscription,
    User,
    WbFinanceReport,
    WbFinanceSyncState,
    create_db,
    get_engine,
    get_session_maker,
)
from crm_app.db_context import get_db
from crm_app.subscription import TIER_PRICES

# ── Тестовая БД ─────────────────────────────────────────────────────────────


class _Data:
    """Изолированная SQLite-БД для одного прогона тестов."""

    def __init__(self, db_path: str):
        self.db_path = db_path
        self.session_maker = None

    async def setup(self):
        await create_db(self.db_path)
        self.session_maker = get_session_maker(get_engine(self.db_path))

    async def cleanup(self):
        self.session_maker = None

    async def create_user(self, email: str | None = None) -> int:
        async with self.session_maker() as session:
            user = User(
                email=email or f"finaudit-{uuid.uuid4().hex[:8]}@example.com",
                password_hash="test_hash",
                trust_score=50,
            )
            session.add(user)
            await session.commit()
            await session.refresh(user)
            return user.id

    async def create_subscription(self, user_id: int, tier: str = "free") -> int:
        now = datetime.now(UTC)
        async with self.session_maker() as session:
            row = Subscription(
                user_id=user_id,
                tier=tier,
                started_at=now - timedelta(days=1),
                ends_at=now + timedelta(days=29),
                price=TIER_PRICES[tier],
                status="active",
            )
            session.add(row)
            await session.commit()
            await session.refresh(row)
            return row.id

    async def create_shop(self, user_id: int, shop_uid: str | None = None) -> Shop:
        uid = shop_uid or f"shop_{uuid.uuid4().hex[:8]}"
        async with self.session_maker() as session:
            shop = Shop(
                shop_uid=uid,
                user_id=f"user_{user_id}",
                marketplace="wb",
                shop_name="Тестовый магазин",
                status="active",
            )
            session.add(shop)
            await session.commit()
            await session.refresh(shop)
            return shop

    async def add_finance_row(self, shop: Shop, **kwargs) -> None:
        async with self.session_maker() as session:
            session.add(
                WbFinanceReport(
                    shop_uid=shop.shop_uid,
                    owner_id=shop.user_id,
                    marketplace="wb",
                    **kwargs,
                )
            )
            await session.commit()

    async def mark_period_complete(self, shop: Shop, date_from: str, date_to: str) -> None:
        async with self.session_maker() as session:
            session.add(
                WbFinanceSyncState(
                    shop_uid=shop.shop_uid,
                    owner_id=shop.user_id,
                    date_from=date_from,
                    date_to=date_to,
                    complete=True,
                )
            )
            await session.commit()


@pytest.fixture
async def data(tmp_path):
    db = _Data(str(tmp_path / "finance_audit.db"))
    await db.setup()
    yield db
    await db.cleanup()


@pytest.fixture
async def override_dependencies(data):
    """Подменяет get_db на тестовую БД (get_current_user остаётся настоящим)."""

    async def override_get_db():
        async with data.session_maker() as session:
            yield session

    fastapi_app.dependency_overrides[get_db] = override_get_db
    yield
    fastapi_app.dependency_overrides.clear()


@pytest.fixture
async def client(override_dependencies):
    transport = httpx.ASGITransport(app=fastapi_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


def _auth(user_id: int) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user_id)}"}


# ── Пейволл и авторизация ───────────────────────────────────────────────────


class TestFinanceAuditAccess:
    async def test_anonymous_returns_401(self, client):
        resp = await client.get("/api/modules/finance-audit")
        assert resp.status_code == 401

    async def test_free_returns_402(self, data, client):
        user_id = await data.create_user()
        await data.create_subscription(user_id, "free")
        resp = await client.get("/api/modules/finance-audit", headers=_auth(user_id))
        assert resp.status_code == 402

    async def test_no_wb_shop_returns_400(self, data, client):
        user_id = await data.create_user()
        await data.create_subscription(user_id, "basic")
        resp = await client.get("/api/modules/finance-audit", headers=_auth(user_id))
        assert resp.status_code == 400

    async def test_trailing_slash_works(self, data, client):
        user_id = await data.create_user()
        await data.create_subscription(user_id, "basic")
        await data.create_shop(user_id)
        resp = await client.get("/api/modules/finance-audit/", headers=_auth(user_id))
        assert resp.status_code == 200


# ── Агрегаты ────────────────────────────────────────────────────────────────


class TestFinanceAuditData:
    async def test_kpi_sums_and_top_and_weekly(self, data, client):
        user_id = await data.create_user()
        await data.create_subscription(user_id, "basic")
        shop = await data.create_shop(user_id)
        await data.mark_period_complete(shop, "2026-10-01", "2026-10-15")
        # Две строки штрафа по одному товару + хранение + удержание.
        await data.add_finance_row(
            shop, nm_id=111, rr_date="2026-10-05", penalty=300.0,
            paid_storage=50.0, deduction=10.0, sale_dt="2026-10-05",
        )
        await data.add_finance_row(
            shop, nm_id=111, rr_date="2026-10-07", penalty=100.0,
            paid_storage=0.0, deduction=0.0, sale_dt="2026-10-07",
        )
        await data.add_finance_row(
            shop, nm_id=222, rr_date="2026-10-12", penalty=500.0,
            paid_storage=25.0, deduction=5.0, sale_dt="2026-10-12",
        )

        resp = await client.get("/api/modules/finance-audit", headers=_auth(user_id))

        assert resp.status_code == 200
        body = resp.json()
        assert body["kpi"]["penalty_total"] == 900.0
        assert body["kpi"]["storage_total"] == 75.0
        assert body["kpi"]["deduction_total"] == 15.0
        assert body["kpi"]["ops_count"] == 3
        # Топ-5: nm 222 (500) впереди nm 111 (400).
        assert body["top_penalties"][0]["nm_id"] == "222"
        assert body["top_penalties"][1]["nm_id"] == "111"
        assert body["top_penalties"][1]["penalty_total"] == 400.0
        # Недели: 2026-10-05 и 2026-10-07 — одна неделя (пн 2026-10-05).
        assert len(body["weekly"]) == 2
        assert body["weekly"][0]["week"] == "2026-10-05"
        assert body["weekly"][0]["penalty"] == 400.0
        assert body["data_quality"]["is_estimated"] is False

    async def test_incomplete_period_is_estimated(self, data, client):
        user_id = await data.create_user()
        await data.create_subscription(user_id, "basic")
        shop = await data.create_shop(user_id)
        # Период помечен незавершённым → строки не учитываются вовсе.
        async with data.session_maker() as session:
            session.add(
                WbFinanceSyncState(
                    shop_uid=shop.shop_uid,
                    owner_id=shop.user_id,
                    date_from="2026-10-01",
                    date_to="2026-10-15",
                    complete=False,
                )
            )
            await session.commit()
        await data.add_finance_row(
            shop, nm_id=111, rr_date="2026-10-05", penalty=999.0,
            sale_dt="2026-10-05", date_from="2026-10-01", date_to="2026-10-15",
        )

        resp = await client.get("/api/modules/finance-audit", headers=_auth(user_id))

        assert resp.status_code == 200
        body = resp.json()
        assert body["kpi"]["penalty_total"] == 0.0
        assert body["data_quality"]["is_estimated"] is True
        assert body["data_quality"]["message"] == "Данные уточняются, ждем синхронизацию"

    async def test_no_rows_at_all_is_estimated(self, data, client):
        user_id = await data.create_user()
        await data.create_subscription(user_id, "basic")
        await data.create_shop(user_id)
        resp = await client.get("/api/modules/finance-audit", headers=_auth(user_id))
        assert resp.status_code == 200
        body = resp.json()
        assert body["kpi"]["penalty_total"] == 0.0
        assert body["top_penalties"] == []
        assert body["weekly"] == []
        assert body["data_quality"]["is_estimated"] is True

    async def test_tenant_isolation(self, data, client):
        """Строки чужого магазина не попадают в ответ."""
        owner_id = await data.create_user()
        await data.create_subscription(owner_id, "basic")
        other_id = await data.create_user()
        other_shop = await data.create_shop(other_id)
        await data.mark_period_complete(other_shop, "2026-10-01", "2026-10-15")
        await data.add_finance_row(
            other_shop, nm_id=333, rr_date="2026-10-05", penalty=777.0,
            sale_dt="2026-10-05",
        )

        my_shop = await data.create_shop(owner_id)
        await data.mark_period_complete(my_shop, "2026-10-01", "2026-10-15")
        await data.add_finance_row(
            my_shop, nm_id=111, rr_date="2026-10-05", penalty=100.0,
            sale_dt="2026-10-05",
        )

        resp = await client.get("/api/modules/finance-audit", headers=_auth(owner_id))

        assert resp.status_code == 200
        body = resp.json()
        assert body["kpi"]["penalty_total"] == 100.0
        assert [b["nm_id"] for b in body["top_penalties"]] == ["111"]
