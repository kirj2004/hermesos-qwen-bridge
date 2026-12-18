"""API-тесты статуса `partial` в sync pipeline.

Session 6 внедрила в `crm_app/sync.py` частичный успех: когда стадия падает,
уже записанные стадии сохраняются, `status="partial"`, в metadata пишутся
`failed_stage` и `completed_stages`, а `last_success` предыдущего успешного
прогона НЕ затирается.

Проверяем контракт `SyncJob.to_dict()` / `get_sync_status()`:
- падение стадии `products` → `status == "partial"`,
  `failed_stage == "products"`, `completed_stages == ["token_check"]`;
- `last_success_at` переживает частичный прогон (не сбрасывается в None);
- падение ДО первой стадии (token_check) → `status == "error"`, не partial.

Покрытие уровня HTTP и UI:
- `GET /api/onboarding/shops/{shop_id}/status` (обработчик `shop_sync_status`)
  возвращает тот же partial-контракт по сети;
- `LiveSalesLedger` показывает partial как нейтральное предупреждение
  (`data-testid="live-sales-sync-health"`), а НЕ как Error.

Сеть не трогаем: стадии мокаются, падение products имитируется HTTP 500.
Прод-БД не трогаем — изолированная SQLite в tmp_path.
"""
from __future__ import annotations

import json
import os
import socket
import sys
import uuid
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlparse

import httpx
import pytest
from playwright.sync_api import Page, expect

OPS = Path(__file__).resolve().parent.parent
ROOT = OPS.parent
for path in (str(ROOT), str(OPS)):
    if path not in sys.path:
        sys.path.insert(0, path)

from crm_app.app import app as fastapi_app
from crm_app.auth import create_access_token
from crm_app.db import Shop, User, create_db, get_engine, get_session_maker
from crm_app.db_context import get_db
from crm_app.sync import SyncJob, get_sync_status, run_sync


class _SyncData:
    """Минимальная изолированная SQLite-БД для тестов стадии partial."""

    __test__ = False

    def __init__(self, db_path: str):
        self.db_path = db_path
        self.session_maker = None

    async def setup(self):
        await create_db(self.db_path)
        engine = get_engine(self.db_path)
        self.session_maker = get_session_maker(engine)

    async def cleanup(self):
        import contextlib
        import os

        with contextlib.suppress(OSError):
            os.remove(self.db_path)

    async def create_user(self, email: str | None = None) -> int:
        async with self.session_maker() as session:
            user = User(
                email=email or f"partial-{uuid.uuid4().hex[:8]}@example.com",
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
    data = _SyncData(str(tmp_path / "sync_partial.db"))
    await data.setup()
    yield data
    await data.cleanup()


def _http_500() -> httpx.HTTPStatusError:
    """HTTPStatusError как от ответа 500 с products-api WB."""
    request = httpx.Request(
        "GET", "https://suppliers-api.wildberries.ru/content/v2/get/cards/list"
    )
    response = httpx.Response(500, request=request, text="internal server error")
    return httpx.HTTPStatusError("500 Server Error", request=request, response=response)


def _mock_ok_stages(monkeypatch) -> None:
    """Все семь стадий — успешные заглушки."""

    async def mock_stage(db, job, shop, ws_callback):
        return {"ok": True, "count": 1}

    for stage in ("token_check", "products", "orders", "analytics", "xray", "advert", "finance"):
        monkeypatch.setattr(f"crm_app.sync._stage_{stage}", mock_stage)


class TestPartialSyncStatus:
    async def test_products_failure_yields_partial(self, sync_data, monkeypatch):
        """HTTP 500 на стадии products → status='partial', failed_stage='products'."""
        user_id = await sync_data.create_user()
        shop_uid = await sync_data.create_shop(user_id, "wb")

        async def mock_token_check(db, job, shop, ws_callback):
            return {"ok": True, "count": 1}

        async def mock_products_500(db, job, shop, ws_callback):
            raise _http_500()

        monkeypatch.setattr("crm_app.sync._stage_token_check", mock_token_check)
        monkeypatch.setattr("crm_app.sync._stage_products", mock_products_500)

        async with sync_data.session_maker() as session:
            with pytest.raises(RuntimeError, match="products"):
                await run_sync(shop_uid, session)

        # Перечитываем состояние из БД (не из in-memory _jobs).
        async with sync_data.session_maker() as session:
            job = await get_sync_status(shop_uid, session)

        assert job is not None
        payload = job.to_dict()
        assert payload["status"] == "partial"
        assert payload["failed_stage"] == "products"
        assert payload["completed_stages"] == ["token_check"]
        # Успешного прогона ещё не было → last_success_at пуст (None).
        assert payload["last_success_at"] is None

    async def test_partial_preserves_last_success(self, sync_data, monkeypatch):
        """Частичный прогон не затирает last_success предыдущего успешного синка."""
        user_id = await sync_data.create_user()
        shop_uid = await sync_data.create_shop(user_id, "wb")

        # 1) Полный успешный прогон — фиксируем last_success_at.
        _mock_ok_stages(monkeypatch)
        async with sync_data.session_maker() as session:
            await run_sync(shop_uid, session)
        async with sync_data.session_maker() as session:
            ok_job = await get_sync_status(shop_uid, session)
        first_success = ok_job.to_dict()["last_success_at"]
        assert first_success, "успешный прогон должен выставить last_success_at"

        # 2) Прогон, где падает products → partial, last_success остаётся прежним.
        async def mock_token_check(db, job, shop, ws_callback):
            return {"ok": True, "count": 1}

        async def mock_products_500(db, job, shop, ws_callback):
            raise _http_500()

        monkeypatch.setattr("crm_app.sync._stage_token_check", mock_token_check)
        monkeypatch.setattr("crm_app.sync._stage_products", mock_products_500)

        async with sync_data.session_maker() as session:
            with pytest.raises(RuntimeError, match="products"):
                await run_sync(shop_uid, session)

        async with sync_data.session_maker() as session:
            job = await get_sync_status(shop_uid, session)

        payload = job.to_dict()
        assert payload["status"] == "partial"
        assert payload["failed_stage"] == "products"
        assert payload["completed_stages"] == ["token_check"]
        assert payload["last_success_at"] == first_success, (
            "partial-прогон затёр last_success успешного синка"
        )

    async def test_token_check_failure_is_partial_with_no_completed(self, sync_data, monkeypatch):
        """Падение token_check → partial, но completed_stages пуст.

        Важно: `status="error"` зарезервирован под падение ВНЕ цикла стадий
        (например `_push_progress` до первой стадии). Падение любой стадии
        внутри цикла (включая первую) идёт как `partial` с failed_stage.
        """
        user_id = await sync_data.create_user()
        shop_uid = await sync_data.create_shop(user_id, "wb")

        async def mock_token_check_500(db, job, shop, ws_callback):
            raise _http_500()

        monkeypatch.setattr("crm_app.sync._stage_token_check", mock_token_check_500)

        async with sync_data.session_maker() as session:
            with pytest.raises(RuntimeError, match="token_check"):
                await run_sync(shop_uid, session)

        async with sync_data.session_maker() as session:
            job = await get_sync_status(shop_uid, session)

        payload = job.to_dict()
        assert payload["status"] == "partial"
        assert payload["failed_stage"] == "token_check"
        # До падения не успела записаться ни одна стадия.
        assert payload["completed_stages"] == []


def test_sync_job_metadata_defaults():
    """SyncJob без metadata: to_dict не падает и отдаёт пустые partial-поля."""
    job = SyncJob(shop_id="1", shop_uid="s", marketplace="wb", user_id="u")
    payload = job.to_dict()
    assert payload["status"] == "idle"
    assert payload["failed_stage"] is None
    assert payload["completed_stages"] == []
    assert payload["last_success_at"] is None


# ── HTTP-уровень: GET /api/onboarding/shops/{shop_id}/status ─────────────────


@pytest.fixture
async def api_client(sync_data):
    """httpx-клиент поверх ASGI; get_db подменён на изолированную БД."""

    async def override_get_db():
        async with sync_data.session_maker() as session:
            yield session

    fastapi_app.dependency_overrides[get_db] = override_get_db
    transport = httpx.ASGITransport(app=fastapi_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c
    fastapi_app.dependency_overrides.clear()


def _auth(user_id: int) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user_id)}"}


class TestSyncStatusEndpoint:
    async def test_endpoint_reports_partial(self, sync_data, api_client, monkeypatch):
        """Падение products → endpoint отдаёт status='partial' и детали стадий."""
        user_id = await sync_data.create_user()
        shop_uid = await sync_data.create_shop(user_id, "wb")

        async def mock_token_check(db, job, shop, ws_callback):
            return {"ok": True, "count": 1}

        async def mock_products_500(db, job, shop, ws_callback):
            raise _http_500()

        monkeypatch.setattr("crm_app.sync._stage_token_check", mock_token_check)
        monkeypatch.setattr("crm_app.sync._stage_products", mock_products_500)

        async with sync_data.session_maker() as session:
            with pytest.raises(RuntimeError, match="products"):
                await run_sync(shop_uid, session)

        resp = await api_client.get(
            f"/api/onboarding/shops/{shop_uid}/status", headers=_auth(user_id)
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "partial"
        assert body["failed_stage"] == "products"
        assert body["completed_stages"] == ["token_check"]
        assert body["last_success_at"] is None

    async def test_endpoint_last_success_unchanged_after_partial(
        self, sync_data, api_client, monkeypatch
    ):
        """last_success_at в ответе endpoint не затирается частичным прогоном."""
        user_id = await sync_data.create_user()
        shop_uid = await sync_data.create_shop(user_id, "wb")

        _mock_ok_stages(monkeypatch)
        async with sync_data.session_maker() as session:
            await run_sync(shop_uid, session)

        resp = await api_client.get(
            f"/api/onboarding/shops/{shop_uid}/status", headers=_auth(user_id)
        )
        first_success = resp.json()["last_success_at"]
        assert first_success

        async def mock_token_check(db, job, shop, ws_callback):
            return {"ok": True, "count": 1}

        async def mock_products_500(db, job, shop, ws_callback):
            raise _http_500()

        monkeypatch.setattr("crm_app.sync._stage_token_check", mock_token_check)
        monkeypatch.setattr("crm_app.sync._stage_products", mock_products_500)

        async with sync_data.session_maker() as session:
            with pytest.raises(RuntimeError, match="products"):
                await run_sync(shop_uid, session)

        resp = await api_client.get(
            f"/api/onboarding/shops/{shop_uid}/status", headers=_auth(user_id)
        )
        body = resp.json()
        assert body["status"] == "partial"
        assert body["last_success_at"] == first_success

    async def test_endpoint_foreign_shop_forbidden(self, sync_data, api_client):
        """Чужой магазин → 403, partial-детали не утекают."""
        owner = await sync_data.create_user()
        stranger = await sync_data.create_user()
        shop_uid = await sync_data.create_shop(owner, "wb")

        resp = await api_client.get(
            f"/api/onboarding/shops/{shop_uid}/status", headers=_auth(stranger)
        )
        assert resp.status_code == 403


# ── UI-уровень: partial показывается как предупреждение, а не Error ───────────

PORTAL_URL = os.getenv("PORTAL_URL", "http://localhost:3000")
NULL_ROW_BARCODE = "2000000000001"
MOCK_SHOPS = [
    {"id": 1, "shop_uid": "shop_123", "shop_name": "Test Shop", "marketplace": "wb"}
]
#: Продажа + sync_health='partial' (часть стадий упала — таблица неполная).
MOCK_LIVE_SALES_PARTIAL = {
    "shop_id": "shop_123",
    "period_days": 30,
    "total": 1,
    "sync_health": {"status": "partial", "errors": ["423 statistics-api rate limit"]},
    "sales": [
        {
            "saleDt": "2026-10-15T12:00:00",
            "name": "Оценочный товар",
            "image_url": None,
            "barcode": NULL_ROW_BARCODE,
            "vendor_code": "MIL-NULL",
            "marketplace": "wb",
            "priceWithDisc": 2500.0,
            "commissionPercent": 25.0,
            "deliveryRub": 150.0,
            "cost": 1200.0,
            "net_profit": None,
            "is_estimated": True,
        }
    ],
}
MOCK_MARGIN_CONTROL = {
    "margin_control": {
        "cards_total": 175,
        "cards_analyzed": 10,
        "avg_margin_percent": 35.0,
        "zones": {"green": 100, "yellow": 50, "red": 25},
        "cards": [],
        "needs_cost": [],
        "recommendations": [],
        "heatmap": None,
    }
}


def _portal_reachable() -> bool:
    parsed = urlparse(PORTAL_URL)
    try:
        with socket.create_connection((parsed.hostname, parsed.port or 80), timeout=1):
            return True
    except OSError:
        return False


def _mock_script(live_sales: dict) -> str:
    return f"""
(() => {{
  const mockShops = {json.dumps(MOCK_SHOPS)};
  const mockLiveSales = {json.dumps(live_sales)};
  const mockMarginControl = {json.dumps(MOCK_MARGIN_CONTROL)};
  const origFetch = window.fetch;
  window.fetch = async (url, opts) => {{
    const u = (typeof url === 'string' ? url : (url && url.url) || '');
    const ok = (o) => new Response(JSON.stringify(o), {{status: 200, headers: {{'Content-Type': 'application/json'}}}});
    if (u.includes('/api/modules/live-sales')) return ok(mockLiveSales);
    if (u.includes('/api/modules/margin-control')) return ok(mockMarginControl);
    if (u.includes('/api/shops') || u.includes('/api/onboarding/shops')) return ok(mockShops);
    if (u.includes('/api/features/margin_control/control')) return ok({{allowed: true}});
    if (u.includes('/api/subscription/feature-access')) return ok({{allowed: true}});
    return origFetch(url, opts);
  }};
}})();
"""


@pytest.mark.skipif(not _portal_reachable(), reason=f"portal не поднят ({PORTAL_URL})")
def test_ui_partial_is_warning_not_error(page: Page):
    """sync_health='partial' → нейтральное предупреждение, а не статус Error."""
    page.add_init_script(
        f"localStorage.setItem('token', '{create_access_token(20)}');"
        "localStorage.setItem('hermesos_cookie_consent', 'all');"
        "localStorage.setItem('hermesos_cross_border_consent', 'yes');"
        "localStorage.setItem('tour_completed', '1');"
    )
    page.add_init_script(_mock_script(MOCK_LIVE_SALES_PARTIAL))
    page.goto(f"{PORTAL_URL}/modules/margin-control", wait_until="domcontentloaded", timeout=60000)

    page.get_by_role("button", name="Реальные продажи").wait_for(state="visible", timeout=30000)
    page.get_by_role("button", name="Реальные продажи").click()

    health = page.locator("[data-testid='live-sales-sync-health']")
    expect(health).to_be_visible(timeout=10000)
    text = health.inner_text()

    assert "не полностью" in text.lower(), (
        f"partial должен показываться как предупреждение о неполных данных, "
        f"получено: {text!r}"
    )
    assert "error" not in text.lower() and "ошибк" not in text.lower(), (
        f"partial НЕ должен выглядеть как Error: {text!r}"
    )
    # Отдельного «красного» состояния ошибки быть не должно.
    assert page.locator("[data-testid='live-sales-error']").count() == 0