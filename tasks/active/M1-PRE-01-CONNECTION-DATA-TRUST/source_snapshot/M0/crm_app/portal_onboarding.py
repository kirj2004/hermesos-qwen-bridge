"""Онбординг портала HermesOS: 5 шагов подключения магазина.

Экраны (part 17) — порядок определяется ONBOARDING_REFACTORING_PLAN.md §1.1:
11. Welcome (CTA: WB/Ozon/ЯМ)
12. Connect (инструкция + поле ввода + ping)
13. Insights (cost) — проверка готовности данных и заполнение себестоимости
14. Recommendation — показать проверяемые рекомендации из реальных данных
15. X-ray — дополнительный анализ ниши; запуск и отображение результата X-Ray

Роуты:
- POST /api/onboarding/connect → ping WB API
- POST /api/onboarding/start-xray → запуск X-ray
- GET /api/onboarding/xray-status/{task_id} → WebSocket
- GET /api/onboarding/insights/{task_id} → результат
- POST /api/onboarding/apply-action/{task_id} → применить действие
"""

from __future__ import annotations

import asyncio
import json
import os
import uuid
from datetime import UTC, datetime
from typing import Any, Literal

import httpx
from fastapi import (
    APIRouter,
    Depends,
    Header,
    HTTPException,
    Query,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from . import shop_store
from .auth import verify_token
from .db import User
from .db_context import get_db, get_session_factory
from .logging_config import get_logger
from .onboarding_instructions import get_instructions
from .progress import progress_manager
from .subscription import check_feature_access, check_shop_limit
from .sync import get_running_job, get_sync_status, run_sync, subscribe_ws, unsubscribe_ws
from .xray import run_xray, suggest_quick_wins

logger = get_logger(__name__)

router = APIRouter(prefix="/api/onboarding", tags=["onboarding"])


async def _run_sync_with_separate_session(shop_uid: str, engine: AsyncEngine) -> None:
    """Run background sync with its own session, independent of request teardown."""
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory() as sync_db:
        await run_sync(shop_uid, sync_db)


async def get_current_user(
    access_token: str | None = Query(default=None),
    authorization: str | None = Header(default=None),
    db: AsyncSession = Depends(get_db),  # noqa: B008
) -> User:
    """Извлекает текущего пользователя из access token.

    Токен берётся из query-параметра `access_token` (как в api/xray.py)
    либо из заголовка `Authorization: Bearer <token>`.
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
        payload = verify_token(token, token_type="access")  # noqa: S106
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


def owner_key(user: User) -> str:
    """Ключ владения магазинами в таблице `shops`.

    Единственная конвенция: `user_<users.id>`. Раньше ключ собирался из
    присланного клиентом `shop_id` (`user_<shop_id>`), из-за чего магазин
    нельзя было связать с реальным аккаунтом и проверить владельца.
    """
    return f"user_{user.id}"

# Хранилище задач в памяти (task_id → {status, result, error})
_tasks: dict[str, dict[str, Any]] = {}
_lock = asyncio.Lock()

# ── §14: Race detection counter ──────────────────────────────────────────────

_race_detected_count: int = 0


def _is_dev_mode() -> bool:
    """Проверяет dev-режим через env DEBUG=true."""
    return os.getenv("DEBUG", "").lower() in ("true", "1", "yes")


def _race_check() -> None:
    """§14: в dev-режиме инкремент счётчика при доступе к _tasks без lock."""
    global _race_detected_count
    if _is_dev_mode() and not _lock.locked():
        _race_detected_count += 1
        logger.info("event=race_detected_counter count=%d", _race_detected_count)


def get_race_counter() -> int:
    """§14: экспорт счётчика для тестов/мониторинга."""
    return _race_detected_count


# ── Pydantic-схемы ──────────────────────────────────────────────────────────


class ConnectRequest(BaseModel):
    shop_id: str = Field(min_length=1, max_length=100)
    api_key: str | None = None
    marketplace: str = Field(default="wb", pattern="^(wb|ozon|yam)$")
    client_id: str | None = None
    oauth_token: str | None = None
    campaign_id: str | None = None
    #: ЯМ: Business ID — обязателен при подключении по Api-Key (ACMA:).
    business_id: str | None = None
    #: Человеческое имя кабинета. Нужно для мульти-аккаунта: два магазина
    #: одного МП различимы в списке только по имени (shop_uid — технический).
    shop_name: str | None = Field(default=None, max_length=120)


class ConnectRequestMP(BaseModel):
    """Универсальный запрос подключения маркетплейса."""
    marketplace: Literal["wb", "ozon", "yam"]
    api_key: str | None = None
    client_id: str | None = None
    oauth_token: str | None = None
    business_id: str | None = None
    campaign_id: str | None = None
    shop_id: str | None = None


class MarketplaceInfo(BaseModel):
    """Метаданные маркетплейса (§14)."""
    id: str
    name: str
    description: str
    auth_fields: list[str]
    ping_method: str


class StartXRayRequest(BaseModel):
    shop_id: str = Field(min_length=1, max_length=100)


class RotateKeyRequest(BaseModel):
    """Запрос ротации ключа доступа магазина (Connect 2.0)."""

    api_key: str = Field(min_length=1, max_length=500)


class ApplyActionRequest(BaseModel):
    action_type: str = Field(min_length=1, max_length=50)
    params: dict[str, Any] | None = None
    user_id: int | None = None  # если передан — обновляем Trust Score


# ── Вспомогательные функции ─────────────────────────────────────────────────


async def _get_task(task_id: str) -> dict[str, Any]:
    _race_check()
    async with _lock:
        task = _tasks.get(task_id)
        if not task:
            raise HTTPException(status_code=404, detail="Задача не найдена")
        return task


async def _ping_wb_api(api_key: str) -> dict[str, Any]:
    """Проверяет доступность WB API простым запросом."""

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                "https://statistics-api.wildberries.ru/api/v1/supplier/sales",
                params={"dateFrom": "2026-01-01", "limit": 1},
                headers={"Authorization": api_key},
            )
            if resp.status_code == 200:
                return {"ok": True, "message": "API доступен"}
            elif resp.status_code == 401:
                return {"ok": False, "message": "Неверный API-ключ"}
            elif resp.status_code == 429:
                return {"ok": False, "message": "Превышен лимит запросов"}
            else:
                return {"ok": False, "message": f"HTTP {resp.status_code}"}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "message": str(e)}


async def _ping_ozon_api(client_id: str, api_key: str) -> dict[str, Any]:
    """Проверяет доступность Ozon Seller API через POST /v3/product/list."""

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                "https://api-seller.ozon.ru/v3/product/list",
                json={"limit": 1, "filter": {"visibility": "ALL"}},
                headers={
                    "Client-Id": client_id,
                    "Api-Key": api_key,
                    "Content-Type": "application/json",
                },
            )
            if resp.status_code == 200:
                return {"ok": True, "message": "API доступен"}
            elif resp.status_code == 401:
                return {"ok": False, "message": "Неверный Client-ID или API-ключ"}
            elif resp.status_code == 403:
                return {"ok": False, "message": "Нет доступа к товарам"}
            elif resp.status_code == 429:
                return {"ok": False, "message": "Превышен лимит запросов"}
            else:
                return {"ok": False, "message": f"HTTP {resp.status_code}"}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "message": str(e)}


async def _ping_yam_api(oauth_token: str, client_id: str, campaign_id: str) -> dict[str, Any]:
    """Проверяет доступность Яндекс.Маркет Partner API через GET /campaigns/{id}."""

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                f"https://api.partner.market.yandex.ru/campaigns/{campaign_id}",
                headers={
                    "Authorization": f'OAuth oauth_token="{oauth_token}", oauth_client_id="{client_id}"',
                },
            )
            if resp.status_code == 200:
                return {"ok": True, "message": "API доступен"}
            elif resp.status_code == 401:
                return {"ok": False, "message": "Неверный OAuth-токен или client_id"}
            elif resp.status_code == 403:
                return {"ok": False, "message": "Нет доступа к кампании"}
            elif resp.status_code == 404:
                return {"ok": False, "message": "Кампания не найдена"}
            elif resp.status_code == 429:
                return {"ok": False, "message": "Превышен лимит запросов"}
            else:
                return {"ok": False, "message": f"HTTP {resp.status_code}"}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "message": str(e)}


def _yam_campaign_ids_for_business(campaigns: Any, business_id: str) -> list[str]:
    """Return every valid campaign ID whose official business.id matches."""
    expected_business_id = str(business_id).strip()
    if not expected_business_id or not isinstance(campaigns, list):
        return []

    campaign_ids: list[str] = []
    seen: set[str] = set()
    for campaign in campaigns:
        if not isinstance(campaign, dict):
            continue
        business = campaign.get("business")
        campaign_business_id = business.get("id") if isinstance(business, dict) else None
        campaign_id = str(campaign.get("id") or "").strip()
        if str(campaign_business_id or "").strip() != expected_business_id:
            continue
        if not campaign_id.isdecimal() or int(campaign_id) <= 0 or campaign_id in seen:
            continue
        seen.add(campaign_id)
        campaign_ids.append(campaign_id)
    return campaign_ids


async def _ping_yam_api_key(api_key: str, business_id: str) -> dict[str, Any]:
    """Проверяет доступность ЯМ Partner API по Api-Key (ACMA:) — GET /v2/campaigns.

    Основной путь подключения ЯМ: Api-Key бессрочный, business_id —
    идентификатор бизнеса продавца. Тот же вызов, что и в validate-token.
    """

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                "https://api.partner.market.yandex.ru/v2/campaigns",
                headers={"Api-Key": api_key},
            )
            if resp.status_code == 200:
                campaigns = resp.json().get("campaigns", [])
                campaign_ids = _yam_campaign_ids_for_business(campaigns, business_id)
                if not campaign_ids:
                    return {
                        "ok": False,
                        "message": "У Api-Key нет доступных кампаний для указанного businessId",
                    }
                return {
                    "ok": True,
                    "message": "API доступен",
                    "campaign_id": campaign_ids[0],
                    "campaign_ids": campaign_ids,
                }
            elif resp.status_code == 401:
                return {"ok": False, "message": "Неверный Api-Key или не начинается с ACMA:"}
            elif resp.status_code == 403:
                return {"ok": False, "message": "Недостаточно прав у Api-Key"}
            elif resp.status_code == 429:
                return {"ok": False, "message": "Превышен лимит запросов"}
            else:
                return {"ok": False, "message": f"HTTP {resp.status_code}"}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "message": str(e)}


async def _ping_shop_key(shop_row: Any, api_key: str) -> dict[str, Any]:
    """Проверяет новый ключ магазина тем же ping-вызовом, что и connect.

    Используется ротацией ключа (Connect 2.0): невалидный ключ не должен
    затирать рабочий секрет, поэтому проверка идёт до записи в БД.
    Маркетплейс берётся из самой записи — клиент не может подменить его.
    """
    mp = (shop_row.marketplace or "").lower()
    if mp == "wb":
        return await _ping_wb_api(api_key)
    if mp == "ozon":
        access_data = shop_row.access_data
        client_id = str(access_data.get("client_id", "") or "")
        if not client_id:
            return {"ok": False, "message": "У магазина не сохранён Client-Id"}
        return await _ping_ozon_api(client_id, api_key)
    if mp == "yam":
        access_data = shop_row.access_data
        business_id = str(access_data.get("business_id", "") or "")
        return await _ping_yam_api_key(api_key, business_id)
    return {"ok": False, "message": f"Неизвестный маркетплейс: {mp}"}


# ── X-Ray: поддержка маркетплейсов ───────────────────────────────────────────
#: Движки X-Ray: WB (crm_app/xray.py, WBClient), ЯМ (crm_app/xray_yam.py) и Ozon (crm_app/xray_ozon.py).
XRAY_SUPPORTED_MARKETPLACES: frozenset[str] = frozenset({"wb", "yam", "ozon"})

#: Человекочитаемые названия МП для сообщений об ошибке.
MARKETPLACE_NAMES: dict[str, str] = {
    "wb": "Wildberries",
    "ozon": "Ozon",
    "yam": "Яндекс.Маркет",
}


def resolve_marketplace_secret(marketplace: str, access_data: dict[str, Any]) -> str:
    """Возвращает основной секрет магазина с учётом его маркетплейса.

    Секрет хранится под разным полем (см. ``shop_store.PRIMARY_SECRET_FIELD``):
    ``wb``/``ozon`` → ``api_key``, ``yam`` → ``oauth_token`` (туда же
    попадает Api-Key ``ACMA:`` при подключении по новому пути).
    Фолбэк на ``api_key`` — для записей, сохранённых до появления маппинга.

    Args:
        marketplace: ``wb`` | ``ozon`` | ``yam``.
        access_data: результат ``shop_store.decrypt_access_data(shop)``.

    Returns:
        Секрет или пустая строка, если его нет.
    """
    mp = (marketplace or "").lower()
    secret_field = shop_store.PRIMARY_SECRET_FIELD.get(mp, "api_key")
    return str(access_data.get(secret_field) or access_data.get("api_key") or "")


async def _run_xray_task(
    task_id: str,
    shop_id: str,
    api_key: str,
    user_id: str,
    marketplace: str = "wb",
    business_id: str = "",
    campaign_id: str = "",
    access_data: dict[str, Any] | None = None,
) -> None:
    """Фоновая задача запуска X-ray (диспетчер по маркетплейсу)."""
    from .db import XRayRun

    async with _lock:
        task = _tasks[task_id]
    task["status"] = "running"
    task["started_at"] = datetime.now(UTC).isoformat()
    task["marketplace"] = marketplace

    # Создаём запись XRayRun в БД
    session_factory = get_session_factory()
    xray_run: XRayRun | None = None
    try:
        async with session_factory() as db:
            xray_run = XRayRun(shop_id=str(shop_id), status="running")
            db.add(xray_run)
            await db.commit()
            await db.refresh(xray_run)
            task["xray_run_id"] = xray_run.id
    except Exception as db_err:  # noqa: BLE001
        logger.warning("Failed to create XRayRun: %s", db_err)

    try:
        def progress_callback(pct: int, msg: str) -> None:
            _t = asyncio.create_task(
                progress_manager.send_progress(user_id, task_id, "xray", pct, msg)
            )
            _t.add_done_callback(lambda t: t.exception() if not t.cancelled() else None)

        # Таймаут 120 секунд: WB API может бесконечно повторять запросы при 429.
        # asyncio.timeout гарантирует отмену задачи (в отличие от wait_for).
        try:
            async with asyncio.timeout(120.0):
                if marketplace == "yam":
                    from .xray_yam import run_xray_yam

                    result = await run_xray_yam(
                        shop_id,
                        api_key,
                        business_id,
                        campaign_id,
                        progress_callback,
                    )
                elif marketplace == "ozon":
                    from .xray_ozon import run_xray_ozon

                    result = await run_xray_ozon(
                        shop_id,
                        api_key,
                        str((access_data or {}).get("client_id") or ""),
                        progress_callback,
                    )
                else:
                    result = await run_xray(shop_id, api_key, progress_callback)
        except TimeoutError:
            logger.error("X-ray task %s timed out after 120s", task_id)
            raise RuntimeError("X-ray анализ превысил таймаут (120 секунд)") from None

        result_data = {
            "score": result.score,
            "problems": [
                {
                    "type": p.type,
                    "severity": p.severity,
                    "title": p.title,
                    "description": p.description,
                    "affected_skus": p.affected_skus,
                    "recommendation": p.recommendation,
                }
                for p in result.problems
            ],
            "opportunities": [
                {
                    "type": o.type,
                    "impact_rub": o.impact_rub,
                    "title": o.title,
                    "description": o.description,
                    "affected_skus": o.affected_skus,
                    "effort": o.effort,
                }
                for o in result.opportunities
            ],
            "kpi": result.kpi,
            "cards_analyzed": result.cards_analyzed,
            "errors": result.errors,
            "marketplace": getattr(result, "marketplace", marketplace),
            "impact_rub": float(getattr(result, "impact_rub", 0) or 0),
            "actions": getattr(result, "actions", []),
        }

        # Обновляем XRayRun в БД
        has_errors = bool(result_data.get("errors"))
        if xray_run is not None:
            try:
                async with session_factory() as db:
                    from sqlalchemy import select

                    run = await db.scalar(
                        select(XRayRun).where(XRayRun.id == xray_run.id)
                    )
                    if run:
                        if has_errors:
                            run.status = "failed"
                            run.error_message = "; ".join(result_data["errors"])
                        else:
                            run.status = "completed"
                        run.completed_at = datetime.now(UTC)
                        run.result_json = json.dumps(
                            result_data, ensure_ascii=False, default=str
                        )
                        await db.commit()
            except Exception as db_err:  # noqa: BLE001
                logger.warning("Failed to update XRayRun: %s", db_err)

        async with _lock:
            task["status"] = "failed" if has_errors else "completed"
            task["completed_at"] = datetime.now(UTC).isoformat()
            task["result"] = result_data

        # Отправляем завершение по WebSocket
        await progress_manager.send_complete(user_id, task_id, result_data)

    except Exception as e:
        logger.exception("X-ray task %s failed", task_id)

        # Обновляем XRayRun при ошибке
        if xray_run is not None:
            try:
                async with session_factory() as db:
                    from sqlalchemy import select

                    run = await db.scalar(
                        select(XRayRun).where(XRayRun.id == xray_run.id)
                    )
                    if run:
                        run.status = "failed"
                        run.completed_at = datetime.now(UTC)
                        run.result_json = json.dumps({"error": str(e)}, ensure_ascii=False)
                        await db.commit()
            except Exception as db_err:  # noqa: BLE001
                logger.warning("Failed to update XRayRun on error: %s", db_err)

        async with _lock:
            task["status"] = "failed"
            task["error"] = str(e)
        await progress_manager.send_error(user_id, task_id, str(e))


# ── Роуты ───────────────────────────────────────────────────────────────────


@router.post("/connect")
async def connect(
    body: ConnectRequest,
    current_user: User = Depends(get_current_user),  # noqa: B008
    db: AsyncSession = Depends(get_db),  # noqa: B008
) -> dict[str, Any]:
    """Шаг 12: Подключение магазина — ping API выбранного МП.

    Требует access token: магазин привязывается к аккаунту
    (`user_<users.id>`), а не к присланному клиентом `shop_id`.
    """
    # Лимит проверяем до внешних вызовов — не дёргаем WB/Ozon/YM API,
    # если слоты тарифа уже кончились (402 вместо ложного 400/429).
    await check_shop_limit(db, current_user.id)

    mp = body.marketplace.lower()
    if mp == "wb":
        ping_result = await _ping_wb_api(body.api_key)
    elif mp == "ozon":
        if not body.client_id:
            raise HTTPException(status_code=400, detail="client_id обязателен для Ozon")
        ping_result = await _ping_ozon_api(body.client_id, body.api_key)
    elif mp == "yam":
        # Два пути: Api-Key (ACMA:, основной) и legacy OAuth.
        if body.api_key and body.business_id:
            ping_result = await _ping_yam_api_key(body.api_key, body.business_id)
        elif body.oauth_token and body.client_id and body.campaign_id:
            ping_result = await _ping_yam_api(body.oauth_token, body.client_id, body.campaign_id)
        else:
            raise HTTPException(
                status_code=400,
                detail=(
                    "Для Яндекс.Маркет нужны api_key и business_id "
                    "(или legacy oauth_token, client_id и campaign_id)"
                ),
            )
    else:
        raise HTTPException(status_code=400, detail=f"Неизвестный маркетплейс: {mp}")

    if not ping_result["ok"]:
        raise HTTPException(status_code=400, detail=ping_result["message"])

    # Сохраняем магазин в БД (секреты шифруются внутри shop_store)
    access_data: dict[str, Any] = {"shop_id": body.shop_id}
    # Имя кабинета едет вместе с остальными полями доступа: save_shop читает
    # его оттуда и кладёт в Shop.shop_name (иначе карточка останется без имени).
    if body.shop_name and body.shop_name.strip():
        access_data["shop_name"] = body.shop_name.strip()
    secret = body.api_key or ""
    if mp == "wb":
        pass  # api_key — основной секрет
    elif mp == "ozon":
        access_data["client_id"] = body.client_id
    elif mp == "yam":
        if body.api_key and body.business_id:
            # Основной путь: Api-Key (ACMA:) + business_id.
            secret = body.api_key
            access_data["business_id"] = body.business_id
            campaign_ids = ping_result.get("campaign_ids") or [ping_result["campaign_id"]]
            access_data["campaign_ids"] = campaign_ids
            access_data["campaign_id"] = campaign_ids[0]
        else:
            secret = body.oauth_token or ""
            access_data["client_id"] = body.client_id
            access_data["campaign_id"] = body.campaign_id

    user_id = owner_key(current_user)
    # force_new: каждый подключённый кабинет — отдельная запись. Без этого
    # save_shop искал магазин по (user_id, marketplace) и второй WB-кабинет
    # затирал первый, съедая слот тарифа у одного и того же магазина.
    shop_row = await shop_store.save_shop(
        db, user_id, mp, secret, access_data, force_new=True
    )

    # Auto-sync после connect (фон)
    from .sync import _track
    _track(asyncio.ensure_future(_run_sync_with_separate_session(shop_row.shop_uid, db.bind)))

    # FB-EVT-01 writer: store_connect_succeeded — server-confirmed (after save_shop + ping ok)
    try:
        import hashlib
        import json

        from .db import SiteEvent
        session_hash = hashlib.sha256(str(shop_row.shop_uid).encode()).hexdigest()
        event = SiteEvent(
            event_name="store_connect_succeeded",
            props_json=json.dumps({"marketplace": mp, "shop_uid": shop_row.shop_uid}, ensure_ascii=False),
            session_hash=session_hash,
        )
        event_session_factory = async_sessionmaker(db.bind, expire_on_commit=False)
        async with event_session_factory() as event_db:
            event_db.add(event)
            await event_db.commit()
    except Exception:  # noqa: BLE001
        logger.warning("FB-EVT-01: store_connect_succeeded writer failed (non-blocking)")

    return {
        "shop_id": body.shop_id,
        "marketplace": mp,
        "connected": True,
        "message": ping_result["message"],
        "stored_shop_id": shop_row.shop_uid,
    }


@router.post("/shops/migrate")
async def migrate_shops(
    db: AsyncSession = Depends(get_db),  # noqa: B008
) -> dict[str, Any]:
    """§14: Одноразовая миграция старых JSON-записей магазинов в БД.

    Идемпотентна: повторный вызов пропускает уже перенесённые магазины.
    """
    stats = await shop_store.migrate_from_json(db)
    return {
        "migrated": stats["migrated"],
        "skipped": stats["skipped"],
        "message": f"Перенесено {stats['migrated']}, пропущено {stats['skipped']}",
    }


@router.get("/shops")
async def list_shops(
    current_user: User = Depends(get_current_user),  # noqa: B008
    db: AsyncSession = Depends(get_db),  # noqa: B008
    include_disconnected: bool = Query(default=False),
) -> dict[str, Any]:
    """Список подключённых магазинов текущего пользователя.

    Секреты замаскированы. Отключённые магазины скрыты по умолчанию;
    `include_disconnected=true` возвращает и их (статус `disconnected`).
    Удалённые пользователем (`deleted_at IS NOT NULL`) не возвращаются
    никогда — иначе магазин «воскресал» бы после удаления.

    Каждый магазин отдаётся вместе с полями Connect 2.0: `name`,
    `expires_at`, `sync_stage`, `last_synced_at`, `last_error`.
    """
    user_id = owner_key(current_user)
    shops = await shop_store.get_shops(
        db, user_id, include_disconnected=include_disconnected
    )
    return {"user_id": user_id, "shops": [s.to_dict() for s in shops]}


@router.get("/shops/{shop_id}")
async def get_shop(
    shop_id: str,
    current_user: User = Depends(get_current_user),  # noqa: B008
    db: AsyncSession = Depends(get_db),  # noqa: B008
) -> dict[str, Any]:
    """Детали одного магазина (Connect 2.0).

    Принимает `shop_uid` (публичный id) или числовой первичный ключ.
    Чужой магазин неотличим от несуществующего — оба 404, чтобы не
    подтверждать существование чужих записей. Удалённый магазин тоже 404:
    он скрыт из кабинета (см. `list_shops`).
    """
    shop_row = await shop_store.get_shop(db, shop_id)
    if shop_row is None or shop_row.user_id != owner_key(current_user):
        raise HTTPException(status_code=404, detail="Магазин не найден")
    if shop_row.deleted_at is not None:
        raise HTTPException(status_code=404, detail="Магазин удалён")
    return {"shop": shop_row.to_dict()}


@router.post("/shops/{shop_id}/rotate-key")
async def rotate_key(
    shop_id: str,
    body: RotateKeyRequest,
    current_user: User = Depends(get_current_user),  # noqa: B008
    db: AsyncSession = Depends(get_db),  # noqa: B008
) -> dict[str, Any]:
    """Ротация ключа доступа магазина (Connect 2.0).

    Новый ключ сначала проверяется у маркетплейса тем же ping-вызовом,
    что и при подключении, — невалидный ключ магазин не портит
    (старый секрет остаётся рабочим). Срок жизни ставится по политике МП:
    WB — 180 дней (Базовый токен), Ozon/ЯМ — бессрочно (`None`).
    """
    user_id = owner_key(current_user)
    shop_row = await shop_store.get_shop(db, shop_id)
    if shop_row is None or shop_row.user_id != user_id:
        raise HTTPException(status_code=404, detail="Магазин не найден")
    if shop_row.deleted_at is not None:
        raise HTTPException(status_code=404, detail="Магазин удалён")

    new_key = (body.api_key or "").strip()
    if not new_key:
        raise HTTPException(status_code=400, detail="api_key обязателен")

    ping_result = await _ping_shop_key(shop_row, new_key)
    if not ping_result["ok"]:
        raise HTTPException(status_code=400, detail=ping_result["message"])

    from datetime import timedelta

    #: Политика срока жизни ключа по маркетплейсу (дни); None — бессрочно.
    key_ttl_days: dict[str, int | None] = {"wb": 180, "ozon": None, "yam": None}
    ttl_days = key_ttl_days.get(shop_row.marketplace, 180)
    expires_at = (
        datetime.now(UTC) + timedelta(days=ttl_days) if ttl_days is not None else None
    )

    try:
        updated = await shop_store.rotate_shop_key(
            db, shop_row.shop_uid, user_id, new_key, expires_at=expires_at
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return {
        "ok": True,
        "shop_uid": updated.shop_uid,
        "api_key_masked": updated.masked_api_key,
        "expires_at": updated.expires_at.isoformat() if updated.expires_at else None,
        "status": updated.status,
        "message": ping_result["message"],
    }


@router.delete("/shops/{shop_uid}")
async def delete_shop(
    shop_uid: str,
    current_user: User = Depends(get_current_user),  # noqa: B008
    db: AsyncSession = Depends(get_db),  # noqa: B008
) -> dict[str, Any]:
    """Удаляет магазин из кабинета (soft-delete Connect 2.0).

    Проставляется `deleted_at` + `status='deleted'`; строка остаётся в БД —
    история X-ray и платежей не рвётся. Магазин исчезает из `list_shops`
    (фильтр `deleted_at IS NULL`) и снова появляется, если пользователь
    переподключит тот же маркетплейс (`save_shop` снимает soft-delete).
    Требует владельца: чужой shop_uid → 403, несуществующий → 404.
    """
    try:
        await shop_store.soft_delete_shop(db, shop_uid, owner_key(current_user))
    except LookupError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Магазин не найден",
        ) from exc
    except PermissionError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Магазин принадлежит другому пользователю",
        ) from exc
    return {"ok": True, "shop_uid": shop_uid}


@router.get("/marketplaces")
async def list_marketplaces() -> dict[str, Any]:
    """§14: Список поддерживаемых маркетплейсов с метаданными."""
    return {
        "marketplaces": [
            MarketplaceInfo(
                id="wb",
                name="Wildberries",
                description="Крупнейший маркетплейс России",
                auth_fields=["api_key"],
                ping_method="GET statistics-api.wildberries.ru/api/v1/supplier/sales",
            ).model_dump(),
            MarketplaceInfo(
                id="ozon",
                name="Ozon",
                description="Второй по величине маркетплейс России",
                auth_fields=["client_id", "api_key"],
                ping_method="POST api-seller.ozon.ru/v3/product/list",
            ).model_dump(),
            MarketplaceInfo(
                id="yam",
                name="Яндекс.Маркет",
                description="Маркетплейс от Яндекса",
                auth_fields=["oauth_token", "client_id", "campaign_id"],
                ping_method="GET api.partner.market.yandex.ru/campaigns/{id}",
            ).model_dump(),
        ]
    }


@router.get("/instructions/{marketplace}")
async def get_instructions_route(marketplace: str) -> dict[str, Any]:
    """Пошаговая инструкция подключения для выбранного МП."""
    try:
        steps = get_instructions(marketplace)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return {"marketplace": marketplace, "steps": steps}


@router.post("/validate-token")
async def validate_token(
    body: dict[str, Any],
    current_user: User = Depends(get_current_user),  # noqa: B008
    db: AsyncSession = Depends(get_db),  # noqa: B008
) -> dict[str, Any]:
    """Валидация WB-токена через GET /ping с rate-limit 10/мин.

    Body: {provider: str, token: str}
    """
    import time as _time
    from collections import defaultdict

    provider = body.get("provider", "")
    token = body.get("token", "")
    client_id = body.get("client_id", "")
    api_key = body.get("api_key", "")
    if provider not in ("wb", "ozon", "yam"):
        raise HTTPException(status_code=400, detail="Неподдерживаемый провайдер")
    if not token and provider == "wb":
        raise HTTPException(status_code=400, detail="Токен обязателен")
    if provider == "ozon" and (not client_id or not api_key):
        raise HTTPException(status_code=400, detail="Client ID и Api-Key обязательны")
    if provider == "yam" and not api_key:
        raise HTTPException(status_code=400, detail="Api-Key обязателен")
    if provider == "yam" and not body.get("business_id"):
        raise HTTPException(status_code=400, detail="Business ID обязателен")

    # Rate-limit: 10 запросов/мин на одного пользователя
    _rate_limit_key = f"validate_token:{current_user.id}"
    _now = _time.monotonic()
    _window = 60.0
    _max = 10

    _rl_store = getattr(validate_token, "_rate_limit_store", None)
    if _rl_store is None:
        _rl_store = defaultdict(list)
        validate_token._rate_limit_store = _rl_store

    _rl_store[_rate_limit_key] = [
        t for t in _rl_store[_rate_limit_key]
        if _now - t < _window
    ]
    if len(_rl_store[_rate_limit_key]) >= _max:
        raise HTTPException(
            status_code=429,
            detail="Превышен лимит проверок (10/мин). Повторите позже.",
        )
    _rl_store[_rate_limit_key].append(_now)

    # ЯМ: GET /v2/campaigns с заголовком Api-Key
    if provider == "yam":
        business_id = body.get("business_id", "")
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.get(
                    "https://api.partner.market.yandex.ru/v2/campaigns",                    headers={"Api-Key": api_key},
                )
        except httpx.HTTPError as exc:
            raise HTTPException(
                status_code=503,
                detail=f"Ошибка связи с Яндекс.Маркет API: {exc}",
            ) from exc

        if resp.status_code == 200:
            campaigns_data = resp.json()
            campaign_ids = _yam_campaign_ids_for_business(
                campaigns_data.get("campaigns", []), business_id,
            )
            if not campaign_ids:
                return {
                    "ok": False,
                    "message": "У Api-Key нет доступных кампаний для указанного businessId",
                    "campaigns": [],
                    "categories": [],
                    "access_level": "",
                }
            return {
                "ok": True,
                "message": "Токен валиден",
                "campaigns": [
                    {"id": campaign_id, "business_id": business_id}
                    for campaign_id in campaign_ids
                ],
                "categories": [],
                "access_level": "",
            }
        elif resp.status_code == 401:
            return {
                "ok": False,
                "message": "Неверный Api-Key или не начинается с ACMA:",
                "categories": [],
                "access_level": "",
            }
        elif resp.status_code == 403:
            return {
                "ok": False,
                "message": "Недостаточно прав",
                "categories": [],
                "access_level": "",
            }
        else:
            logger.warning("ЯМ /v2/campaigns вернул %d", resp.status_code)
            return {
                "ok": False,
                "message": f"Ошибка Яндекс.Маркет API: {resp.status_code}",
                "categories": [],
                "access_level": "",
            }

    # Ozon: POST /v3/product/list с заголовками Client-Id + Api-Key
    if provider == "ozon":
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(
                    "https://api-seller.ozon.ru/v3/product/list",
                    headers={
                        "Client-Id": client_id,
                        "Api-Key": api_key,
                    },
                    json={"limit": 1, "filter": {"visibility": "ALL"}},
                )
        except httpx.HTTPError as exc:
            raise HTTPException(
                status_code=503,
                detail=f"Ошибка связи с Ozon API: {exc}",
            ) from exc

        if resp.status_code == 200:
            return {
                "ok": True,
                "message": "Ключ валиден",
                "categories": [],
                "access_level": "",
            }
        elif resp.status_code == 401:
            return {
                "ok": False,
                "message": "Неверный Client ID или Api-Key",
                "categories": [],
                "access_level": "",
            }
        elif resp.status_code == 403:
            return {
                "ok": False,
                "message": "Недостаточно прав",
                "categories": [],
                "access_level": "",
            }
        else:
            logger.warning("Ozon /v3/product/list вернул %d", resp.status_code)
            return {
                "ok": False,
                "message": f"Ошибка Ozon API: {resp.status_code}",
                "categories": [],
                "access_level": "",
            }

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                "https://common-api.wildberries.ru/ping",
                headers={"Authorization": f"Bearer {token}"},
            )
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=503,
            detail=f"Ошибка связи с WB API: {exc}",
        ) from exc

    if resp.status_code == 200:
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
    elif resp.status_code == 429:
        # WB ограничил запросы: отдаём 400 с человеческим текстом, чтобы
        # фронт показал «подождите минуту» и заблокировал кнопку проверки.
        logger.warning("WB /ping вернул 429 (rate limit)")
        raise HTTPException(
            status_code=400,
            detail="Слишком много запросов к WB. Подождите минуту.",
        )
    else:
        logger.warning("WB /ping вернул %d", resp.status_code)
        return {
            "ok": False,
            "message": f"Ошибка WB API: {resp.status_code}",
            "categories": [],
            "access_level": "",
        }


@router.post("/update-token")
async def update_token(
    body: dict[str, Any],
    current_user: User = Depends(get_current_user),  # noqa: B008
    db: AsyncSession = Depends(get_db),  # noqa: B008
) -> dict[str, Any]:
    """Dual-key rotation: замена WB-токена с 24h overlap.

    Body: {shop_id: str, token: str, access_level: str}
    Response: {ok: bool, new_token_id: str, old_token_deprecated_at: str}
    """
    shop_uid = body.get("shop_id", "")
    new_token = body.get("token", "")
    access_level = body.get("access_level", "read")

    if not shop_uid or not new_token:
        raise HTTPException(
            status_code=400,
            detail="shop_id и token обязательны",
        )
    if access_level not in ("read", "read-write"):
        access_level = "read"

    from datetime import timedelta

    # Находим текущий магазин пользователя
    user_id = owner_key(current_user)
    shop_row = await shop_store.get_shop(db, shop_uid)
    if not shop_row or shop_row.user_id != user_id:
        raise HTTPException(status_code=404, detail="Магазин не найден")

    # Помечаем старый токен deprecated
    now = datetime.now(UTC)
    shop_row.api_token_deprecated_at = now + timedelta(hours=24)

    # Сохраняем новый токен как отдельную запись (dual-key)
    new_shop = await shop_store.save_shop(
        db,
        user_id=user_id,
        marketplace="wb",
        api_key=new_token,
        shop={
            "access_level": access_level,
            "categories": [],
            "api_token_expires_at": (now + timedelta(days=180)).isoformat(),
            "api_token_issued_at": now.isoformat(),
        },
        access_level=access_level,
        categories=[],
        api_token_expires_at=now + timedelta(days=180),
        api_token_issued_at=now,
        force_new=True,
    )

    await db.commit()
    await db.refresh(new_shop)

    return {
        "ok": True,
        "new_token_id": new_shop.shop_uid,
        "old_token_deprecated_at": shop_row.api_token_deprecated_at.isoformat(),
        "message": (
            "Токен обновлён. Старый токен будет удалён через 24 часа."
        ),
    }


@router.post("/start-xray")
async def start_xray(
    body: StartXRayRequest,
    current_user: User = Depends(get_current_user),  # noqa: B008
    db: AsyncSession = Depends(get_db),  # noqa: B008
) -> dict[str, Any]:
    """Шаг 13: Запуск X-ray анализа."""
    user_id = owner_key(current_user)

    # Извлекаем api_key из БД (секрет не передаётся с фронтенда)
    shop = await shop_store.get_shop(db, body.shop_id)
    if not shop:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Магазин не найден",
        )
    if shop.status == "disconnected":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Магазин отключён",
        )

    access_data = shop_store.decrypt_access_data(shop)
    marketplace = (shop.marketplace or "").lower()
    api_key = resolve_marketplace_secret(marketplace, access_data)
    if not api_key:
        secret_field = shop_store.PRIMARY_SECRET_FIELD.get(marketplace, "api_key")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Секрет магазина не найден (поле {secret_field}). "
                "Переподключите магазин."
            ),
        )

    # X-Ray реализован только для WB: движок ходит в WB Content/Statistics API.
    # Для Ozon/ЯМ честно сообщаем об этом вместо невнятной ошибки про токен.
    if marketplace not in XRAY_SUPPORTED_MARKETPLACES:
        mp_name = MARKETPLACE_NAMES.get(marketplace, marketplace or "неизвестный")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"X-Ray для {mp_name} пока не поддерживается. "
                "Анализ доступен для Wildberries."
            ),
        )

    # Paywall: free-тариф не может запускать X-Ray (P1 bug fix)
    await check_feature_access(db, current_user.id, "xray", raise_http=True)

    task_id = str(uuid.uuid4())

    async with _lock:
        _tasks[task_id] = {
            "task_id": task_id,
            "shop_id": body.shop_id,
            "user_id": user_id,
            "marketplace": marketplace,
            "status": "pending",
            "created_at": datetime.now(UTC).isoformat(),
        }

    # Запускаем фоновую задачу
    _task = asyncio.create_task(
        _run_xray_task(
            task_id,
            shop.shop_uid,
            api_key,
            user_id,
            marketplace,
            str(access_data.get("business_id") or ""),
            str(access_data.get("campaign_id") or ""),
            access_data,
        )
    )
    _task.add_done_callback(lambda t: t.exception() if not t.cancelled() else None)

    return {
        "task_id": task_id,
        "status": "pending",
        "message": "X-ray запущен",
    }


@router.websocket("/xray-status/{task_id}")
async def xray_status_ws(websocket: WebSocket, task_id: str) -> None:
    """WebSocket для прогресса X-ray."""
    async with _lock:
        task = _tasks.get(task_id)
    if not task:
        await websocket.close(code=4004, reason="Задача не найдена")
        return

    user_id = task.get("user_id") or f"user_{task['shop_id']}"
    await progress_manager.connect(user_id, websocket)

    try:
        # Отправляем текущий статус
        async with _lock:
            current_status = task["status"]
        await websocket.send_json({
            "type": "status",
            "task_id": task_id,
            "status": current_status,
        })

        # Держим соединение
        while True:
            try:
                data = await websocket.receive_text()
                # Можно обработать команды от клиента (cancel и т.д.)
                if data == "cancel":
                    async with _lock:
                        task["status"] = "cancelled"
                    await websocket.send_json({
                        "type": "cancelled",
                        "task_id": task_id,
                    })
                    break
            except WebSocketDisconnect:
                break
    except Exception as e:  # noqa: BLE001
        logger.warning("WS error for task %s: %s", task_id, e)
    finally:
        progress_manager.disconnect(user_id)


@router.get("/insights/{task_id}")
async def get_insights(task_id: str) -> dict[str, Any]:
    """Шаг 14: Получение результатов X-ray."""
    task = await _get_task(task_id)

    if task["status"] == "pending":
        return {"status": "pending", "message": "Задача в очереди"}
    elif task["status"] == "running":
        return {"status": "running", "message": "Анализ выполняется"}
    elif task["status"] == "failed":
        return {"status": "failed", "error": task.get("error", "Неизвестная ошибка")}
    elif task["status"] == "cancelled":
        return {"status": "cancelled", "message": "Отменено пользователем"}

    # Возвращаем результат
    result = task.get("result", {})
    return {
        "status": "completed",
        "task_id": task_id,
        "shop_id": task["shop_id"],
        "score": result.get("score", 0),
        "problems": result.get("problems", []),
        "opportunities": result.get("opportunities", []),
        "kpi": result.get("kpi", {}),
        "cards_analyzed": result.get("cards_analyzed", 0),
        "errors": result.get("errors", []),
    }


@router.post("/apply-action/{task_id}")
async def apply_action(
    task_id: str,
    body: ApplyActionRequest,
    db: AsyncSession = Depends(get_db),  # noqa: B008
) -> dict[str, Any]:
    """Шаг 15: Применение действия из рекомендаций."""
    task = await _get_task(task_id)

    if task["status"] != "completed":
        raise HTTPException(
            status_code=400,
            detail=f"Задача не завершена (статус: {task['status']})",
        )

    # Trust Score: первое действие пользователя
    trust_score = None
    if body.user_id is not None:
        from .trust_score import update_trust_score_db
        trust_score = await update_trust_score_db(db, body.user_id, "first_action")

    return {
        "task_id": task_id,
        "action_type": body.action_type,
        "applied": True,
        "message": f"Действие '{body.action_type}' применено",
        **({"trust_score": trust_score} if trust_score is not None else {}),
    }


@router.get("/quick-wins/{task_id}")
async def get_quick_wins(task_id: str) -> dict[str, Any]:
    """§14: Топ-3 действия с максимальным ROI для новичка."""
    task = await _get_task(task_id)

    if task["status"] != "completed":
        raise HTTPException(
            status_code=400,
            detail=f"Задача не завершена (статус: {task['status']})",
        )

    result = task.get("result", {})
    # Восстанавливаем XRayResult для suggest_quick_wins
    from .xray import Opportunity, Problem, XRayResult

    xray_result = XRayResult(
        score=result.get("score", 0),
        problems=[Problem(**p) for p in result.get("problems", [])],
        opportunities=[Opportunity(**o) for o in result.get("opportunities", [])],
        kpi=result.get("kpi", {}),
        cards_analyzed=result.get("cards_analyzed", 0),
        errors=result.get("errors", []),
    )

    quick_wins = suggest_quick_wins(xray_result)

    return {
        "task_id": task_id,
        "quick_wins": quick_wins,
    }


@router.get("/xray-history")
async def xray_history(
    shop_id: str,
    db: AsyncSession = Depends(get_db),  # noqa: B008
) -> dict[str, Any]:
    """§14: Список прошлых XRayRun пользователя (id, score, created_at, status)."""
    from sqlalchemy import select

    from .db import XRayRun

    stmt = (
        select(XRayRun)
        .where(XRayRun.shop_id == str(shop_id))
        .order_by(XRayRun.started_at.desc())
    )
    runs = (await db.execute(stmt)).scalars().all()

    history = []
    for run in runs:
        score = 0
        if run.result_json:
            try:
                data = json.loads(run.result_json)
                score = data.get("score", 0)
            except (json.JSONDecodeError, TypeError):
                pass
        history.append({
            "id": run.id,
            "shop_id": run.shop_id,
            "score": score,
            "status": run.status,
            "created_at": run.started_at.isoformat() if run.started_at else None,
            "completed_at": run.completed_at.isoformat() if run.completed_at else None,
        })


    return {"shop_id": str(shop_id), "history": history}


# ── Sync endpoints ───────────────────────────────────────────────────────────


@router.post("/shops/{shop_id}/sync")
async def sync_shop_endpoint(
    shop_id: str,
    db: AsyncSession = Depends(get_db),  # noqa: B008
    current_user: User = Depends(get_current_user),  # noqa: B008
) -> dict[str, Any]:
    """Запускает 5-стадийный sync pipeline для магазина (фон)."""
    from sqlalchemy import text

    result = await db.execute(
        text("SELECT * FROM shops WHERE shop_uid = :suid"),
        {"suid": shop_id},
    )
    shop = result.fetchone()
    if not shop:
        raise HTTPException(status_code=404, detail="Магазин не найден")

    # Проверяем владельца
    if shop.user_id != f"user_{current_user.id}":
        raise HTTPException(status_code=403, detail="Нет доступа к магазину")

    # Запускаем sync в фоне
    from .sync import _track
    _track(asyncio.ensure_future(_run_sync_with_separate_session(shop_id, db.bind)))

    return {"status": "started", "shop_id": shop_id}


@router.get("/shops/{shop_id}/status")
async def shop_sync_status(
    shop_id: str,
    db: AsyncSession = Depends(get_db),  # noqa: B008
    current_user: User = Depends(get_current_user),  # noqa: B008
) -> dict[str, Any]:
    """Возвращает текущий статус sync для магазина."""
    from sqlalchemy import text

    result = await db.execute(
        text("SELECT * FROM shops WHERE shop_uid = :suid"),
        {"suid": shop_id},
    )
    shop = result.fetchone()
    if not shop:
        raise HTTPException(status_code=404, detail="Магазин не найден")

    if shop.user_id != f"user_{current_user.id}":
        raise HTTPException(status_code=403, detail="Нет доступа к магазину")

    job = await get_sync_status(shop_id, db)
    if not job:
        return {
            "shop_id": shop_id,
            "status": "idle",
            "current_stage": "",
            "progress_pct": 0,
            "error": "",
            "started_at": None,
            "finished_at": None,
        }

    return job.to_dict()


@router.websocket("/ws/sync/{shop_id}")
async def sync_progress_ws(websocket: WebSocket, shop_id: str) -> None:
    """WebSocket для прогресса sync магазина."""
    await websocket.accept()

    # Подписываемся на обновления
    await subscribe_ws(shop_id, websocket)

    try:
        # Отправляем текущий статус
        job = get_running_job(shop_id)
        if job:
            await websocket.send_json({
                "type": "sync_progress",
                "shop_uid": shop_id,
                "current_stage": job.current_stage,
                "progress_pct": job.progress_pct,
                "status": job.status,
                "error": job.error,
            })

        # Держим соединение
        while True:
            try:
                await websocket.receive_text()
            except WebSocketDisconnect:
                break
    except Exception as e:  # noqa: BLE001
        logger.warning("WS sync error for %s: %s", shop_id, e)
    finally:
        await unsubscribe_ws(shop_id, websocket)