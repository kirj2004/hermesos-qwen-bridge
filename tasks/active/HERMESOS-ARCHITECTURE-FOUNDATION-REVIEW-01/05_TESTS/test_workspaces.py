"""Тесты workspace API: CRUD, роли, invite, scoping."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import os
import sys
from pathlib import Path

import pytest

OPS = Path(__file__).resolve().parent.parent
ROOT = OPS.parent
for path in (str(ROOT), str(OPS)):
    if path not in sys.path:
        sys.path.insert(0, path)

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from operations.crm_app.app import app as fastapi_app
from operations.crm_app.auth import create_access_token
from operations.crm_app.db import (
    Membership,
    User,
    Workspace,
    create_db,
    get_engine,
    get_session_maker,
)
from operations.crm_app.permissions import Role, has_permission


def _hash_password(password: str) -> str:
    salt = os.getenv("PASSWORD_SALT", "brainpost_portal_salt")
    return hashlib.sha256(f"{salt}{password}".encode()).hexdigest()


class _WSData:
    """Локальная тестовая БД для test_workspaces."""

    __test__ = False

    def __init__(self, db_path: str):
        self.db_path = db_path
        self.session_maker = None

    async def setup(self):
        await create_db(self.db_path)
        engine = get_engine(self.db_path)
        self.session_maker = get_session_maker(engine)

    async def cleanup(self):
        with contextlib.suppress(OSError):
            os.remove(self.db_path)

    async def create_user(self, email: str, password: str = "test123") -> int:
        async with self.session_maker() as session:
            user = User(
                email=email,
                password_hash=_hash_password(password),
                trust_score=50,
            )
            session.add(user)
            await session.commit()
            await session.refresh(user)
            return user.id

    async def create_workspace(self, owner_id: int, name: str = "Test WS") -> int:
        async with self.session_maker() as session:
            ws = Workspace(name=name, owner_id=owner_id)
            session.add(ws)
            await session.commit()
            await session.refresh(ws)
            return ws.id

    async def add_membership(self, user_id: int, workspace_id: int, role: str):
        async with self.session_maker() as session:
            m = Membership(user_id=user_id, workspace_id=workspace_id, role=role)
            session.add(m)
            await session.commit()


@pytest.fixture
async def test_data():
    """Фикстура для интеграционных тестов."""
    db_path = "crm_app/data/test_portal_ws.db"
    data = _WSData(db_path)
    await data.setup()
    yield data
    await data.cleanup()


@pytest.fixture
async def override_dependencies(test_data):
    """Подменяет зависимости FastAPI для использования тестовой БД."""
    from operations.crm_app.api.auth import _get_session as auth_get_session
    from operations.crm_app.api.workspaces import _get_session as ws_get_session
    from operations.crm_app.api.workspaces import get_current_user as ws_get_current_user

    async def override_get_session():
        async with test_data.session_maker() as session:
            yield session

    async def override_get_current_user(request: Request, db: AsyncSession = Depends(override_get_session)):  # noqa: B008
        auth = request.headers.get("Authorization", "")
        if not auth.startswith("Bearer "):
            raise HTTPException(status_code=422, detail="Требуется Bearer token")
        token = auth[7:]
        try:
            from operations.crm_app.auth import verify_token
            payload = verify_token(token, token_type="access")
        except ValueError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        stmt = select(User).where(User.id == int(payload["uid"]))
        result = await db.execute(stmt)
        user = result.scalar_one_or_none()
        if not user:
            raise HTTPException(status_code=401, detail="Пользователь не найден")
        return user

    fastapi_app.dependency_overrides[auth_get_session] = override_get_session
    fastapi_app.dependency_overrides[ws_get_session] = override_get_session
    fastapi_app.dependency_overrides[ws_get_current_user] = override_get_current_user

    yield

    fastapi_app.dependency_overrides.clear()


@pytest.fixture
async def client(override_dependencies):
    """Создаёт httpx.AsyncClient для FastAPI app."""
    import httpx
    transport = httpx.ASGITransport(app=fastapi_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


# ── Утилиты ─────────────────────────────────────────────────────────────────


def _hash_password(password: str) -> str:
    salt = os.getenv("PASSWORD_SALT", "brainpost_portal_salt")
    return hashlib.sha256(f"{salt}{password}".encode()).hexdigest()


def _setup_db(db_path: str):
    """Создаёт тестовую БД и возвращает session maker."""
    asyncio.run(create_db(db_path))
    engine = get_engine(db_path)
    return get_session_maker(engine)


def _create_user_sync(session_maker, email: str) -> int:
    """Создаёт пользователя и возвращает его ID."""
    async def _create():
        async with session_maker() as session:
            user = User(email=email, password_hash=_hash_password("test123"), trust_score=50)
            session.add(user)
            await session.commit()
            await session.refresh(user)
            return user.id
    return asyncio.run(_create())


def _create_workspace_sync(session_maker, owner_id: int, name: str = "Test WS") -> int:
    """Создаёт workspace и возвращает его ID."""
    async def _create():
        async with session_maker() as session:
            ws = Workspace(name=name, owner_id=owner_id)
            session.add(ws)
            await session.commit()
            await session.refresh(ws)
            return ws.id
    return asyncio.run(_create())


def _add_membership_sync(session_maker, user_id: int, workspace_id: int, role: str):
    """Добавляет членство в workspace."""
    async def _add():
        async with session_maker() as session:
            m = Membership(user_id=user_id, workspace_id=workspace_id, role=role)
            session.add(m)
            await session.commit()
    asyncio.run(_add())


def _cleanup_db(db_path: str):
    """Удаляет тестовую БД."""
    with contextlib.suppress(OSError):
        os.remove(db_path)


# ── Тесты has_permission ────────────────────────────────────────────────────


class TestHasPermission:
    """Тесты системы разрешений."""

    def test_owner_can_delete_workspace(self):
        assert has_permission(Role.OWNER, "delete", "workspace") is True

    def test_admin_cannot_delete_workspace(self):
        assert has_permission(Role.ADMIN, "delete", "workspace") is False

    def test_support_cannot_delete_workspace(self):
        assert has_permission(Role.SUPPORT, "delete", "workspace") is False

    def test_analyst_read_only(self):
        assert has_permission(Role.ANALYST, "read", "dashboard") is True
        assert has_permission(Role.ANALYST, "write", "dashboard") is False
        assert has_permission(Role.ANALYST, "delete", "workspace") is False

    def test_manager_can_write_feed(self):
        assert has_permission(Role.MANAGER, "write", "feed") is True

    def test_support_can_write_notifications(self):
        assert has_permission(Role.SUPPORT, "write", "notifications") is True

    def test_client_viewer_read_only(self):
        assert has_permission(Role.CLIENT_VIEWER, "read", "dashboard") is True
        assert has_permission(Role.CLIENT_VIEWER, "write", "feed") is False

    def test_agency_admin_can_manage_members(self):
        assert has_permission(Role.AGENCY_ADMIN, "manage_members", "workspace") is True

    def test_owner_can_manage_billing(self):
        assert has_permission(Role.OWNER, "billing", "workspace") is True

    def test_admin_cannot_manage_billing(self):
        assert has_permission(Role.ADMIN, "billing", "workspace") is False

    def test_unknown_role_returns_false(self):
        assert has_permission("unknown_role", "read", "dashboard") is False

    def test_unknown_action_returns_false(self):
        assert has_permission(Role.OWNER, "unknown_action", "dashboard") is False

    def test_analyst_can_export(self):
        assert has_permission(Role.ANALYST, "export", "dashboard") is True


# ── Тесты CRUD workspace ────────────────────────────────────────────────────


class TestWorkspaceCRUD:
    """Тесты CRUD операций workspace."""

    @pytest.mark.asyncio
    async def test_create_workspace(self, test_data):
        """Создание workspace."""
        owner_id = await test_data.create_user("owner@test.com")
        ws_id = await test_data.create_workspace(owner_id, "My WS")

        async with test_data.session_maker() as session:
            ws = await session.get(Workspace, ws_id)
            assert ws is not None
            assert ws.name == "My WS"
            assert ws.owner_id == owner_id
            assert ws.tier == "free"

    @pytest.mark.asyncio
    async def test_get_workspace(self, test_data):
        """Получение workspace по ID."""
        owner_id = await test_data.create_user("owner@test.com")
        ws_id = await test_data.create_workspace(owner_id, "Test WS")

        async with test_data.session_maker() as session:
            ws = await session.get(Workspace, ws_id)
            assert ws is not None
            assert ws.name == "Test WS"

    @pytest.mark.asyncio
    async def test_update_workspace(self, test_data):
        """Обновление workspace."""
        owner_id = await test_data.create_user("owner@test.com")
        ws_id = await test_data.create_workspace(owner_id, "Old Name")

        async with test_data.session_maker() as session:
            ws = await session.get(Workspace, ws_id)
            ws.name = "New Name"
            ws.tier = "pro"
            await session.commit()

        async with test_data.session_maker() as session:
            ws = await session.get(Workspace, ws_id)
            assert ws.name == "New Name"
            assert ws.tier == "pro"

    @pytest.mark.asyncio
    async def test_delete_workspace(self, test_data):
        """Удаление workspace."""
        owner_id = await test_data.create_user("owner@test.com")
        ws_id = await test_data.create_workspace(owner_id, "To Delete")

        async with test_data.session_maker() as session:
            ws = await session.get(Workspace, ws_id)
            await session.delete(ws)
            await session.commit()

        async with test_data.session_maker() as session:
            ws = await session.get(Workspace, ws_id)
            assert ws is None

    @pytest.mark.asyncio
    async def test_workspace_to_dict(self, test_data):
        """Сериализация workspace в dict."""
        owner_id = await test_data.create_user("owner@test.com")
        ws_id = await test_data.create_workspace(owner_id, "Dict Test")

        async with test_data.session_maker() as session:
            ws = await session.get(Workspace, ws_id)
            data = ws.to_dict()
            assert data["id"] == ws_id
            assert data["name"] == "Dict Test"
            assert data["owner_id"] == owner_id
            assert data["tier"] == "free"


# ── Тесты членства ──────────────────────────────────────────────────────────


class TestMembership:
    """Тесты членства в workspace."""

    @pytest.mark.asyncio
    async def test_owner_membership(self, test_data):
        """Владелец имеет роль owner."""
        owner_id = await test_data.create_user("owner@test.com")
        ws_id = await test_data.create_workspace(owner_id)
        await test_data.add_membership(owner_id, ws_id, Role.OWNER.value)

        async with test_data.session_maker() as session:
            stmt = select(Membership).where(
                Membership.user_id == owner_id,
                Membership.workspace_id == ws_id,
            )
            result = await session.execute(stmt)
            m = result.scalar_one_or_none()
            assert m is not None
            assert m.role == Role.OWNER.value

    @pytest.mark.asyncio
    async def test_invite_member(self, test_data):
        """Приглашение пользователя в workspace."""
        owner_id = await test_data.create_user("owner@test.com")
        invitee_id = await test_data.create_user("invitee@test.com")
        ws_id = await test_data.create_workspace(owner_id)
        await test_data.add_membership(invitee_id, ws_id, Role.MANAGER.value)

        async with test_data.session_maker() as session:
            stmt = select(Membership).where(
                Membership.user_id == invitee_id,
                Membership.workspace_id == ws_id,
            )
            result = await session.execute(stmt)
            m = result.scalar_one_or_none()
            assert m is not None
            assert m.role == Role.MANAGER.value

    @pytest.mark.asyncio
    async def test_remove_member(self, test_data):
        """Удаление члена из workspace."""
        owner_id = await test_data.create_user("owner@test.com")
        member_id = await test_data.create_user("member@test.com")
        ws_id = await test_data.create_workspace(owner_id)
        await test_data.add_membership(member_id, ws_id, Role.ANALYST.value)

        async with test_data.session_maker() as session:
            stmt = select(Membership).where(
                Membership.user_id == member_id,
                Membership.workspace_id == ws_id,
            )
            result = await session.execute(stmt)
            m = result.scalar_one_or_none()
            await session.delete(m)
            await session.commit()

        async with test_data.session_maker() as session:
            stmt = select(Membership).where(
                Membership.user_id == member_id,
                Membership.workspace_id == ws_id,
            )
            result = await session.execute(stmt)
            assert result.scalar_one_or_none() is None

    @pytest.mark.asyncio
    async def test_update_member_role(self, test_data):
        """Обновление роли члена."""
        owner_id = await test_data.create_user("owner@test.com")
        member_id = await test_data.create_user("member@test.com")
        ws_id = await test_data.create_workspace(owner_id)
        await test_data.add_membership(member_id, ws_id, Role.ANALYST.value)

        async with test_data.session_maker() as session:
            stmt = select(Membership).where(
                Membership.user_id == member_id,
                Membership.workspace_id == ws_id,
            )
            result = await session.execute(stmt)
            m = result.scalar_one_or_none()
            m.role = Role.MANAGER.value
            await session.commit()

        async with test_data.session_maker() as session:
            stmt = select(Membership).where(
                Membership.user_id == member_id,
                Membership.workspace_id == ws_id,
            )
            result = await session.execute(stmt)
            m = result.scalar_one_or_none()
            assert m.role == Role.MANAGER.value


# ── Тесты workspace scoping ─────────────────────────────────────────────────


class TestWorkspaceScoping:
    """Тесты изоляции по workspace."""

    @pytest.mark.asyncio
    async def test_user_without_access(self, test_data):
        """Пользователь без доступа к workspace."""
        owner_id = await test_data.create_user("owner@test.com")
        outsider_id = await test_data.create_user("outsider@test.com")
        ws_id = await test_data.create_workspace(owner_id)
        await test_data.add_membership(owner_id, ws_id, Role.OWNER.value)

        async with test_data.session_maker() as session:
            stmt = select(Membership).where(
                Membership.user_id == outsider_id,
                Membership.workspace_id == ws_id,
            )
            result = await session.execute(stmt)
            assert result.scalar_one_or_none() is None

    @pytest.mark.asyncio
    async def test_multiple_workspaces(self, test_data):
        """Пользователь может быть в нескольких workspace."""
        user_id = await test_data.create_user("multi@test.com")
        ws1_id = await test_data.create_workspace(user_id, "WS1")
        ws2_id = await test_data.create_workspace(user_id, "WS2")
        await test_data.add_membership(user_id, ws1_id, Role.OWNER.value)
        await test_data.add_membership(user_id, ws2_id, Role.MANAGER.value)

        async with test_data.session_maker() as session:
            stmt = select(Membership).where(Membership.user_id == user_id)
            result = await session.execute(stmt)
            memberships = result.scalars().all()
            assert len(memberships) == 2


# ── Тесты через API (интеграционные) ────────────────────────────────────────


class TestWorkspaceAPI:
    """Интеграционные тесты workspace через FastAPI."""

    @pytest.mark.asyncio
    async def test_create_workspace_api(self, test_data, client):
        """API: создание workspace."""
        owner_id = await test_data.create_user("api_owner@test.com")
        ws_id = await test_data.create_workspace(owner_id)
        await test_data.add_membership(owner_id, ws_id, Role.OWNER.value)

        token = create_access_token(owner_id, ws_id)
        resp = await client.post(
            "/api/workspaces",
            json={"name": "New WS", "tier": "pro"},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 201
        data = resp.json()
        assert data["name"] == "New WS"
        assert data["tier"] == "pro"

    @pytest.mark.asyncio
    async def test_list_workspaces_api(self, test_data, client):
        """API: список workspace."""
        user_id = await test_data.create_user("list@test.com")
        ws1_id = await test_data.create_workspace(user_id, "WS1")
        ws2_id = await test_data.create_workspace(user_id, "WS2")
        await test_data.add_membership(user_id, ws1_id, Role.OWNER.value)
        await test_data.add_membership(user_id, ws2_id, Role.MANAGER.value)

        token = create_access_token(user_id, ws1_id)
        resp = await client.get(
            "/api/workspaces",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert len(data) == 2

    @pytest.mark.asyncio
    async def test_delete_workspace_requires_owner(self, test_data, client):
        """API: удаление workspace только для Owner."""
        owner_id = await test_data.create_user("del_owner@test.com")
        admin_id = await test_data.create_user("del_admin@test.com")
        ws_id = await test_data.create_workspace(owner_id, "Del WS")
        await test_data.add_membership(owner_id, ws_id, Role.OWNER.value)
        await test_data.add_membership(admin_id, ws_id, Role.ADMIN.value)

        admin_token = create_access_token(admin_id, ws_id)
        resp = await client.delete(
            f"/api/workspaces/{ws_id}",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert resp.status_code == 403

        owner_token = create_access_token(owner_id, ws_id)
        resp = await client.delete(
            f"/api/workspaces/{ws_id}",
            headers={"Authorization": f"Bearer {owner_token}"},
        )
        assert resp.status_code == 200

    @pytest.mark.asyncio
    async def test_support_cannot_delete_workspace(self, test_data, client):
        """API: Support не может удалить workspace."""
        owner_id = await test_data.create_user("sup_owner@test.com")
        support_id = await test_data.create_user("sup@test.com")
        ws_id = await test_data.create_workspace(owner_id, "Sup WS")
        await test_data.add_membership(owner_id, ws_id, Role.OWNER.value)
        await test_data.add_membership(support_id, ws_id, Role.SUPPORT.value)

        token = create_access_token(support_id, ws_id)
        resp = await client.delete(
            f"/api/workspaces/{ws_id}",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 403

    @pytest.mark.asyncio
    async def test_user_without_access_gets_403(self, test_data, client):
        """API: пользователь без доступа получает 403."""
        owner_id = await test_data.create_user("acc_owner@test.com")
        outsider_id = await test_data.create_user("acc_outsider@test.com")
        ws_id = await test_data.create_workspace(owner_id, "Private WS")
        await test_data.add_membership(owner_id, ws_id, Role.OWNER.value)

        token = create_access_token(outsider_id, ws_id)
        resp = await client.get(
            f"/api/workspaces/{ws_id}",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 403
