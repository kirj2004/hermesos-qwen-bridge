"""Acceptance contracts for the seller-facing business summary."""
from __future__ import annotations

import asyncio
import hashlib
import json
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from crm_app import sync as sync_mod
from crm_app.api.dashboard import (
    GLOBAL_SYNC_LEASE_SEC,
    _finish_global_sync_run,
    _get_session,
    _successful_stage_metadata,
)
from crm_app.api.dashboard import router as dashboard_router
from crm_app.auth import create_access_token
from crm_app.db import (
    GlobalSyncRun,
    MarketplaceOrder,
    Shop,
    User,
    WbFinanceReport,
    WbFinanceSyncState,
    create_db,
    get_engine,
    get_session_maker,
)
from crm_app.sync import SyncJob


def _password_hash() -> str:
    return hashlib.sha256(b"brainpost_portal_salt-summary-test123").hexdigest()


@asynccontextmanager
async def _summary_session(db_path: str):
    """Dispose each SQLite async engine before its creating event loop closes."""
    engine = get_engine(db_path)
    try:
        maker = get_session_maker(engine)
        async with maker() as session:
            yield session
    finally:
        await engine.dispose()


@pytest.fixture
def summary_client(tmp_path):
    db_path = str(tmp_path / "business_summary.db")
    asyncio.run(create_db(db_path))

    async def override_session():
        async with _summary_session(db_path) as session:
            yield session

    # This acceptance app exercises the summary route, not FastAPI's optional
    # OpenTelemetry middleware. Keep unrelated telemetry out of the test path.
    app = FastAPI(
        telemetry={
            "tracing": False,
            "metrics": False,
            "logs": False,
            "operation_spans": False,
        }
    )
    app.include_router(dashboard_router, prefix="/api/dashboard")
    app.dependency_overrides[_get_session] = override_session
    with TestClient(app) as client:
        client.db_path = db_path
        yield client
    app.dependency_overrides.clear()


async def _seed_user(db_path: str, email: str) -> int:
    async with _summary_session(db_path) as session:
        user = User(email=email, password_hash=_password_hash())
        session.add(user)
        await session.commit()
        await session.refresh(user)
        return user.id


async def _seed_shop(db_path: str, user_id: int, marketplace: str, shop_uid: str) -> Shop:
    async with _summary_session(db_path) as session:
        shop = Shop(
            shop_uid=shop_uid,
            user_id=f"user_{user_id}",
            marketplace=marketplace,
            shop_name=f"{marketplace.upper()} test shop",
            status="active",
        )
        session.add(shop)
        await session.commit()
        await session.refresh(shop)
        return shop


async def _seed_wb_finance(
    db_path: str,
    *,
    owner_id: int,
    shop_uid: str,
    start: date,
    end: date,
    updated_at: datetime,
    rows: list[dict],
) -> None:
    owner_key = f"user_{owner_id}"
    async with _summary_session(db_path) as session:
        session.add(
            WbFinanceSyncState(
                shop_uid=shop_uid,
                owner_id=owner_key,
                date_from=start.isoformat(),
                date_to=end.isoformat(),
                cursor_rrd_id=100,
                complete=True,
                updated_at=updated_at,
            )
        )
        for row in rows:
            session.add(
                WbFinanceReport(
                    shop_uid=shop_uid,
                    owner_id=owner_key,
                    marketplace="wb",
                    report_id=uuid.uuid4().int % 10**9,
                    rrd_id=uuid.uuid4().int % 10**9,
                    date_from=start.isoformat(),
                    date_to=end.isoformat(),
                    period="weekly",
                    updated_at=updated_at,
                    **row,
                )
            )
        await session.commit()


def _request_summary(client: TestClient, token: str, days: int = 7) -> dict:
    response = client.get(
        f"/api/dashboard/business-summary?period_days={days}&access_token={token}"
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_global_sync_status_returns_persisted_completion_after_process_task_is_gone(
    summary_client: TestClient,
):
    db_path = summary_client.db_path

    async def setup() -> tuple[int, int, str, str]:
        user_id = await _seed_user(db_path, "summary-sync-status@example.test")
        other_user_id = await _seed_user(
            db_path, "summary-sync-status-other@example.test"
        )
        run_id = str(uuid.uuid4())
        async with _summary_session(db_path) as session:
            session.add(
                GlobalSyncRun(
                    id=run_id,
                    user_id=user_id,
                    status="syncing",
                    shops_count=2,
                    failed_shop_count=0,
                    started_at=datetime.now(UTC),
                    heartbeat_at=datetime.now(UTC),
                )
            )
            await session.commit()
            engine = get_engine(db_path)
            try:
                await _finish_global_sync_run(
                    get_session_maker(engine),
                    run_id,
                    result_status="complete",
                    failed_shop_count=0,
                )
            finally:
                await engine.dispose()
        return (
            user_id,
            other_user_id,
            run_id,
            create_access_token(user_id),
        )

    _, other_user_id, run_id, token = asyncio.run(setup())
    completed = summary_client.get(
        f"/api/dashboard/sync/global/status?access_token={token}"
    )

    assert completed.status_code == 200
    assert completed.json() == {
        "status": "complete",
        "run_id": run_id,
        "shops_count": 2,
        "failed_shop_count": 0,
    }

    other_token = create_access_token(other_user_id)
    hidden = summary_client.get(
        f"/api/dashboard/sync/global/status?access_token={other_token}"
    )
    assert hidden.status_code == 200
    assert hidden.json() == {"status": "idle"}


def test_global_sync_post_returns_existing_active_run_without_starting_duplicate(
    summary_client: TestClient,
):
    db_path = summary_client.db_path

    async def setup() -> str:
        user_id = await _seed_user(db_path, "summary-sync-duplicate@example.test")
        await _seed_shop(db_path, user_id, "wb", "summary_sync_duplicate_wb")
        run_id = str(uuid.uuid4())
        async with _summary_session(db_path) as session:
            session.add(
                GlobalSyncRun(
                    id=run_id,
                    user_id=user_id,
                    status="syncing",
                    shops_count=1,
                    failed_shop_count=0,
                    started_at=datetime.now(UTC),
                    heartbeat_at=datetime.now(UTC),
                )
            )
            await session.commit()
        return user_id, run_id

    user_id, run_id = asyncio.run(setup())
    token = create_access_token(user_id)
    response = summary_client.post(
        f"/api/dashboard/sync/global?access_token={token}"
    )

    assert response.status_code == 200
    assert response.json()["status"] == "syncing"
    assert response.json()["run_id"] == run_id

    async def concurrent_active_insert_is_rejected() -> None:
        async with _summary_session(db_path) as session:
            session.add(
                GlobalSyncRun(
                    id=str(uuid.uuid4()),
                    user_id=user_id,
                    status="syncing",
                    shops_count=1,
                    failed_shop_count=0,
                    started_at=datetime.now(UTC),
                    heartbeat_at=datetime.now(UTC),
                )
            )
            with pytest.raises(IntegrityError):
                await session.commit()
            await session.rollback()

    asyncio.run(concurrent_active_insert_is_rejected())

    async def count_runs() -> int:
        async with _summary_session(db_path) as session:
            return await session.scalar(
                select(func.count()).select_from(GlobalSyncRun)
            )

    assert asyncio.run(count_runs()) == 1


def test_global_sync_lost_process_becomes_interrupted_without_server_details(
    summary_client: TestClient,
):
    db_path = summary_client.db_path
    stale_heartbeat = datetime.now(UTC) - timedelta(seconds=GLOBAL_SYNC_LEASE_SEC + 5)

    async def setup() -> tuple[int, str]:
        user_id = await _seed_user(db_path, "summary-sync-interrupted@example.test")
        run_id = str(uuid.uuid4())
        async with _summary_session(db_path) as session:
            session.add(
                GlobalSyncRun(
                    id=run_id,
                    user_id=user_id,
                    status="syncing",
                    shops_count=1,
                    failed_shop_count=0,
                    started_at=stale_heartbeat - timedelta(minutes=1),
                    heartbeat_at=stale_heartbeat,
                )
            )
            await session.commit()
        return user_id, run_id

    user_id, run_id = asyncio.run(setup())
    token = create_access_token(user_id)
    response = summary_client.get(
        f"/api/dashboard/sync/global/status?access_token={token}"
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload == {
        "status": "interrupted",
        "run_id": run_id,
        "shops_count": 1,
        "failed_shop_count": 0,
    }
    assert "detail" not in payload
    assert "error" not in payload
    assert "traceback" not in payload

    async def saved_status() -> str:
        async with _summary_session(db_path) as session:
            run = await session.get(GlobalSyncRun, run_id)
            assert run is not None
            return run.status

    assert asyncio.run(saved_status()) == "interrupted"


def _today_window(days: int = 7) -> tuple[date, date]:
    end = datetime.now(UTC).date()
    return end - timedelta(days=days - 1), end


def test_invalid_current_stage_timestamp_falls_back_to_last_success():
    previous = {
        "ok": True,
        "completed_at": "2026-12-02T10:00:00+00:00",
    }

    stage = _successful_stage_metadata(
        {
            "metadata": {
                "stages": {"orders": {"ok": True, "completed_at": "invalid"}},
                "last_success": {"stages": {"orders": previous}},
            },
        },
        "orders",
    )

    assert stage == previous


def test_wb_summary_without_finance_source_keeps_values_and_classification_unknown(
    summary_client: TestClient,
):
    db_path = summary_client.db_path

    async def setup() -> str:
        user_id = await _seed_user(db_path, "summary-no-finance@example.test")
        await _seed_shop(db_path, user_id, "wb", "summary_no_finance_wb")
        return create_access_token(user_id)

    token = asyncio.run(setup())
    metrics = _request_summary(summary_client, token)["marketplaces"][0]["metrics"]

    for metric_name in ("sales", "returns", "marketplace_payable", "cash_receipts", "deductions"):
        assert metrics[metric_name]["amount"] is None
        assert metrics[metric_name]["availability"] == "missing"
        assert metrics[metric_name]["classification"] == "unknown"
        assert metrics[metric_name]["source"] is None


def test_wb_finance_failure_sets_shop_error_and_preserves_last_success(
    summary_client: TestClient,
):
    db_path = summary_client.db_path
    start, end = _today_window()
    last_success = datetime.now(UTC).replace(microsecond=0) - timedelta(hours=36)
    failed_attempt = datetime.now(UTC).replace(microsecond=0)

    async def setup() -> str:
        owner_id = await _seed_user(db_path, "summary-wb-finance-failed@example.test")
        shop = await _seed_shop(db_path, owner_id, "wb", "summary_wb_finance_failed")
        await _seed_wb_finance(
            db_path,
            owner_id=owner_id,
            shop_uid=shop.shop_uid,
            start=start,
            end=end,
            updated_at=last_success,
            rows=[
                {
                    "doc_type_name": "Продажа",
                    "rr_date": end.isoformat(),
                    "sale_dt": end.isoformat(),
                    "retail_amount": 1200.0,
                    "quantity": 2.0,
                    "return_amount": 0.0,
                    "for_pay": 850.0,
                    "deduction": 20.0,
                },
                {
                    "doc_type_name": "Возврат",
                    "rr_date": end.isoformat(),
                    "sale_dt": end.isoformat(),
                    "retail_amount": 300.0,
                    "quantity": 1.0,
                    "return_amount": 1.0,
                    "for_pay": -250.0,
                    "deduction": 5.0,
                },
            ],
        )
        async with _summary_session(db_path) as session:
            session.add(
                WbFinanceSyncState(
                    shop_uid=shop.shop_uid,
                    owner_id=f"user_{owner_id}",
                    date_from=(end - timedelta(days=1)).isoformat(),
                    date_to=end.isoformat(),
                    cursor_rrd_id=100,
                    complete=False,
                    error="429 DO_NOT_EXPOSE_UPSTREAM_ERROR",
                    updated_at=failed_attempt,
                )
            )
            await session.commit()
        return create_access_token(owner_id)

    token = asyncio.run(setup())
    summary = _request_summary(summary_client, token)
    shop_summary = summary["marketplaces"][0]
    metrics = shop_summary["metrics"]

    assert shop_summary["sync_has_error"] is True
    sales = metrics["sales"]
    assert sales["amount"] == 1200.0
    assert sales["freshness"] == "delayed"
    assert sales["updated_at"].startswith(last_success.isoformat())
    assert "Последняя попытка обновления WB завершилась ошибкой" in sales["note"]
    for metric_name, expected_amount, expected_quantity in (
        ("returns", None, 1),
        ("marketplace_payable", 850.0, None),
        ("deductions", 25.0, None),
    ):
        metric = metrics[metric_name]
        assert metric["amount"] == expected_amount
        assert metric["quantity"] == expected_quantity
        assert metric["freshness"] == "delayed"
        assert metric["updated_at"].startswith(last_success.isoformat())
        assert "Последняя попытка обновления WB завершилась ошибкой" in metric["note"]
    assert metrics["cash_receipts"]["amount"] is None
    assert metrics["cash_receipts"]["availability"] == "missing"
    assert metrics["cash_receipts"]["source"] is None
    assert "DO_NOT_EXPOSE_UPSTREAM_ERROR" not in json.dumps(summary, ensure_ascii=False)


def test_wb_summary_preserves_source_meaning_and_does_not_claim_bank_settlement(
    summary_client: TestClient,
):
    db_path = summary_client.db_path
    start, end = _today_window()
    now = datetime.now(UTC).replace(microsecond=0)

    async def setup() -> str:
        user_id = await _seed_user(db_path, "summary-wb@example.test")
        shop = await _seed_shop(db_path, user_id, "wb", "summary_wb_shop")
        await _seed_wb_finance(
            db_path,
            owner_id=user_id,
            shop_uid=shop.shop_uid,
            start=start,
            end=end,
            updated_at=now,
            rows=[
                {
                    "doc_type_name": "Продажа",
                    "rr_date": end.isoformat(),
                    "sale_dt": end.isoformat(),
                    "retail_amount": 1200.0,
                    "quantity": 2.0,
                    "return_amount": 0.0,
                    "for_pay": 700.0,
                    "deduction": 30.0,
                },
                {
                    "doc_type_name": "Возврат",
                    "rr_date": end.isoformat(),
                    "sale_dt": end.isoformat(),
                    "retail_amount": 400.0,
                    "quantity": 1.0,
                    "return_amount": 1.0,
                    "for_pay": -350.0,
                    "deduction": 0.0,
                },
            ],
        )
        return create_access_token(user_id)

    token = asyncio.run(setup())
    summary = _request_summary(summary_client, token)

    assert summary["period"] == {"days": 7, "from": start.isoformat(), "to": end.isoformat()}
    assert len(summary["marketplaces"]) == 1
    metrics = summary["marketplaces"][0]["metrics"]
    assert metrics["sales"]["amount"] == 1200.0
    assert metrics["sales"]["quantity"] == 2
    assert metrics["returns"]["amount"] is None
    assert metrics["returns"]["quantity"] == 1
    assert metrics["marketplace_payable"]["amount"] == 700.0
    assert "банк" in metrics["marketplace_payable"]["note"].lower()
    assert metrics["cash_receipts"]["amount"] is None
    assert metrics["cash_receipts"]["availability"] == "missing"
    assert metrics["deductions"]["amount"] == 30.0
    assert metrics["sales"]["updated_at"].startswith(now.isoformat())


def test_summary_includes_each_owner_marketplace_and_keeps_unknown_money_unknown(
    summary_client: TestClient,
):
    db_path = summary_client.db_path

    async def setup() -> str:
        owner_id = await _seed_user(db_path, "summary-owner@example.test")
        other_id = await _seed_user(db_path, "summary-other@example.test")
        await _seed_shop(db_path, owner_id, "wb", "summary_owner_wb")
        ozon = await _seed_shop(db_path, owner_id, "ozon", "summary_owner_ozon")
        await _seed_shop(db_path, owner_id, "yam", "summary_owner_yam")
        await _seed_shop(db_path, other_id, "ozon", "summary_other_ozon")
        async with _summary_session(db_path) as session:
            session.add(
                MarketplaceOrder(
                    shop_uid=ozon.shop_uid,
                    marketplace="ozon",
                    order_id="ozon-order-1",
                    price=900.0,
                    seller_price_basis=None,
                    quantity=2,
                    record_type="order",
                    order_date=datetime.now(UTC),
                )
            )
            session.add(
                MarketplaceOrder(
                    shop_uid="summary_other_ozon",
                    marketplace="ozon",
                    order_id="other-order-1",
                    price=9999.0,
                    quantity=1,
                    record_type="sale",
                    order_date=datetime.now(UTC),
                )
            )
            await session.commit()
        return create_access_token(owner_id)

    token = asyncio.run(setup())
    summary = _request_summary(summary_client, token)

    assert [item["marketplace"] for item in summary["marketplaces"]] == ["wb", "ozon", "yam"]
    assert {item["shop_uid"] for item in summary["marketplaces"]} == {
        "summary_owner_wb",
        "summary_owner_ozon",
        "summary_owner_yam",
    }
    ozon = summary["marketplaces"][1]["metrics"]
    assert ozon["sales"]["quantity"] is None
    assert ozon["sales"]["amount"] is None
    assert ozon["sales"]["availability"] == "missing"
    assert ozon["sales"]["classification"] == "unknown"
    assert ozon["sales"]["updated_at"] is None
    assert ozon["sales"]["freshness"] == "unknown"
    assert ozon["returns"]["availability"] == "missing"
    assert ozon["cash_receipts"]["availability"] == "missing"
    assert ozon["deductions"]["availability"] == "missing"


def test_non_wb_order_records_are_not_reported_as_confirmed_sales(
    summary_client: TestClient,
):
    db_path = summary_client.db_path
    now = datetime.now(UTC).replace(microsecond=0)
    delayed_sync = now - timedelta(hours=36)

    async def setup() -> str:
        owner_id = await _seed_user(db_path, "summary-orders-only@example.test")
        shops = {
            "ozon": await _seed_shop(db_path, owner_id, "ozon", "summary_orders_ozon"),
            "yam": await _seed_shop(db_path, owner_id, "yam", "summary_orders_yam"),
        }
        async with _summary_session(db_path) as session:
            await session.execute(text(
                """
                CREATE TABLE IF NOT EXISTS sync_state (
                    shop_uid TEXT PRIMARY KEY,
                    marketplace TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    current_stage TEXT DEFAULT '',
                    progress_pct INTEGER DEFAULT 0,
                    status TEXT DEFAULT 'idle',
                    error TEXT DEFAULT '',
                    started_at TEXT,
                    finished_at TEXT,
                    metadata_json TEXT DEFAULT '{}'
                )
                """
            ))
            for marketplace, shop in shops.items():
                if marketplace == "ozon":
                    orders_stage = {
                        "ok": True,
                        "count": 1,
                        "completed_at": now.isoformat(),
                    }
                    metadata = {
                        "stages": {"orders": orders_stage},
                        "last_success": {
                            "finished_at": now.isoformat(),
                            "stages": {"orders": orders_stage},
                        },
                    }
                    status = "active"
                    current_stage = "finance"
                    sync_error = ""
                else:
                    prior_orders_stage = {
                        "ok": True,
                        "count": 1,
                        "completed_at": delayed_sync.isoformat(),
                    }
                    metadata = {
                        "stages": {"orders": {"ok": False, "message": "timeout"}},
                        "last_success": {
                            "finished_at": delayed_sync.isoformat(),
                            "stages": {"orders": prior_orders_stage},
                        },
                        "failed_stage": "orders",
                    }
                    status = "partial"
                    current_stage = "orders"
                    sync_error = "orders stage timed out"
                await session.execute(text(
                    """
                    INSERT INTO sync_state (
                        shop_uid, marketplace, user_id, status, current_stage, error, metadata_json
                    ) VALUES (:shop_uid, :marketplace, :user_id, :status, :current_stage, :error, :metadata_json)
                    """
                ), {
                    "shop_uid": shop.shop_uid,
                    "marketplace": marketplace,
                    "user_id": shop.user_id,
                    "status": status,
                    "current_stage": current_stage,
                    "error": sync_error,
                    "metadata_json": json.dumps(metadata),
                })
                session.add(
                    MarketplaceOrder(
                        shop_uid=shop.shop_uid,
                        marketplace=marketplace,
                        order_id=f"{marketplace}-order-1",
                        price=900.0,
                        seller_price_basis=None,
                        quantity=2,
                        record_type="order",
                        order_date=now,
                    )
                )
            await session.commit()
        return create_access_token(owner_id)

    token = asyncio.run(setup())
    summary = _request_summary(summary_client, token)

    for marketplace in ("ozon", "yam"):
        metrics = next(
            item["metrics"] for item in summary["marketplaces"]
            if item["marketplace"] == marketplace
        )
        sales = metrics["sales"]
        assert sales["amount"] is None
        assert sales["quantity"] is None
        assert sales["availability"] == "missing", "order rows do not confirm completed sales"
        assert sales["classification"] == "unknown"
        assert sales["source"] == "marketplace_orders", "the metric must identify the available but insufficient source"
        expected_sync = now if marketplace == "ozon" else delayed_sync
        assert sales["updated_at"].startswith(expected_sync.isoformat())
        assert sales["data_through"] is None, "latest event date is not a coverage watermark"
        assert "заказ" in sales["note"].lower()
        assert "продаж" in sales["note"].lower()
        if marketplace == "yam":
            assert sales["freshness"] == "delayed"
            assert "завершилась ошибкой" in sales["note"].lower()
        else:
            assert sales["freshness"] == "fresh"
        shop = next(item for item in summary["marketplaces"] if item["marketplace"] == marketplace)
        assert shop["last_sync_at"].startswith(expected_sync.isoformat())
        assert shop["sync_has_error"] is (marketplace == "yam")


@pytest.mark.parametrize("marketplace", ["ozon", "yam"])
def test_orders_adapter_to_dashboard_keeps_business_metrics_unknown(
    summary_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    marketplace: str,
):
    """Real adapter + sync stage + DB + summary route, using synthetic HTTP pages only."""
    db_path = summary_client.db_path
    completed_at = datetime.now(UTC).replace(microsecond=0)
    order_id = f"synthetic-{marketplace}-order"

    class FakeOzonClient:
        def __init__(self, client_id: str, api_key: str):
            assert client_id == "synthetic-client-id"
            assert api_key == "synthetic-read-key"

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return None

        async def post(self, path, body=None, cache=False):
            assert path == "/v4/posting/fbs/list"
            return {
                "postings": [{
                    "posting_number": order_id,
                    "status": "delivered",
                    "in_process_at": completed_at.isoformat(),
                    "products": [{"price": "125.00", "quantity": 2}],
                }],
                "has_next": False,
                "cursor": "",
            }

    class FakeYamClient:
        def __init__(self, api_key: str):
            assert api_key == "synthetic-read-key"

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return None

        async def post(self, path, body=None, params=None, cache=False):
            assert path == "/v1/businesses/777/orders"
            return {"orders": [{
                "orderId": order_id,
                "status": "DELIVERED",
                "creationDate": completed_at.isoformat(),
                "programType": "FBY",
                "items": [{"count": 2, "prices": {"payment": {"value": 125}}}],
            }], "paging": {}}

    access = (
        {"client_id": "synthetic-client-id"}
        if marketplace == "ozon"
        else {"business_id": 777, "campaign_ids": ["555"]}
    )
    monkeypatch.setattr(sync_mod, "shop_access_data", lambda shop: shop.access)
    monkeypatch.setattr(
        "crm_app.portal_onboarding.resolve_marketplace_secret",
        lambda mp, data: "synthetic-read-key",
    )
    monkeypatch.setattr("tools.ozon_http_client.OzonHttpClient", FakeOzonClient)
    monkeypatch.setattr("tools.yam_http_client.YamHttpClient", FakeYamClient)

    async def setup() -> tuple[int, str]:
        owner_id = await _seed_user(db_path, f"summary-stage-{marketplace}@example.test")
        shop = await _seed_shop(
            db_path,
            owner_id,
            marketplace,
            f"summary-stage-{marketplace}",
        )
        job = SyncJob(
            shop_id=str(shop.id),
            shop_uid=shop.shop_uid,
            marketplace=marketplace,
            user_id=f"user_{owner_id}",
            current_stage="orders",
            status="active",
        )
        async with _summary_session(db_path) as session:
            await sync_mod._ensure_table(session)
            result = await sync_mod._stage_orders(
                session, job, SimpleNamespace(access=access), None
            )
            assert result == {"ok": True, "count": 1, "saved": 1}
            stage_results = {
                "orders": {**result, "complete": True, "completed_at": completed_at.isoformat()}
            }
            stage_metadata = sync_mod._stage_metadata(stage_results)
            job.finished_at = completed_at
            job.metadata_json = json.dumps({
                "stages": stage_metadata,
                "last_success": {
                    "finished_at": completed_at.isoformat(),
                    "stages": stage_metadata,
                },
            })
            await sync_mod._persist_state(session, job)
        return create_access_token(owner_id)

    token = asyncio.run(setup())
    summary = _request_summary(summary_client, token)
    item = next(
        row for row in summary["marketplaces"] if row["marketplace"] == marketplace
    )
    metrics = item["metrics"]

    assert item["shop_uid"] == f"summary-stage-{marketplace}"
    assert item["last_sync_at"].startswith(completed_at.isoformat())
    assert item["sync_has_error"] is False
    sales = metrics["sales"]
    assert sales["amount"] is None
    assert sales["quantity"] is None
    assert sales["availability"] == "missing"
    assert sales["classification"] == "unknown"
    assert sales["updated_at"].startswith(completed_at.isoformat())
    assert sales["freshness"] == "fresh"
    for metric_name in ("returns", "marketplace_payable", "cash_receipts", "deductions"):
        assert metrics[metric_name]["availability"] == "missing"
        assert metrics[metric_name]["amount"] is None
    assert order_id not in json.dumps(summary)


def test_empty_complete_wb_period_is_zero_but_unconnected_receipts_are_missing(
    summary_client: TestClient,
):
    db_path = summary_client.db_path
    start, end = _today_window()
    now = datetime.now(UTC).replace(microsecond=0)

    async def setup() -> str:
        user_id = await _seed_user(db_path, "summary-empty@example.test")
        shop = await _seed_shop(db_path, user_id, "wb", "summary_empty_wb")
        await _seed_wb_finance(
            db_path,
            owner_id=user_id,
            shop_uid=shop.shop_uid,
            start=start,
            end=end,
            updated_at=now,
            rows=[],
        )
        return create_access_token(user_id)

    token = asyncio.run(setup())
    metrics = _request_summary(summary_client, token)["marketplaces"][0]["metrics"]

    assert metrics["sales"]["amount"] == 0.0
    assert metrics["sales"]["availability"] == "available"
    assert metrics["cash_receipts"]["amount"] is None
    assert metrics["cash_receipts"]["availability"] == "missing"


def test_unclassified_return_indicator_does_not_become_zero_or_a_confirmed_return_count(
    summary_client: TestClient,
):
    db_path = summary_client.db_path
    start, end = _today_window()
    now = datetime.now(UTC).replace(microsecond=0)

    async def setup() -> str:
        user_id = await _seed_user(db_path, "summary-ambiguous-return@example.test")
        shop = await _seed_shop(db_path, user_id, "wb", "summary_ambiguous_return_wb")
        await _seed_wb_finance(
            db_path,
            owner_id=user_id,
            shop_uid=shop.shop_uid,
            start=start,
            end=end,
            updated_at=now,
            rows=[
                {
                    "doc_type_name": "",
                    "seller_oper_name": "Доставка",
                    "rr_date": end.isoformat(),
                    "sale_dt": end.isoformat(),
                    "quantity": 0,
                    "return_amount": 1,
                    "for_pay": None,
                }
            ],
        )
        return create_access_token(user_id)

    token = asyncio.run(setup())
    returns = _request_summary(summary_client, token)["marketplaces"][0]["metrics"]["returns"]

    assert returns["amount"] is None
    assert returns["quantity"] is None
    assert returns["availability"] == "partial"
    assert returns["classification"] == "unknown"
    assert "тип" in returns["note"].lower()

def test_stale_source_is_marked_delayed_without_rewriting_its_update_time(
    summary_client: TestClient,
):
    db_path = summary_client.db_path
    start, end = _today_window()
    updated_at = (datetime.now(UTC) - timedelta(hours=36)).replace(microsecond=0)

    async def setup() -> str:
        user_id = await _seed_user(db_path, "summary-stale@example.test")
        shop = await _seed_shop(db_path, user_id, "wb", "summary_stale_wb")
        await _seed_wb_finance(
            db_path,
            owner_id=user_id,
            shop_uid=shop.shop_uid,
            start=start,
            end=end,
            updated_at=updated_at,
            rows=[
                {
                    "doc_type_name": "Продажа",
                    "rr_date": end.isoformat(),
                    "sale_dt": end.isoformat(),
                    "retail_amount": 500.0,
                    "quantity": 1.0,
                    "return_amount": 0.0,
                    "for_pay": 300.0,
                    "deduction": 0.0,
                }
            ],
        )
        return create_access_token(user_id)

    token = asyncio.run(setup())
    sales = _request_summary(summary_client, token)["marketplaces"][0]["metrics"]["sales"]

    assert sales["availability"] == "available"
    assert sales["freshness"] == "delayed"
    assert sales["updated_at"].startswith(updated_at.isoformat())


def test_fresh_sync_with_old_complete_source_watermark_is_marked_delayed(
    summary_client: TestClient,
):
    db_path = summary_client.db_path
    requested_start, requested_end = _today_window(30)
    source_end = requested_end - timedelta(days=10)
    updated_at = datetime.now(UTC).replace(microsecond=0)

    async def setup() -> str:
        user_id = await _seed_user(db_path, "summary-old-watermark@example.test")
        shop = await _seed_shop(db_path, user_id, "wb", "summary_old_watermark_wb")
        await _seed_wb_finance(
            db_path,
            owner_id=user_id,
            shop_uid=shop.shop_uid,
            start=requested_start,
            end=source_end,
            updated_at=updated_at,
            rows=[
                {
                    "doc_type_name": "Продажа",
                    "rr_date": source_end.isoformat(),
                    "sale_dt": source_end.isoformat(),
                    "retail_amount": 500.0,
                    "quantity": 1.0,
                    "return_amount": 0.0,
                    "for_pay": 300.0,
                    "deduction": 0.0,
                }
            ],
        )
        return create_access_token(user_id)

    token = asyncio.run(setup())
    sales = _request_summary(summary_client, token, days=30)["marketplaces"][0]["metrics"]["sales"]

    assert sales["availability"] == "partial"
    assert sales["updated_at"].startswith(updated_at.isoformat())
    assert sales["data_through"] == source_end.isoformat()
    assert sales["freshness"] == "delayed"


def test_fresh_complete_wb_report_ending_yesterday_is_not_flagged_delayed(
    summary_client: TestClient,
):
    db_path = summary_client.db_path
    requested_start, requested_end = _today_window(30)
    source_end = requested_end - timedelta(days=1)
    updated_at = datetime.now(UTC).replace(microsecond=0)

    async def setup() -> str:
        user_id = await _seed_user(db_path, "summary-yesterday-watermark@example.test")
        shop = await _seed_shop(db_path, user_id, "wb", "summary_yesterday_watermark_wb")
        await _seed_wb_finance(
            db_path,
            owner_id=user_id,
            shop_uid=shop.shop_uid,
            start=requested_start,
            end=source_end,
            updated_at=updated_at,
            rows=[],
        )
        return create_access_token(user_id)

    token = asyncio.run(setup())
    sales = _request_summary(summary_client, token, days=30)["marketplaces"][0]["metrics"]["sales"]

    assert sales["data_through"] == source_end.isoformat()
    assert sales["freshness"] == "fresh"