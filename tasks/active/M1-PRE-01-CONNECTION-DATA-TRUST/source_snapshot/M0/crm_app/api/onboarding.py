"""Онбординг WB: валидация токена и подключение магазина."""
from __future__ import annotations

import logging
import time
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import Shop, ShopStatus
from ..shop_store import save_shop

logger = logging.getLogger(__name__)

_WB_PING_URL = "https://common-api.wildberries.ru/ping"

# Rate-limit: 10 запросов в минуту на одного пользователя
# (in-memory, сброс каждые 60 сек).

_rate_limit: dict[str, list[float]] = {}
_RATELIMIT_WINDOW = 60.0
_RATELIMIT_MAX = 10


def _check_rate_limit(user_id: str) -> bool:
    """Возвращает True если лимит не превышен, False если blocked."""
    now = time.monotonic()
    window = _rate_limit.setdefault(user_id, [])
    # Срезаем старые записи
    window[:] = [t for t in window if now - t < _RATELIMIT_WINDOW]
    if len(window) >= _RATELIMIT_MAX:
        return False
    window.append(now)
    return True


def _reset_rate_limits() -> None:
    """Сброс всех rate-limit записей (вызывается в тестах)."""
    _rate_limit.clear()


async def validate_token(
    provider: str,
    token: str,
    user_id: str | None = None,
) -> dict:
    """Валидация WB-токена через /ping.

    Returns:
        {"ok": bool, "message": str, "categories": list[str] | None,
         "access_level": str | None}
    """
    if provider != "wb":
        raise HTTPException(status_code=400, detail="Неподдерживаемый провайдер")

    if not token:
        raise HTTPException(status_code=400, detail="Токен обязателен")

    if user_id and not _check_rate_limit(user_id):
        raise HTTPException(
            status_code=429,
            detail="Превышен лимит проверок (10/мин). Повторите позже.",
        )

    import httpx

    async with httpx.AsyncClient(timeout=10) as client:
        resp = await client.get(
            _WB_PING_URL,
            headers={"Authorization": f"Bearer {token}"},
        )

    if resp.status_code == 200:
        # WB не возвращает категории/уровень доступа на /ping —
        # мы храним то, что ввёл пользователь в модалке.
        return {
            "ok": True,
            "message": "Токен валиден",
            "categories": [],
            "access_level": "",
        }
    elif resp.status_code == 401:
        return {
            "ok": False,
            "message": "Неверный токен или не Базовый тип",
            "categories": [],
            "access_level": "",
        }
    else:
        logger.warning(
            "WB /ping вернул %d: %s", resp.status_code, resp.text[:200]
        )
        return {
            "ok": False,
            "message": f"Ошибка WB API: {resp.status_code}",
            "categories": [],
            "access_level": "",
        }


async def connect_shop(
    db: AsyncSession,
    user_id: str,
    token: str,
    access_level: str,
    categories: list[str],
    shop: dict | None = None,
) -> Shop:
    """Сохраняет подключённый WB-магазин в БД.

    Args:
        db: активная сессия.
        user_id: идентификатор пользователя портала.
        token: WB базовый токен (зашифровывается в api_key_encrypted).
        access_level: "read" или "read-write".
        categories: список категорий WB API (до 11).
        shop: прочие данные (shop_name, seller_id и т.п.).
    """
    access_level = (access_level or "read").lower()
    if access_level not in ("read", "read-write"):
        access_level = "read"

    # Сохраняем токен как api_key (основной секрет)
    row = await save_shop(
        db,
        user_id=user_id,
        marketplace="wb",
        api_key=token,
        shop={
            "shop_name": (shop or {}).get("shop_name"),
            "seller_id": (shop or {}).get("seller_id"),
            # Дополнительные поля сохраняем в JSON-часть access_data
            "access_level": access_level,
            "categories": categories,
            "api_token_expires_at": (
                shop.get("api_token_expires_at")
                if isinstance(shop, dict)
                else None
            ),
            "api_token_issued_at": datetime.now(UTC).isoformat(),
        },
    )

    # Расширенные поля: достаём из access_data и пишем в новые колонки
    expires_at = None
    if shop and isinstance(shop, dict):
        exp = shop.get("api_token_expires_at")
        if isinstance(exp, datetime):
            expires_at = exp
        elif isinstance(exp, str):
            try:
                expires_at = datetime.fromisoformat(exp)
            except (ValueError, TypeError):
                expires_at = None

    # Обновляем новые поля (как строки для SQLite-совместимости)
    row.api_token_access_level = access_level
    row.api_token_categories = categories
    if expires_at:
        row.api_token_expires_at = expires_at
    row.api_token_issued_at = datetime.now(UTC)

    await db.commit()
    await db.refresh(row)
    logger.info(
        "WB магазин подключён: uid=%s user=%s level=%s cats=%d expires=%s",
        row.shop_uid,
        user_id,
        access_level,
        len(categories),
        expires_at.isoformat() if expires_at else "Нет",
    )
    return row


async def check_token_expiry(db: AsyncSession, days_threshold: int = 14) -> list[dict]:
    """Находит магазины, токен которых истекает в течение days_threshold дней.

    Возвращает список dicts с user_id, shop_uid, days_left.
    """

    now = datetime.now(UTC)
    threshold = now + timedelta(days=days_threshold)

    stmt = select(
        Shop.shop_uid,
        Shop.user_id,
        Shop.api_token_expires_at,
    ).where(
        Shop.marketplace == "wb",
        Shop.status == ShopStatus.ACTIVE.value,
        Shop.api_token_expires_at.isnot(None),
        Shop.api_token_expires_at < threshold,
    )
    result = await db.execute(stmt)
    rows = result.fetchall()

    shops_to_notify: list[dict] = []
    for row in rows:
        shop_uid, user_id, expires_at = row
        if not isinstance(expires_at, datetime):
            continue
        days_left = (expires_at - now).days
        if days_left <= days_threshold:
            shops_to_notify.append({
                "user_id": user_id,
                "shop_uid": shop_uid,
                "days_left": days_left,
            })
    return shops_to_notify