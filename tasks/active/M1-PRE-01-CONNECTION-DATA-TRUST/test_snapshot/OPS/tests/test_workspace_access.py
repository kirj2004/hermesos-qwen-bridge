from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from crm_app.db import Base, Membership, User, Workspace
from crm_app.site_event_context import resolve_event_workspace_id
from crm_app.workspace_access import (
    get_membership_role,
    list_accessible_memberships,
    resolve_default_workspace_id,
)


@pytest.fixture
async def session(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'workspace-access.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as db:
        yield db
    await engine.dispose()


@pytest.mark.asyncio
async def test_owner_id_is_safe_legacy_owner_fallback(session):
    user = User(email="owner-access@example.test", password_hash="hash")
    session.add(user)
    await session.flush()
    workspace = Workspace(name="Owned legacy workspace", owner_id=user.id, tier="free")
    session.add(workspace)
    await session.commit()

    assert await get_membership_role(session, user.id, workspace.id) == "owner"
    assert await resolve_default_workspace_id(session, user.id) == workspace.id
    rows = await list_accessible_memberships(session, user.id)
    assert len(rows) == 1
    assert rows[0][0] is None
    assert rows[0][1].id == workspace.id
    assert await resolve_event_workspace_id(session, user.id, workspace.id) == workspace.id


@pytest.mark.asyncio
async def test_pending_non_owner_membership_is_denied(session):
    owner = User(email="owner-pending@example.test", password_hash="hash")
    member = User(email="member-pending@example.test", password_hash="hash")
    session.add_all([owner, member])
    await session.flush()
    workspace = Workspace(name="Pending workspace", owner_id=owner.id, tier="free")
    session.add(workspace)
    await session.flush()
    session.add(Membership(user_id=member.id, workspace_id=workspace.id, role="member", accepted_at=None))
    await session.commit()

    assert await get_membership_role(session, member.id, workspace.id) is None
    assert await resolve_default_workspace_id(session, member.id) is None
    assert await resolve_event_workspace_id(session, member.id, workspace.id) is None
    assert await resolve_event_workspace_id(session, member.id) is None


@pytest.mark.asyncio
async def test_unique_accepted_member_resolves_workspace(session):
    owner = User(email="owner-accepted@example.test", password_hash="hash")
    member = User(email="member-accepted@example.test", password_hash="hash")
    session.add_all([owner, member])
    await session.flush()
    workspace = Workspace(name="Accepted workspace", owner_id=owner.id, tier="free")
    session.add(workspace)
    await session.flush()
    session.add(Membership(
        user_id=member.id,
        workspace_id=workspace.id,
        role="member",
        accepted_at=datetime.now(UTC),
    ))
    await session.commit()

    assert await get_membership_role(session, member.id, workspace.id) == "member"
    assert await resolve_default_workspace_id(session, member.id) == workspace.id
    assert await resolve_event_workspace_id(session, member.id, workspace.id) == workspace.id


@pytest.mark.asyncio
async def test_multiple_workspaces_are_ambiguous_without_claim(session):
    owner = User(email="owner-multi@example.test", password_hash="hash")
    member = User(email="member-multi@example.test", password_hash="hash")
    session.add_all([owner, member])
    await session.flush()
    w1 = Workspace(name="W1", owner_id=owner.id, tier="free")
    w2 = Workspace(name="W2", owner_id=owner.id, tier="free")
    session.add_all([w1, w2])
    await session.flush()
    session.add_all([
        Membership(user_id=member.id, workspace_id=w1.id, role="member", accepted_at=datetime.now(UTC)),
        Membership(user_id=member.id, workspace_id=w2.id, role="member", accepted_at=datetime.now(UTC)),
    ])
    await session.commit()

    assert await resolve_default_workspace_id(session, member.id) is None
    assert await resolve_event_workspace_id(session, member.id) is None
    assert await resolve_event_workspace_id(session, member.id, w1.id) == w1.id
    assert await resolve_event_workspace_id(session, member.id, w2.id) == w2.id


@pytest.mark.asyncio
async def test_duplicate_accepted_memberships_fail_closed_for_non_owner(session):
    owner = User(email="owner-duplicate@example.test", password_hash="hash")
    member = User(email="member-duplicate@example.test", password_hash="hash")
    session.add_all([owner, member])
    await session.flush()
    workspace = Workspace(name="Duplicate memberships", owner_id=owner.id, tier="free")
    session.add(workspace)
    await session.flush()
    session.add_all([
        Membership(user_id=member.id, workspace_id=workspace.id, role="member", accepted_at=datetime.now(UTC)),
        Membership(user_id=member.id, workspace_id=workspace.id, role="member", accepted_at=datetime.now(UTC)),
    ])
    await session.commit()

    assert await get_membership_role(session, member.id, workspace.id) is None
    assert await resolve_default_workspace_id(session, member.id) is None
    assert await resolve_event_workspace_id(session, member.id, workspace.id) is None


def test_sync_resolver_uses_same_owner_fallback(tmp_path):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from crm_app.workspace_access import (
        get_membership_role_sync,
        resolve_default_workspace_id_sync,
    )

    engine = create_engine(f"sqlite:///{tmp_path / 'workspace-access-sync.db'}")
    Base.metadata.create_all(engine)
    try:
        with Session(engine) as db:
            user = User(email="owner-sync@example.test", password_hash="hash")
            db.add(user)
            db.flush()
            workspace = Workspace(name="Sync legacy owner", owner_id=user.id, tier="free")
            db.add(workspace)
            db.commit()
            assert get_membership_role_sync(db, user.id, workspace.id) == "owner"
            assert resolve_default_workspace_id_sync(db, user.id) == workspace.id
    finally:
        engine.dispose()