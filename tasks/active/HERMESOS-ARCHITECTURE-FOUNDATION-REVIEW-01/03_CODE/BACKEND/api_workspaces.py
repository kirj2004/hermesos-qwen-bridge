"""API рабочих пространств: CRUD, членство, роли, приглашения."""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth import verify_token
from ..db import AuditLog, Membership, User, Workspace, create_db, get_engine, get_session_maker
from ..permissions import Role, has_permission

router = APIRouter()

# ── Pydantic-схемы ──────────────────────────────────────────────────────────


class WorkspaceCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    tier: str = Field(default="free")


class WorkspaceUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    tier: str | None = None


class InviteMemberRequest(BaseModel):
    email: EmailStr
    role: str = Field(default="viewer")


class UpdateMemberRoleRequest(BaseModel):
    role: str


# ── Утилиты ─────────────────────────────────────────────────────────────────


async def _get_session() -> AsyncSession:
    """Создаёт и возвращает async session."""
    import os
    db_path = os.getenv("CRM_DB_PATH", "crm_app/data/crm.db")
    await create_db(db_path)
    engine = get_engine(db_path)
    session_maker = get_session_maker(engine)
    async with session_maker() as session:
        yield session


async def get_current_user(
    request: Request,
    db: AsyncSession = Depends(_get_session),
) -> User:
    """Извлекает текущего пользователя из Authorization header."""
    auth = request.headers.get("Authorization", "")
    if not auth.startswith("Bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Требуется Bearer token",
        )
    token = auth[7:]
    try:
        payload = verify_token(token, token_type="access")
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
        ) from exc

    user = await db.get(User, int(payload["uid"]))
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Пользователь не найден",
        )
    return user


async def _get_user_role_in_workspace(
    user_id: int, workspace_id: int, db: AsyncSession
) -> str | None:
    """Возвращает роль пользователя в workspace (или None)."""
    stmt = select(Membership).where(
        Membership.user_id == user_id,
        Membership.workspace_id == workspace_id,
    )
    result = await db.execute(stmt)
    membership = result.scalar_one_or_none()
    return membership.role if membership else None


async def _check_workspace_access(
    user: User, workspace_id: int, db: AsyncSession
) -> str:
    """Проверяет доступ пользователя к workspace.

    Returns:
        Роль пользователя в workspace.

    Raises:
        HTTPException: 404 если workspace не найден.
        HTTPException: 403 если нет доступа.
    """
    workspace = await db.get(Workspace, workspace_id)
    if not workspace:
        raise HTTPException(status_code=404, detail="Workspace не найден")

    role = await _get_user_role_in_workspace(user.id, workspace_id, db)
    if not role:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Нет доступа к этому workspace",
        )
    return role


async def _log_action(
    user_id: int,
    workspace_id: int,
    action: str,
    resource: str,
    changes: dict | None,
    ip: str | None,
    db: AsyncSession,
) -> None:
    """Записывает действие в аудит-лог."""
    log = AuditLog(
        user_id=user_id,
        workspace_id=workspace_id,
        action=action,
        resource=resource,
        changes_json=json.dumps(changes, ensure_ascii=False) if changes else None,
        ip=ip,
    )
    db.add(log)


# ── Маршруты ─────────────────────────────────────────────────────────────────


@router.get("")
async def list_workspaces(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(_get_session),
):
    """Список workspace текущего пользователя."""
    stmt = select(Membership).where(Membership.user_id == current_user.id)
    result = await db.execute(stmt)
    memberships = result.scalars().all()

    workspaces = []
    for m in memberships:
        ws = await db.get(Workspace, m.workspace_id)
        if ws:
            workspaces.append({
                "id": ws.id,
                "name": ws.name,
                "tier": ws.tier,
                "role": m.role,
            })

    return workspaces


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_workspace(
    body: WorkspaceCreate,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(_get_session),
):
    """Создаёт новое workspace."""
    workspace = Workspace(
        name=body.name,
        owner_id=current_user.id,
        tier=body.tier,
    )
    db.add(workspace)
    await db.flush()

    membership = Membership(
        user_id=current_user.id,
        workspace_id=workspace.id,
        role=Role.OWNER.value,
    )
    db.add(membership)

    await _log_action(
        current_user.id, workspace.id, "create", "workspace",
        {"name": body.name, "tier": body.tier},
        request.client.host if request.client else None,
        db,
    )
    await db.commit()

    return workspace.to_dict()


@router.get("/team/{workspace_id}")
async def get_team_members(
    workspace_id: int,
    db: AsyncSession = Depends(_get_session),
    current_user: User = Depends(get_current_user),
):
    """Получить список участников workspace для команды.

    Доступ: owner или member workspace.
    """
    await _check_workspace_access(current_user, workspace_id, db)

    stmt = select(Membership).where(Membership.workspace_id == workspace_id)
    result = await db.execute(stmt)
    memberships = result.scalars().all()

    members = []
    for m in memberships:
        user_stmt = select(User).where(User.id == m.user_id)
        user_result = await db.execute(user_stmt)
        user = user_result.scalar_one_or_none()
        if user:
            members.append(
                {
                    "user_id": m.user_id,
                    "email": user.email,
                    "role": m.role,
                    "joined_at": m.invited_at.isoformat() if m.invited_at else None,
                }
            )

    return members


@router.get("/{workspace_id}")
async def get_workspace(
    workspace_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(_get_session),
):
    """Получает workspace по ID."""
    role = await _check_workspace_access(current_user, workspace_id, db)
    workspace = await db.get(Workspace, workspace_id)
    data = workspace.to_dict()
    data["my_role"] = role
    return data


@router.patch("/{workspace_id}")
async def update_workspace(
    workspace_id: int,
    body: WorkspaceUpdate,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(_get_session),
):
    """Обновляет workspace (только Owner/Admin)."""
    role = await _check_workspace_access(current_user, workspace_id, db)
    if not has_permission(role, "write", "workspace"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Недостаточно прав",
        )

    workspace = await db.get(Workspace, workspace_id)
    changes: dict[str, Any] = {}
    if body.name is not None:
        changes["name"] = {"old": workspace.name, "new": body.name}
        workspace.name = body.name
    if body.tier is not None:
        changes["tier"] = {"old": workspace.tier, "new": body.tier}
        workspace.tier = body.tier

    await _log_action(
        current_user.id, workspace_id, "update", "workspace",
        changes,
        request.client.host if request.client else None,
        db,
    )
    await db.commit()
    return workspace.to_dict()


@router.delete("/{workspace_id}")
async def delete_workspace(
    workspace_id: int,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(_get_session),
):
    """Удаляет workspace (только Owner)."""
    role = await _check_workspace_access(current_user, workspace_id, db)
    if not has_permission(role, "delete", "workspace"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Только Owner может удалить workspace",
        )

    workspace = await db.get(Workspace, workspace_id)
    await _log_action(
        current_user.id, workspace_id, "delete", "workspace",
        {"name": workspace.name},
        request.client.host if request.client else None,
        db,
    )
    await db.delete(workspace)
    await db.commit()
    return {"message": "Workspace удалён"}


# ── Членство ────────────────────────────────────────────────────────────────


@router.get("/{workspace_id}/members")
async def list_members(
    workspace_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(_get_session),
):
    """Список членов workspace."""
    await _check_workspace_access(current_user, workspace_id, db)

    stmt = select(Membership).where(Membership.workspace_id == workspace_id)
    result = await db.execute(stmt)
    memberships = result.scalars().all()

    members = []
    for m in memberships:
        user = await db.get(User, m.user_id)
        if user:
            members.append({
                "id": m.id,
                "user_id": m.user_id,
                "email": user.email,
                "role": m.role,
                "invited_at": m.invited_at.isoformat() if m.invited_at else None,
                "accepted_at": m.accepted_at.isoformat() if m.accepted_at else None,
            })

    return members


@router.post("/{workspace_id}/members", status_code=status.HTTP_201_CREATED)
async def invite_member(
    workspace_id: int,
    body: InviteMemberRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(_get_session),
):
    """Приглашает пользователя в workspace."""
    role = await _check_workspace_access(current_user, workspace_id, db)
    if not has_permission(role, "manage_members", "workspace"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Недостаточно прав для управления членами",
        )

    # Ищем пользователя по email
    stmt = select(User).where(User.email == body.email)
    result = await db.execute(stmt)
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="Пользователь не найден")

    # Проверяем, не член ли уже
    existing = await _get_user_role_in_workspace(user.id, workspace_id, db)
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Пользователь уже является членом workspace",
        )

    try:
        role_enum = Role(body.role)
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail=f"Неизвестная роль: {body.role}",
        ) from None

    membership = Membership(
        user_id=user.id,
        workspace_id=workspace_id,
        role=role_enum.value,
    )
    db.add(membership)

    await _log_action(
        current_user.id, workspace_id, "invite", "workspace",
        {"email": body.email, "role": role_enum.value},
        request.client.host if request.client else None,
        db,
    )
    await db.commit()

    return {"message": f"{body.email} приглашён в workspace"}


@router.patch("/{workspace_id}/members/{user_id}")
async def update_member_role(
    workspace_id: int,
    user_id: int,
    body: UpdateMemberRoleRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(_get_session),
):
    """Обновляет роль члена workspace."""
    role = await _check_workspace_access(current_user, workspace_id, db)
    if not has_permission(role, "manage_members", "workspace"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Недостаточно прав",
        )

    try:
        role_enum = Role(body.role)
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail=f"Неизвестная роль: {body.role}",
        ) from None

    stmt = select(Membership).where(
        Membership.user_id == user_id,
        Membership.workspace_id == workspace_id,
    )
    result = await db.execute(stmt)
    membership = result.scalar_one_or_none()
    if not membership:
        raise HTTPException(status_code=404, detail="Член не найден")

    old_role = membership.role
    membership.role = role_enum.value

    await _log_action(
        current_user.id, workspace_id, "update_role", "workspace",
        {"user_id": user_id, "old_role": old_role, "new_role": role_enum.value},
        request.client.host if request.client else None,
        db,
    )
    await db.commit()

    return {"message": "Роль обновлена"}


@router.delete("/{workspace_id}/members/{user_id}")
async def remove_member(
    workspace_id: int,
    user_id: int,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(_get_session),
):
    """Удаляет члена из workspace."""
    role = await _check_workspace_access(current_user, workspace_id, db)
    if not has_permission(role, "manage_members", "workspace"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Недостаточно прав",
        )

    stmt = select(Membership).where(
        Membership.user_id == user_id,
        Membership.workspace_id == workspace_id,
    )
    result = await db.execute(stmt)
    membership = result.scalar_one_or_none()
    if not membership:
        raise HTTPException(status_code=404, detail="Член не найден")

    # Нельзя удалить владельца
    if membership.role == Role.OWNER.value:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Нельзя удалить владельца workspace",
        )

    await _log_action(
        current_user.id, workspace_id, "remove_member", "workspace",
        {"user_id": user_id, "role": membership.role},
        request.client.host if request.client else None,
        db,
    )
    await db.delete(membership)
    await db.commit()

    return {"message": "Член удалён"}


@router.get("/{workspace_id}/audit-log")
async def get_audit_log(
    workspace_id: int,
    limit: int = 100,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(_get_session),
):
    """Аудит-лог workspace (только Owner/Admin)."""
    role = await _check_workspace_access(current_user, workspace_id, db)
    if not has_permission(role, "read", "audit_log"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Недостаточно прав",
        )

    stmt = (
        select(AuditLog)
        .where(AuditLog.workspace_id == workspace_id)
        .order_by(AuditLog.created_at.desc())
        .limit(limit)
    )
    result = await db.execute(stmt)
    logs = result.scalars().all()

    return [log.to_dict() for log in logs]
