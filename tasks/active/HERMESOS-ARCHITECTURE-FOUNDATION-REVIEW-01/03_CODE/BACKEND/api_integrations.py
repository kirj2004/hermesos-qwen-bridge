"""API интеграций — GET /api/integrations.

Возвращает список всех интеграций пользователя с их статусом.
Кэш 30 секунд.
"""

from __future__ import annotations

import logging
import os
import time
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth import verify_token
from ..db import User
from ..db_context import get_db
from ..portal_onboarding import owner_key
from ..shop_store import get_shops as shop_store_get_shops

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/integrations", tags=["integrations"])

# ── Кэш ─────────────────────────────────────────────────────────────────────

_cache: dict[str, tuple[float, list[dict[str, Any]]]] = {}
CACHE_TTL = 30  # секунд


def _get_cached(key: str) -> list[dict[str, Any]] | None:
    """Возвращает кэшированный результат если он свежий."""
    if key in _cache:
        ts, data = _cache[key]
        if time.time() - ts < CACHE_TTL:
            return data
    return None


def _set_cached(key: str, data: list[dict[str, Any]]) -> None:
    """Сохраняет результат в кэш."""
    _cache[key] = (time.time(), data)


def clear_cache() -> None:
    """Очищает кэш (для тестов)."""
    _cache.clear()


# ── Auth ────────────────────────────────────────────────────────────────────


async def get_current_user(
    access_token: str | None = Query(default=None),
    authorization: str | None = Header(default=None),
    db: AsyncSession = Depends(get_db),
) -> User:
    """Извлекает текущего пользователя из access token.

    Токен берётся из query-параметра `access_token` (как в api/xray.py)
    либо из заголовка `Authorization: Bearer ***
    """
    token = access_token
    if not token and authorization and authorization.startswith("Bearer "):
        token = authorization[7:]
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Требуется access token",
        )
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


# ── Каталог интеграций ──────────────────────────────────────────────────────

INTEGRATIONS_CATALOG: list[dict[str, Any]] = [
    {
        "name": "wb",
        "title": "Wildberries",
        "category": "marketplace",
        "description": "API для работы с маркетплейсом Wildberries",
    },
    {
        "name": "ozon",
        "title": "Ozon",
        "category": "marketplace",
        "description": "API для работы с маркетплейсом Ozon",
    },
    {
        "name": "yam",
        "title": "Яндекс Маркет",
        "category": "marketplace",
        "description": "API для работы с Яндекс Маркетом",
    },
    {
        "name": "yookassa",
        "title": "ЮKassa",
        "category": "payment",
        "description": "Карта, СБП, ЮMoney",
    },
    {
        "name": "tbank",
        "title": "Т-Банк",
        "category": "payment",
        "description": "Бизнес-счета и эквайринг",
    },
    {
        "name": "yandex_oauth",
        "title": "Yandex OAuth",
        "category": "other",
        "description": "Вход через Яндекс ID",
    },
    {
        "name": "sms_ru",
        "title": "SMS.ru",
        "category": "other",
        "description": "Верификация телефона по SMS",
    },
    {
        "name": "unisender",
        "title": "Unisender",
        "category": "other",
        "description": "Email-рассылки и транзакционные письма",
    },
]


# ── Проверка статусов ───────────────────────────────────────────────────────


def _now_iso() -> str:
    """Текущее время в формате ISO-8601 (UTC, секунды)."""
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


async def _check_marketplace_status(
    db: AsyncSession, name: str, user_key: str
) -> dict[str, Any]:
    """Статус маркетплейса для магазинов ТЕКУЩЕГО владельца.

    Контракт StoreHealth (§2.1):
    - магазинов этого маркетплейса нет → ``not_connected`` (это не ошибка);
    - магазин есть и ``status=active`` → ``ok``;
    - магазин есть и ``status=error`` либо заполнен ``last_error`` →
      ``error`` (подтверждённая ошибка существующего подключения);
    - магазин есть и ``status=disconnected`` → ``not_connected``.

    Раньше функция брала ``select(Workspace).limit(1)`` — первый workspace
    в таблице, то есть чужой тенант: любой пользователь видел статус
    интеграций первого зарегистрированного. Теперь выборка идёт только по
    магазинам владельца (``Shop.user_id == user_<id>``).
    """
    shops = await shop_store_get_shops(db, user_key, include_disconnected=True)
    market_shops = [s for s in shops if s.marketplace == name]

    if not market_shops:
        return {"connected": False, "status": "not_connected", "last_check": None}

    errored = [s for s in market_shops if _shop_is_error(s)]
    if errored:
        return {
            "connected": False,
            "status": "error",
            "last_check": _now_iso(),
            "error": errored[0].last_error or "sync_error",
        }

    active = [s for s in market_shops if _shop_is_active(s)]
    if active:
        return {"connected": True, "status": "ok", "last_check": _now_iso()}

    return {"connected": False, "status": "not_connected", "last_check": None}


def _shop_is_active(shop: Any) -> bool:
    """Магазин активен: ``status`` — enum или строка ``active``."""
    status = getattr(shop, "status", None)
    value = getattr(status, "value", status)
    return value == "active"


def _shop_is_error(shop: Any) -> bool:
    """У существующего подключения подтверждённая ошибка."""
    status = getattr(shop, "status", None)
    value = getattr(status, "value", status)
    if value == "error":
        return True
    return bool(getattr(shop, "last_error", None))


async def _check_payment_status(db: AsyncSession, name: str) -> dict[str, Any]:
    """Проверяет статус платёжного провайдера."""
    # ЮKassa
    if name == "yookassa":
        # Проверяем наличие ключей ЮKassa
        from ..payment_provider import get_payment_provider

        try:
            provider = get_payment_provider("yookassa")
            if provider and hasattr(provider, "is_configured") and provider.is_configured():
                return {
                    "connected": True,
                    "status": "active",
                    "last_check": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                }
            return {
                "connected": False,
                "status": "pending",
                "last_check": None,
            }
        except Exception:  # noqa: BLE001
            return {
                "connected": False,
                "status": "not_connected",
                "last_check": None,
            }

    # Т-Банк
    if name == "tbank":
        from ..payment_provider import get_payment_provider

        try:
            provider = get_payment_provider("tbank")
            if provider and hasattr(provider, "is_configured") and provider.is_configured():
                # Проверяем test_mode
                if hasattr(provider, "test_mode") and provider.test_mode:
                    return {
                        "connected": True,
                        "status": "test_mode",
                        "last_check": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    }
                return {
                    "connected": True,
                    "status": "active",
                    "last_check": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                }
            return {
                "connected": False,
                "status": "not_connected",
                "last_check": None,
            }
        except Exception:  # noqa: BLE001
            return {
                "connected": False,
                "status": "not_connected",
                "last_check": None,
            }

    return {"connected": False, "status": "not_connected", "last_check": None}


async def _check_auth_status(name: str) -> dict[str, Any]:
    """Проверяет статус OAuth/verify/email интеграций."""
    # Yandex OAuth
    if name == "yandex_oauth":
        yandex_client_id = os.getenv("YANDEX_CLIENT_ID")
        if yandex_client_id:
            return {
                "connected": True,
                "status": "ok",
                "last_check": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            }
        return {"connected": False, "status": "not_connected", "last_check": None}

    # SMS.ru
    if name == "sms_ru":
        sms_api_key = os.getenv("SMS_RU_API_KEY")
        if sms_api_key:
            return {
                "connected": True,
                "status": "ok",
                "last_check": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            }
        return {"connected": False, "status": "not_connected", "last_check": None}

    # Unisender
    if name == "unisender":
        unisender_key = os.getenv("UNISENDER_API_KEY")
        if unisender_key:
            # Проверяем sandbox режим
            test_mode = os.getenv("UNISENDER_TEST_MODE", "false").lower() == "true"
            return {
                "connected": True,
                "status": "sandbox" if test_mode else "active",
                "last_check": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            }
        return {"connected": False, "status": "not_connected", "last_check": None}

    return {"connected": False, "status": "not_connected", "last_check": None}


# ── Endpoint ─────────────────────────────────────────────────────────────────


@router.get("")
async def get_integrations(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    """Возвращает список всех интеграций с их статусом.

    Кэш 30 секунд. Требуется access_token.
    """
    cache_key = f"integrations_{current_user.id}"

    # Проверяем кэш
    cached = _get_cached(cache_key)
    if cached is not None:
        return cached

    # Собираем статусы
    result = []
    user_key = owner_key(current_user)

    for integ in INTEGRATIONS_CATALOG:
        name = integ["name"]

        if integ["category"] == "marketplace":
            status_info = await _check_marketplace_status(db, name, user_key)
        elif integ["category"] == "payment":
            status_info = await _check_payment_status(db, name)
        else:
            status_info = await _check_auth_status(name)

        item = {
            "name": name,
            "title": integ["title"],
            "category": integ["category"],
            "description": integ.get("description", ""),
            "connected": status_info["connected"],
            "status": status_info["status"],
            "last_check": status_info["last_check"],
        }
        if status_info.get("error"):
            item["error"] = status_info["error"]
        result.append(item)

    # Сохраняем в кэш
    _set_cached(cache_key, result)

    return result


@router.get("/health")
async def health() -> dict[str, str]:
    """Health-check для integrations."""
    return {"status": "ok", "service": "integrations"}
