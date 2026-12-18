"""StoreHealth tenant isolation (§2.1) — /api/integrations.

Регрессия на P0-утечку: `_check_marketplace_status` брала
`select(Workspace).limit(1)` — первый workspace в таблице, то есть чужой
тенант. Любой пользователь видел статус интеграций первого
зарегистрированного.

Контракт §2.1:
- магазинов этого маркетплейса у владельца нет → `not_connected` (не ошибка);
- магазин есть и `status=active` → `ok`;
- магазин есть и `status=error` / заполнен `last_error` → `error`;
- магазин есть и `status=disconnected` → `not_connected`.
"""

from __future__ import annotations

import asyncio
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

OPS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(OPS))

from crm_app.auth import create_access_token
from crm_app.db import Shop, User, create_db, get_engine, get_session_maker
from crm_app.db_context import get_db
from crm_app.portal_onboarding import owner_key

# ── Фикстуры ────────────────────────────────────────────────────────────────


@pytest.fixture
def client(tmp_path, monkeypatch):
    """TestClient с локальным FastAPI и изолированной БД."""
    test_db = tmp_path / "test_integrations_tenant.db"
    monkeypatch.setenv("CRM_DB_PATH", str(test_db))

    asyncio.run(create_db(test_db))

    async def override_get_db():
        engine = get_engine(test_db)
        maker = get_session_maker(engine)
        async with maker() as session:
            yield session

    from crm_app.api.integrations import router as integrations_router

    app = FastAPI()
    app.include_router(integrations_router)
    app.dependency_overrides[get_db] = override_get_db

    with TestClient(app) as c:
        yield c

    app.dependency_overrides.clear()


@pytest.fixture(autouse=True)
def _clear_integrations_cache():
    """Сбрасывает 30-секундный кэш integrations перед каждым тестом."""
    from crm_app.api.integrations import clear_cache as _clear

    _clear()
    yield
    _clear()


# ── Хелперы ─────────────────────────────────────────────────────────────────


def _db_path(tmp_path: Path) -> str:
    return str(tmp_path / "test_integrations_tenant.db")


async def _seed_user(db_path: str, email: str) -> User:
    engine = get_engine(db_path)
    maker = get_session_maker(engine)
    async with maker() as session:
        user = User(email=email, password_hash="x")
        session.add(user)
        await session.commit()
        await session.refresh(user)
        return user


async def _seed_shop(
    db_path: str,
    user_id: int,
    shop_uid: str,
    marketplace: str,
    status: str = "active",
    last_error: str | None = None,
) -> None:
    """Магазин владельца `user_<user_id>` в заданном статусе."""
    engine = get_engine(db_path)
    maker = get_session_maker(engine)
    async with maker() as session:
        session.add(
            Shop(
                user_id=f"user_{user_id}",
                shop_uid=shop_uid,
                marketplace=marketplace,
                status=status,
                last_error=last_error,
                created_at=datetime.now(UTC),
            )
        )
        await session.commit()


def _status_of(payload: list[dict], name: str) -> dict:
    return next(item for item in payload if item["name"] == name)


def _get(client: TestClient, token: str) -> list[dict]:
    resp = client.get(f"/api/integrations?access_token={token}")
    assert resp.status_code == 200
    return resp.json()


# ── Тесты ───────────────────────────────────────────────────────────────────


def test_tenant_a_wb_only_does_not_see_tenant_b_ozon(client, tmp_path):
    """WB-only тенант A не видит Ozon тенанта B (и наоборот)."""
    db_path = _db_path(tmp_path)

    async def setup():
        user_a = await _seed_user(db_path, "tenant_a@milandr-shop.ru")
        user_b = await _seed_user(db_path, "tenant_b@milandr-shop.ru")
        await _seed_shop(db_path, user_a.id, "tenant_a_wb", "wb")
        await _seed_shop(db_path, user_b.id, "tenant_b_ozon", "ozon")
        return create_access_token(user_a.id), create_access_token(user_b.id)

    token_a, token_b = asyncio.run(setup())

    payload_a = _get(client, token_a)
    assert _status_of(payload_a, "wb")["status"] == "ok"
    assert _status_of(payload_a, "ozon")["status"] == "not_connected"
    assert _status_of(payload_a, "yam")["status"] == "not_connected"

    payload_b = _get(client, token_b)
    assert _status_of(payload_b, "ozon")["status"] == "ok"
    assert _status_of(payload_b, "wb")["status"] == "not_connected"


def test_tenant_without_shops_sees_all_not_connected(client, tmp_path):
    """Пустой тенант: все маркетплейсы not_connected, без error."""
    db_path = _db_path(tmp_path)

    async def setup():
        user = await _seed_user(db_path, "tenant_empty@milandr-shop.ru")
        return create_access_token(user.id)

    token = asyncio.run(setup())
    payload = _get(client, token)

    for name in ("wb", "ozon", "yam"):
        item = _status_of(payload, name)
        assert item["status"] == "not_connected", item
        assert item["connected"] is False
        assert "error" not in item


def test_disconnected_shop_is_not_connected_not_error(client, tmp_path):
    """Отключённый магазин → not_connected, НЕ error."""
    db_path = _db_path(tmp_path)

    async def setup():
        user = await _seed_user(db_path, "tenant_disc@milandr-shop.ru")
        await _seed_shop(
            db_path, user.id, "disc_wb", "wb", status="disconnected"
        )
        return create_access_token(user.id)

    token = asyncio.run(setup())
    item = _status_of(_get(client, token), "wb")

    assert item["status"] == "not_connected"
    assert item["connected"] is False
    assert "error" not in item


def test_shop_with_confirmed_error_reports_error(client, tmp_path):
    """Существующее подключение с подтверждённой ошибкой → error."""
    db_path = _db_path(tmp_path)

    async def setup():
        user = await _seed_user(db_path, "tenant_err@milandr-shop.ru")
        await _seed_shop(
            db_path,
            user.id,
            "err_ozon",
            "ozon",
            status="error",
            last_error="HTTP 401: invalid Api-Key",
        )
        return create_access_token(user.id)

    token = asyncio.run(setup())
    item = _status_of(_get(client, token), "ozon")

    assert item["status"] == "error"
    assert item["connected"] is False
    assert item["error"] == "HTTP 401: invalid Api-Key"
    # Другие маркетплейсы владельца остаются not_connected.
    assert _status_of(_get(client, token), "wb")["status"] == "not_connected"


def test_last_error_without_error_status_is_error(client, tmp_path):
    """`last_error` при status=active — тоже подтверждённая ошибка."""
    db_path = _db_path(tmp_path)

    async def setup():
        user = await _seed_user(db_path, "tenant_lasterr@milandr-shop.ru")
        await _seed_shop(
            db_path,
            user.id,
            "lasterr_yam",
            "yam",
            status="active",
            last_error="HTTP 500: campaign fetch failed",
        )
        return create_access_token(user.id)

    token = asyncio.run(setup())
    item = _status_of(_get(client, token), "yam")

    assert item["status"] == "error"
    assert item["error"] == "HTTP 500: campaign fetch failed"


def test_owner_key_scope_matches_shop_rows(client, tmp_path):
    """Статус строится по магазинам владельца, а не по чужому workspace."""
    db_path = _db_path(tmp_path)

    async def setup():
        user_a = await _seed_user(db_path, "scope_a@milandr-shop.ru")
        user_b = await _seed_user(db_path, "scope_b@milandr-shop.ru")
        await _seed_shop(db_path, user_a.id, "scope_a_wb", "wb")
        return user_a, user_b

    user_a, user_b = asyncio.run(setup())

    # Магазин привязан к ключу владельца A.
    assert owner_key(user_a) == f"user_{user_a.id}"

    token_b = create_access_token(user_b.id)
    assert _status_of(_get(client, token_b), "wb")["status"] == "not_connected"
