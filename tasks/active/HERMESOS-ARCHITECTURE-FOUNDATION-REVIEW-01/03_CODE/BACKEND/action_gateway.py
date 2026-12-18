"""Action Gateway — безопасное применение рекомендаций к API маркетплейсов
(AGENT_CORE_ARCH_SPEC §4).

Поток: HITL UI «Применить» → ``POST /api/recommendations/{id}/apply``
→ статус ``applying`` → ``execute_action`` (фоновая задача FastAPI)
→ вызов клиента маркетплейса → ``applied`` / ``failed``.

Поддерживаемое действие: обновление цены (``price_update``) на Ozon и
Яндекс.Маркете. Graceful degradation: ошибка API или отсутствие ключей
не роняет фоновую задачу — статус рекомендации ``failed``, причина в
``decision_reason`` (продавец видит её в HITL UI и может решить сам,
§4.5 «Do NOT auto-retry»).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import AgentAction, AgentRecommendation, Shop
from ..shop_store import decrypt_access_data, decrypt_secret

logger = logging.getLogger(__name__)

# Типы действий, которые gateway умеет исполнять (пока один — §4.1).
SUPPORTED_ACTION_TYPES = ("price_update",)

# Маркетплейсы в БД рекомендаций; "yamarket" — фильтр из /api/recommendations.
_YAM_MARKETPLACES = ("yam", "yamarket")


class ActionPayloadError(ValueError):
    """Некорректный/неподдерживаемый action_payload рекомендации."""


class NoCredentialsError(RuntimeError):
    """У магазина нет ключей API маркетплейса."""


class MarketplaceRejectedError(RuntimeError):
    """Маркетплейс отказал в изменении: HTTP-ошибка, errors в теле или updated=false.

    Клиенты маркетплейсов (tools/*_http_client.py) на HTTP 4xx/5xx возвращают None,
    а не бросают исключение, поэтому отказ обязан распознаваться здесь. Иначе
    рекомендация ложно уходит в ``applied``.
    """


def _utcnow() -> datetime:
    """Naive UTC: SQLite не хранит tzinfo (см. CLAUDE.md)."""
    return datetime.now(UTC).replace(tzinfo=None)


def validate_payload(rec: AgentRecommendation) -> dict[str, Any]:
    """Проверяет action_payload: тип действия и старую/новую цену.

    Возвращает нормализованный payload ``{"price": float}`` или кидает
    ``ActionPayloadError``.
    """
    if rec.action_type not in SUPPORTED_ACTION_TYPES:
        raise ActionPayloadError(
            f"Неподдерживаемый тип действия: {rec.action_type!r} "
            f"(поддерживаются: {', '.join(SUPPORTED_ACTION_TYPES)})"
        )
    if rec.new_value is None or rec.new_value <= 0:
        raise ActionPayloadError(f"Некорректная новая цена: {rec.new_value!r}")
    if rec.old_value is not None and rec.old_value <= 0:
        raise ActionPayloadError(f"Некорректная старая цена: {rec.old_value!r}")
    return {"price": float(rec.new_value)}


def _get_credentials(shop: Shop) -> tuple[str, str | None]:
    """Возвращает ``(api_key, client_id)`` магазина. ``client_id`` — только Ozon.

    Кидает ``NoCredentialsError``, если основного секрета нет.
    """
    api_key = decrypt_secret(shop.api_key_encrypted) if shop.api_key_encrypted else ""
    if not api_key:
        raise NoCredentialsError(f"У магазина {shop.id} нет API-ключа")
    access = decrypt_access_data(shop) if shop.access_data_encrypted else {}
    client_id = str(access.get("client_id") or "") if isinstance(access, dict) else ""
    return api_key, client_id or None


def _format_errors(errors: list[Any]) -> str:
    """Текст ошибок из тела ответа маркетплейса: message или code, иначе как есть."""
    parts = []
    for err in errors:
        if isinstance(err, dict):
            parts.append(str(err.get("message") or err.get("code") or err))
        else:
            parts.append(str(err))
    return "; ".join(parts)


def _check_ozon_body(body: Any) -> bool:
    """Разбирает ответ Ozon /v1/product/import/prices.

    Возвращает ``price_confirmed``: True, только если каждый товар пришёл с
    ``updated=true``. Отказ (пустой ответ, errors по товару, updated=false)
    → MarketplaceRejectedError. Ответ без построчного результата (нет списка
    ``result``) — запрос принят без ошибки, но цена не подтверждена → False.
    """
    if not body:
        raise MarketplaceRejectedError("Ozon: пустой ответ или HTTP-ошибка")
    items = body.get("result") if isinstance(body, dict) else None
    if not items:
        raise MarketplaceRejectedError("Ozon: в ответе нет result")
    if not isinstance(items, list):
        return False
    confirmed = True
    for item in items:
        if not isinstance(item, dict):
            confirmed = False
            continue
        errors = item.get("errors") or []
        if errors:
            raise MarketplaceRejectedError(f"Ozon: {_format_errors(errors)}")
        if item.get("updated") is False:
            raise MarketplaceRejectedError("Ozon: цена не обновлена (updated=false)")
        if item.get("updated") is not True:
            confirmed = False
    return confirmed


def _check_yam_body(body: Any) -> bool:
    """Разбирает ответ ЯМ update-prices.

    Отказ (пустой ответ, status=ERROR, errors) → MarketplaceRejectedError.
    Успешный ответ не подтверждает цену по товару: возвращаем False.
    """
    if not body:
        raise MarketplaceRejectedError("Яндекс.Маркет: пустой ответ или HTTP-ошибка")
    if isinstance(body, dict):
        errors = body.get("errors") or []
        if body.get("status") == "ERROR" or errors:
            raise MarketplaceRejectedError(
                f"Яндекс.Маркет: {_format_errors(errors) or body.get('status')}"
            )
    return False


async def _execute_ozon(
    shop: Shop, payload: dict[str, Any], sku: str
) -> dict[str, Any]:
    """Ozon: POST /v1/product/import/prices (tools/ozon_api.py:prices)."""
    from tools.ozon_http_client import OzonHttpClient

    api_key, client_id = _get_credentials(shop)
    if not client_id:
        raise NoCredentialsError(f"У магазина {shop.id} нет client_id для Ozon")
    async with OzonHttpClient(client_id, api_key) as client:
        body = await client.post(
            "/v1/product/import/prices",
            body={"prices": [{"sku": sku, "price": payload["price"]}]},
        )
    confirmed = _check_ozon_body(body)
    return {"mock": False, "result": body, "price_confirmed": confirmed}


async def _execute_yam(
    shop: Shop, payload: dict[str, Any], sku: str
) -> dict[str, Any]:
    """Яндекс.Маркет: POST /campaigns/{campaign_id}/offer-mapping-entries/update-prices."""
    from tools.yam_http_client import YamHttpClient

    api_key, _ = _get_credentials(shop)
    access = decrypt_access_data(shop) if shop.access_data_encrypted else {}
    campaign_id = str(access.get("campaign_id") or "") if isinstance(access, dict) else ""
    if not campaign_id:
        raise NoCredentialsError(f"У магазина {shop.id} нет campaign_id для Яндекс.Маркета")
    async with YamHttpClient(api_key) as client:
        body = await client.post(
            f"/campaigns/{campaign_id}/offer-mapping-entries/update-prices",
            body={"price": payload["price"]},
        )
    confirmed = _check_yam_body(body)
    return {"mock": False, "result": body, "price_confirmed": confirmed}



def _is_sandbox() -> bool:
    """Sandbox-режим: HERMESOS_SANDBOX=1/true/yes → не вызывать API маркетплейса."""
    return os.environ.get("HERMESOS_SANDBOX", "").lower() in ("1", "true", "yes")


async def execute_action(
    recommendation: AgentRecommendation,
    db: AsyncSession,
    shop: Shop | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    """Применяет рекомендацию к API маркетплейса и обновляет статус в БД.

    Статусы: ``applying`` → ``applied`` | ``failed`` (§4.1). При успехе
    заполняет ``applied_at``, при провале — ``failed_at`` и
    ``decision_reason``. Возвращает ``{"status": ..., "error"|"result": ...}``.

    Sandbox-режим (HERMESOS_SANDBOX=1): вместо вызова API маркетплейса
    сразу переводит рекомендацию в ``applied`` с
    ``marketplace_response_json = {"sandbox": True, "status": "ok", "price_confirmed": True}``.
    Это позволяет тестировать HITL-флоу без реальных ключей API.

    FB-REC-02: ``idempotency_key`` — ключ записи ``AgentAction``, созданной в
    apply-эндпоинте. Через него gateway синхронизирует статус факта действия
    (``applying`` → ``applied``/``failed``, цены, ошибка).
    """
    rec = recommendation
    rec.status = "applying"
    rec.decided_at = _utcnow()

    if idempotency_key:
        await db.execute(
            update(AgentAction)
            .where(AgentAction.idempotency_key == idempotency_key)
            .values(status="applying")
        )
    await db.commit()

    if _is_sandbox():
        result = {"sandbox": True, "status": "ok", "price_confirmed": True}
        rec.status = "applied"
        rec.decided_at = _utcnow()
        rec.applied_at = _utcnow()
        rec.marketplace_response_json = json.dumps(result, ensure_ascii=False)
        if idempotency_key:
            await db.execute(
                update(AgentAction)
                .where(AgentAction.idempotency_key == idempotency_key)
                .values(
                    status="applied",
                    applied_at=_utcnow(),
                    applied_price=rec.new_value,
                    previous_price=rec.old_value,
                    expected_revenue_delta=rec.expected_revenue_delta,
                    expected_margin_delta=rec.expected_margin_delta,
                )
            )
        await db.commit()
        logger.info("Action Gateway: %s → applied (sandbox)", rec.recommendation_id)
        return {"status": "applied", "result": result}

    if shop is None:
        shop = (await db.execute(select(Shop).where(Shop.id == rec.shop_id))).scalar_one_or_none()
        if shop is None:
            rec.status = "failed"
            rec.decided_at = _utcnow()
            rec.decision_reason = f"Магазин {rec.shop_id} не найден"
            await db.commit()
            return {"status": "failed", "error": rec.decision_reason}

    try:
        payload = validate_payload(rec)
        if rec.marketplace == "ozon":
            result = await _execute_ozon(shop, payload, rec.sku)
        elif rec.marketplace in _YAM_MARKETPLACES:
            result = await _execute_yam(shop, payload, rec.sku)
        else:
            raise ActionPayloadError(
                f"Маркетплейс {rec.marketplace!r} не поддерживается Action Gateway"
            )
    except (ActionPayloadError, NoCredentialsError) as exc:
        rec.status = "failed"
        rec.decided_at = _utcnow()
        rec.failed_at = _utcnow()
        rec.decision_reason = str(exc)

        # Update AgentAction
        if idempotency_key:
            await db.execute(
                update(AgentAction)
                .where(AgentAction.idempotency_key == idempotency_key)
                .values(status="failed", error_message=str(exc))
            )
        await db.commit()
        logger.warning("Action Gateway: %s → failed: %s", rec.recommendation_id, exc)
        return {"status": "failed", "error": str(exc)}
    except MarketplaceRejectedError as exc:
        # Маркетплейс ответил отказом (HTTP-ошибка / errors / updated=false): цена не применена.
        rec.status = "failed"
        rec.decided_at = _utcnow()
        rec.failed_at = _utcnow()
        rec.decision_reason = str(exc)

        # Update AgentAction
        if idempotency_key:
            await db.execute(
                update(AgentAction)
                .where(AgentAction.idempotency_key == idempotency_key)
                .values(status="failed", error_message=str(exc))
            )
        await db.commit()
        logger.warning("Action Gateway: %s → failed (отказ маркетплейса): %s", rec.recommendation_id, exc)
        return {"status": "failed", "error": str(exc)}
    except Exception as exc:  # graceful degradation: API/сеть не роняют фон
        rec.status = "failed"
        rec.decided_at = _utcnow()
        rec.failed_at = _utcnow()
        rec.decision_reason = f"Ошибка API маркетплейса: {exc}"

        # Update AgentAction
        if idempotency_key:
            await db.execute(
                update(AgentAction)
                .where(AgentAction.idempotency_key == idempotency_key)
                .values(status="failed", error_message=f"Ошибка API маркетплейса: {exc}")
            )
        await db.commit()
        logger.exception("Action Gateway: %s → failed", rec.recommendation_id)
        return {"status": "failed", "error": str(exc)}

    rec.status = "applied"
    rec.decided_at = _utcnow()
    rec.applied_at = _utcnow()
    raw = result.get("result")
    if isinstance(raw, dict):
        rec.marketplace_request_id = str(raw.get("traceId") or "") or None
    rec.marketplace_response_json = json.dumps(result, ensure_ascii=False, default=str)

    # Update AgentAction
    if idempotency_key:
        await db.execute(
            update(AgentAction)
            .where(AgentAction.idempotency_key == idempotency_key)
            .values(
                status="applied",
                applied_price=rec.new_value,
                previous_price=rec.old_value,
                expected_revenue_delta=rec.expected_revenue_delta,
                expected_margin_delta=rec.expected_margin_delta,
            )
        )
    await db.commit()
    logger.info("Action Gateway: %s → applied", rec.recommendation_id)
    return {"status": "applied", "result": result}


# ── Воркер зависших действий (crash recovery) ───────────────────────────────
# Если процесс умер между ``applying`` и ``applied``/``failed`` (OOM, деплой),
# запись навсегда остаётся в ``applying`` и селлер не узнаёт результат. Воркер
# находит такие записи и повторяет (или закрывает) их.

_APPLYING = "applying"
STUCK_AFTER = timedelta(minutes=5)
RESUME_INTERVAL_SECONDS = 60
# Повтор безопасен только для АБСОЛЮТНЫХ действий: «установить цену X» даёт тот
# же результат при повторе, а дельта («+10%») задвоилась бы. Новые типы действий
# сюда добавлять только после проверки идемпотентности.
IDEMPOTENT_ACTION_TYPES = ("price_update",)
_INTERRUPTED_REASON = (
    "Применение прервано перезапуском сервера: проверьте цену в кабинете маркетплейса"
)


async def resume_stuck_actions(session_factory, *, now: datetime | None = None) -> list[str]:
    """Подхватывает рекомендации, зависшие в ``applying`` дольше ``STUCK_AFTER``.

    Идемпотентные действия (``IDEMPOTENT_ACTION_TYPES``) повторяются через
    ``execute_action``. Неидемпотентные переводятся в ``failed`` с причиной, чтобы
    селлер увидел, что результат неизвестен. Захват записи атомарный
    (``UPDATE ... WHERE status='applying' AND decided_at < cutoff``): если два
    прохода или два воркера пересеклись, действие выполнится один раз.

    Возвращает recommendation_id записей, подхваченных этим вызовом.
    """
    current = now or _utcnow()
    cutoff = current - STUCK_AFTER

    async with session_factory() as db:
        stuck_pks = (
            await db.execute(
                select(AgentRecommendation.id).where(
                    AgentRecommendation.status == _APPLYING,
                    AgentRecommendation.decided_at < cutoff,
                )
            )
        ).scalars().all()

    resumed: list[str] = []
    for pk in stuck_pks:
        async with session_factory() as db:
            claim = await db.execute(
                update(AgentRecommendation)
                .where(
                    AgentRecommendation.id == pk,
                    AgentRecommendation.status == _APPLYING,
                    AgentRecommendation.decided_at < cutoff,
                )
                .values(decided_at=current)
                .execution_options(synchronize_session=False)
            )
            await db.commit()
            if claim.rowcount != 1:
                continue  # запись уже подхвачена другим проходом или воркером

            rec = await db.get(AgentRecommendation, pk)
            if rec.action_type not in IDEMPOTENT_ACTION_TYPES:
                rec.status = "failed"
                rec.failed_at = current
                rec.decision_reason = _INTERRUPTED_REASON
                await db.commit()
                logger.warning("Action Gateway: %s закрыта как failed (прервана)", rec.recommendation_id)
            else:
                logger.warning("Action Gateway: resume зависшей рекомендации %s", rec.recommendation_id)
                await execute_action(rec, db)
            resumed.append(rec.recommendation_id)
    return resumed


async def stuck_actions_worker(session_factory, *, interval: float = RESUME_INTERVAL_SECONDS) -> None:
    """Фоновый цикл: первый проход сразу при старте (восстановление после рестарта),
    затем раз в ``interval`` секунд. Ошибка одного прохода не останавливает цикл."""
    while True:
        try:
            resumed = await resume_stuck_actions(session_factory)
            if resumed:
                logger.warning("Action Gateway: подхвачено зависших рекомендаций: %d", len(resumed))
        except Exception:
            logger.exception("Action Gateway: проход воркера зависших действий упал")
        await asyncio.sleep(interval)


def start_stuck_actions_worker(
    session_factory, *, interval: float = RESUME_INTERVAL_SECONDS
) -> asyncio.Task:
    """Запускает воркер как asyncio-задачу; отменяется на shutdown приложения."""
    return asyncio.create_task(
        stuck_actions_worker(session_factory, interval=interval),
        name="action-gateway-resume",
    )

