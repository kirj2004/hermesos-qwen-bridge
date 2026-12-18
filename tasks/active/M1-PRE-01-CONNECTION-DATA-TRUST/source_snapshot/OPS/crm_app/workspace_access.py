"""Fail-closed workspace membership resolution shared by auth and APIs."""
from __future__ import annotations

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from .db import Membership, Workspace
from .permissions import Role


def _accepted_clause():
    return or_(
        Membership.accepted_at.is_not(None),
        and_(Membership.role == Role.OWNER.value, Workspace.owner_id == Membership.user_id),
    )


async def get_membership_role(db: AsyncSession, user_id: int, workspace_id: int) -> str | None:
    owner_id = await db.scalar(select(Workspace.owner_id).where(Workspace.id == workspace_id))
    if owner_id == user_id:
        return Role.OWNER.value
    stmt = (
        select(Membership.role)
        .join(Workspace, Workspace.id == Membership.workspace_id)
        .where(Membership.user_id == user_id, Membership.workspace_id == workspace_id, _accepted_clause())
    )
    roles = (await db.scalars(stmt)).all()
    return roles[0] if len(roles) == 1 else None


async def list_accessible_memberships(db: AsyncSession, user_id: int):
    stmt = (
        select(Membership, Workspace)
        .join(Workspace, Workspace.id == Membership.workspace_id)
        .where(Membership.user_id == user_id, _accepted_clause())
        .order_by(Workspace.id)
    )
    rows = list((await db.execute(stmt)).all())
    counts: dict[int, int] = {}
    for membership, workspace in rows:
        counts[membership.workspace_id] = counts.get(membership.workspace_id, 0) + 1
    accessible = [(m, w) for m, w in rows if counts[m.workspace_id] == 1]
    owned = await db.scalars(select(Workspace).where(Workspace.owner_id == user_id).order_by(Workspace.id))
    for workspace in owned:
        accessible = [(None, w) if w.id == workspace.id else (m, w) for m, w in accessible]
        if not any(w.id == workspace.id for _, w in accessible):
            accessible.append((None, workspace))
    return accessible


async def resolve_default_workspace_id(db: AsyncSession, user_id: int) -> int | None:
    accessible = await list_accessible_memberships(db, user_id)
    return accessible[0][1].id if len(accessible) == 1 else None


def get_membership_role_sync(db, user_id: int, workspace_id: int) -> str | None:
    owner_id = db.scalar(select(Workspace.owner_id).where(Workspace.id == workspace_id))
    if owner_id == user_id:
        return Role.OWNER.value
    roles = db.scalars(
        select(Membership.role)
        .join(Workspace, Workspace.id == Membership.workspace_id)
        .where(Membership.user_id == user_id, Membership.workspace_id == workspace_id, _accepted_clause())
    ).all()
    return roles[0] if len(roles) == 1 else None


def resolve_default_workspace_id_sync(db, user_id: int) -> int | None:
    rows = db.scalars(
        select(Membership.workspace_id)
        .join(Workspace, Workspace.id == Membership.workspace_id)
        .where(Membership.user_id == user_id, _accepted_clause())
    ).all()
    counts: dict[int, int] = {}
    for workspace_id in rows:
        counts[int(workspace_id)] = counts.get(int(workspace_id), 0) + 1
    ids = {workspace_id for workspace_id, count in counts.items() if count == 1}
    ids.update(
        int(workspace_id)
        for workspace_id in db.scalars(select(Workspace.id).where(Workspace.owner_id == user_id)).all()
    )
    return next(iter(ids)) if len(ids) == 1 else None