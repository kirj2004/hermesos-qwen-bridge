"""Тесты sync pipeline: 5 стадий, status endpoint, auto-sync."""
from __future__ import annotations

import json
import sys
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import select

OPS = Path(__file__).resolve().parent.parent
ROOT = OPS.parent
for path in (str(ROOT), str(OPS)):
    if path not in sys.path:
        sys.path.insert(0, path)

from crm_app.db import Product, Shop, User, create_db, get_engine, get_session_maker
from crm_app.sync import (
    STAGES,
    SyncJob,
    _ensure_table,
    _persist_ozon_catalog,
    _persist_state,
    _persist_wb_catalog,
    _persist_yam_catalog,
    get_sync_status,
    run_sync,
)


class _SyncData:
    """Локальная тестовая БД для test_sync."""

    __test__ = False

    def __init__(self, db_path: str):
        self.db_path = db_path
        self.engine = None
        self.session_maker = None

    async def setup(self):
        await create_db(self.db_path)
        self.engine = get_engine(self.db_path)
        self.session_maker = get_session_maker(self.engine)

    async def cleanup(self):
        import contextlib
        try:
            if self.engine is not None:
                await self.engine.dispose()
        finally:
            with contextlib.suppress(OSError):
                import os
                os.remove(self.db_path)

    async def create_user(self, email: str | None = None) -> int:
        async with self.session_maker() as session:
            user = User(
                email=email or f"sync-{uuid.uuid4().hex[:8]}@example.com",
                password_hash="test_hash",
                trust_score=50,
            )
            session.add(user)
            await session.commit()
            await session.refresh(user)
            return user.id

    async def create_shop(
        self, user_id: int, marketplace: str = "wb", shop_uid: str | None = None
    ) -> str:
        shop_uid = shop_uid or f"shop_{uuid.uuid4().hex[:12]}"
        async with self.session_maker() as session:
            shop = Shop(
                shop_uid=shop_uid,
                user_id=f"user_{user_id}",
                marketplace=marketplace,
                shop_name="Test Shop",
                shop_ref=shop_uid,
                status="active",
                created_at=datetime.now(UTC),
                updated_at=datetime.now(UTC),
            )
            session.add(shop)
            await session.commit()
        return shop_uid


@pytest.fixture
async def sync_data(tmp_path):
    data = _SyncData(str(tmp_path / "sync.db"))
    await data.setup()
    yield data
    await data.cleanup()


# ── STAGES ──────────────────────────────────────────────────────────────────


class TestStages:
    def test_stages_count(self):
        """§14: 7 стадий в pipeline (последняя — finance)."""
        assert len(STAGES) == 7

    def test_stages_names(self):
        """§14: правильные имена стадий."""
        assert STAGES == [
            "token_check", "products", "orders", "analytics",
            "xray", "advert", "finance",
        ]

    def test_stage_weights_sum_to_100(self):
        """Веса стадий дают ровно 100% прогресса."""
        from crm_app.sync import STAGE_WEIGHTS

        assert sum(STAGE_WEIGHTS.values()) == 100

    def test_every_stage_has_handler(self):
        """У каждой стадии есть обработчик, иначе run_sync упадёт с KeyError."""
        import crm_app.sync as sync_mod

        for stage in STAGES:
            handler = getattr(sync_mod, f"_stage_{stage}", None)
            assert handler is not None, f"нет обработчика для стадии {stage}"

    def test_sync_job_defaults(self):
        """§14: SyncJob создаётся с правильными дефолтами."""
        job = SyncJob(
            shop_id="test",
            shop_uid="shop_test",
            marketplace="wb",
            user_id="user_1",
        )
        assert job.status == "idle"
        assert job.progress_pct == 0
        assert job.current_stage == ""
        assert job.error == ""


# ── run_sync (mock httpx) ───────────────────────────────────────────────────


class TestRunSync:
    async def test_sync_5_stages(self, sync_data, monkeypatch):
        """§14: run_sync выполняет 5 стадий, Shop.status='active'."""
        user_id = await sync_data.create_user()
        shop_uid = await sync_data.create_shop(user_id, "wb")

        # Мокаем все стадии
        call_log = []

        async def mock_stage(db, job, shop, ws_callback):
            call_log.append(job.current_stage)
            return {"ok": True, "count": 1}

        monkeypatch.setattr("crm_app.sync._stage_token_check", mock_stage)
        monkeypatch.setattr("crm_app.sync._stage_products", mock_stage)
        monkeypatch.setattr("crm_app.sync._stage_orders", mock_stage)
        monkeypatch.setattr("crm_app.sync._stage_analytics", mock_stage)
        monkeypatch.setattr("crm_app.sync._stage_xray", mock_stage)
        monkeypatch.setattr("crm_app.sync._stage_advert", mock_stage)
        monkeypatch.setattr("crm_app.sync._stage_finance", mock_stage)

        async with sync_data.session_maker() as session:
            job = await run_sync(shop_uid, session)

        assert job.status == "active"
        assert job.progress_pct == 100
        assert len(call_log) == 7
        assert call_log == STAGES

    async def test_sync_error_handling(self, sync_data, monkeypatch):
        """§14: ошибка в стадии → job.status='error'."""
        user_id = await sync_data.create_user()
        shop_uid = await sync_data.create_shop(user_id, "wb")

        async def mock_fail(db, job, shop, ws_callback):
            raise RuntimeError("API timeout")

        monkeypatch.setattr("crm_app.sync._stage_token_check", mock_fail)

        async with sync_data.session_maker() as session:
            with pytest.raises(RuntimeError, match="API timeout"):
                await run_sync(shop_uid, session)

    async def test_false_orders_stage_result_preserves_last_success(self, sync_data, monkeypatch):
        """ok=False without an exception must not replace the previous successful run."""
        user_id = await sync_data.create_user()
        shop_uid = await sync_data.create_shop(user_id, "ozon")

        _mock_all_stages(monkeypatch)
        async with sync_data.session_maker() as session:
            await run_sync(shop_uid, session)
        async with sync_data.session_maker() as session:
            first_job = await get_sync_status(shop_uid, session)
        first_success = first_job.to_dict()["last_success_at"]
        first_metadata = json.loads(first_job.metadata_json)
        first_orders_success = first_metadata["last_success"]["stages"]["orders"]["completed_at"]

        async def mock_stage_ok(db, job, shop, ws_callback):
            return {"ok": True, "count": 1}

        async def mock_orders_without_credentials(db, job, shop, ws_callback):
            return {"ok": False, "message": "Missing client_id or API key"}

        monkeypatch.setattr("crm_app.sync._stage_token_check", mock_stage_ok)
        monkeypatch.setattr("crm_app.sync._stage_products", mock_stage_ok)
        monkeypatch.setattr("crm_app.sync._stage_orders", mock_orders_without_credentials)

        async with sync_data.session_maker() as session:
            with pytest.raises(RuntimeError, match="orders"):
                await run_sync(shop_uid, session)
        async with sync_data.session_maker() as session:
            failed_job = await get_sync_status(shop_uid, session)

        payload = failed_job.to_dict()
        metadata = json.loads(failed_job.metadata_json)
        assert payload["status"] == "partial"
        assert payload["failed_stage"] == "orders"
        assert payload["completed_stages"] == ["token_check", "products"]
        assert payload["last_success_at"] == first_success
        assert metadata["last_success"]["stages"]["orders"]["completed_at"] == first_orders_success
        assert metadata["stages"]["orders"]["ok"] is False
        assert "completed_at" not in metadata["stages"]["orders"]

    async def test_sync_persists_state(self, sync_data, monkeypatch):
        """§14: состояние sync сохраняется в БД."""
        user_id = await sync_data.create_user()
        shop_uid = await sync_data.create_shop(user_id, "wb")

        async def mock_stage(db, job, shop, ws_callback):
            return {"ok": True}

        monkeypatch.setattr("crm_app.sync._stage_token_check", mock_stage)
        monkeypatch.setattr("crm_app.sync._stage_products", mock_stage)
        monkeypatch.setattr("crm_app.sync._stage_orders", mock_stage)
        monkeypatch.setattr("crm_app.sync._stage_analytics", mock_stage)
        monkeypatch.setattr("crm_app.sync._stage_xray", mock_stage)
        monkeypatch.setattr("crm_app.sync._stage_advert", mock_stage)
        monkeypatch.setattr("crm_app.sync._stage_finance", mock_stage)

        async with sync_data.session_maker() as session:
            await run_sync(shop_uid, session)

        async with sync_data.session_maker() as session:
            job = await get_sync_status(shop_uid, session)

        assert job is not None
        assert job.status == "active"
        assert job.progress_pct == 100


# ── Stuck "syncing" state (баг DevOps) ──────────────────────────────────────


def _mock_all_stages(monkeypatch):
    async def mock_stage(db, job, shop, ws_callback):
        return {"ok": True}

    for name in STAGES:
        monkeypatch.setattr(f"crm_app.sync._stage_{name}", mock_stage)


class TestStuckSyncingState:
    """Процесс умер посреди синка → в БД завис status='syncing', а finished_at
    от прошлого прогона остался РАНЬШЕ started_at (баг, найденный DevOps:
    status='syncing', finished_at 10:52 < started_at 13:38 — зависает навсегда).
    """

    async def _seed_stuck_state(self, sync_data, shop_uid, user_id):
        now = datetime.now(UTC)
        stuck = SyncJob(
            shop_id=str(shop_uid),
            shop_uid=shop_uid,
            marketplace="wb",
            user_id=str(user_id),
            status="syncing",
            started_at=now - timedelta(minutes=5),
            finished_at=now - timedelta(hours=2),  # раньше started_at
        )
        async with sync_data.session_maker() as session:
            await _ensure_table(session)
            await _persist_state(session, stuck)
        return stuck

    async def test_stuck_syncing_is_restarted(self, sync_data, monkeypatch):
        """Новый запуск синка перезаписывает зависшее состояние вместо
        вечного 'уже запущен' (started_at свежее 30 минут)."""
        user_id = await sync_data.create_user()
        shop_uid = await sync_data.create_shop(user_id, "wb")
        stuck = await self._seed_stuck_state(sync_data, shop_uid, user_id)

        _mock_all_stages(monkeypatch)

        async with sync_data.session_maker() as session:
            job = await run_sync(shop_uid, session)

        assert job.started_at > stuck.started_at
        assert job.finished_at is None or job.finished_at > job.started_at
        assert job.status == "active"

        # В БД тоже перезаписано: несогласованное состояние ушло.
        async with sync_data.session_maker() as session:
            persisted = await get_sync_status(shop_uid, session)
        assert persisted.status == "active"
        assert persisted.finished_at > persisted.started_at

    async def test_fresh_start_clears_stale_finished_at(self, sync_data, monkeypatch):
        """Старт нового синка сбрасывает finished_at — несогласованное
        состояние finished_at < started_at больше не появляется."""
        user_id = await sync_data.create_user()
        shop_uid = await sync_data.create_shop(user_id, "wb")

        now = datetime.now(UTC)
        previous = SyncJob(
            shop_id=str(shop_uid),
            shop_uid=shop_uid,
            marketplace="wb",
            user_id=str(user_id),
            status="active",
            started_at=now - timedelta(hours=3),
            finished_at=now - timedelta(hours=2),
        )
        async with sync_data.session_maker() as session:
            await _ensure_table(session)
            await _persist_state(session, previous)

        _mock_all_stages(monkeypatch)

        async with sync_data.session_maker() as session:
            job = await run_sync(shop_uid, session)

        assert job.started_at > previous.finished_at
        assert job.finished_at > job.started_at


# ── Status endpoint ─────────────────────────────────────────────────────────


class TestSyncStatus:
    async def test_sync_status_endpoint(self, sync_data):
        """§14: GET статус возвращает progress_pct."""
        user_id = await sync_data.create_user()
        shop_uid = await sync_data.create_shop(user_id, "wb")

        async with sync_data.session_maker() as session:
            job = await get_sync_status(shop_uid, session)

        # Магазин есть, но sync ещё не запускался
        assert job is None or job.status == "idle"

    async def test_sync_status_after_run(self, sync_data, monkeypatch):
        """§14: после run_sync статус='active', progress_pct=100."""
        user_id = await sync_data.create_user()
        shop_uid = await sync_data.create_shop(user_id, "wb")

        async def mock_stage(db, job, shop, ws_callback):
            return {"ok": True}

        monkeypatch.setattr("crm_app.sync._stage_token_check", mock_stage)
        monkeypatch.setattr("crm_app.sync._stage_products", mock_stage)
        monkeypatch.setattr("crm_app.sync._stage_orders", mock_stage)
        monkeypatch.setattr("crm_app.sync._stage_analytics", mock_stage)
        monkeypatch.setattr("crm_app.sync._stage_xray", mock_stage)
        monkeypatch.setattr("crm_app.sync._stage_advert", mock_stage)
        monkeypatch.setattr("crm_app.sync._stage_finance", mock_stage)

        async with sync_data.session_maker() as session:
            await run_sync(shop_uid, session)

        async with sync_data.session_maker() as session:
            job = await get_sync_status(shop_uid, session)

        assert job is not None
        assert job.status == "active"
        assert job.progress_pct == 100
        assert job.current_stage == "finance"


# ── vendor_code ─────────────────────────────────────────────────────────────


class TestVendorCode:
    """Передача vendor_code из ответа API в Product."""

    async def test_wb_sync_saves_vendor_code(self, sync_data):
        user_id = await sync_data.create_user()
        shop_uid = await sync_data.create_shop(user_id, "wb")

        async with sync_data.session_maker() as session:
            shop = await session.execute(
                select(Shop.id).where(Shop.shop_uid == shop_uid)
            )
            shop_id = shop.scalar_one_or_none()

        cards = [
            {
                "nmID": 123456,
                "vendorCode": "ABC-123",
                "title": "Тестовый товар WB",
                "brand": "TestBrand",
                "subjectName": "Тестовая категория",
            }
        ]
        prices = {123456: {"price": Decimal("100")}}

        async with sync_data.session_maker() as session:
            await _persist_wb_catalog(session, shop_id or 0, cards, prices)
            await session.commit()

        async with sync_data.session_maker() as session:
            result = await session.execute(
                select(Product).where(Product.external_id == "123456")
            )
            product = result.scalars().first()

        assert product is not None
        assert product.vendor_code == "ABC-123"

    async def test_ozon_sync_saves_vendor_code(self, sync_data):
        user_id = await sync_data.create_user()
        shop_uid = await sync_data.create_shop(user_id, "ozon")

        async with sync_data.session_maker() as session:
            shop = await session.execute(
                select(Shop.id).where(Shop.shop_uid == shop_uid)
            )
            shop_id = shop.scalar_one_or_none()

        from crm_app.xray_ozon import OzonCard

        cards = [
            OzonCard(
                product_id=999001,
                offer_id="OZ-ART-001",
                name="Тестовый товар Ozon",
                price=Decimal("200"),
            )
        ]

        async with sync_data.session_maker() as session:
            await _persist_ozon_catalog(session, shop_id or 0, cards)
            await session.commit()

        async with sync_data.session_maker() as session:
            result = await session.execute(
                select(Product).where(Product.external_id == "999001")
            )
            product = result.scalars().first()

        assert product is not None
        assert product.vendor_code == "OZ-ART-001"

    async def test_yam_sync_saves_vendor_code(self, sync_data):
        user_id = await sync_data.create_user()
        shop_uid = await sync_data.create_shop(user_id, "yam")

        async with sync_data.session_maker() as session:
            shop = await session.execute(
                select(Shop.id).where(Shop.shop_uid == shop_uid)
            )
            shop_id = shop.scalar_one_or_none()

        from crm_app.xray_yam import YamCard

        cards = [
            YamCard(
                offer_id="YM-SKU-001",
                name="Тестовый товар ЯМ",
                price=Decimal("300"),
            )
        ]

        async with sync_data.session_maker() as session:
            await _persist_yam_catalog(session, shop_id or 0, cards)
            await session.commit()

        async with sync_data.session_maker() as session:
            result = await session.execute(
                select(Product).where(Product.external_id == "YM-SKU-001")
            )
            product = result.scalars().first()

        assert product is not None
        assert product.vendor_code == "YM-SKU-001"