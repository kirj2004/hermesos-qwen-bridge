"""Async sync pipeline для подключённых магазинов (WB/Ozon/ЯМ).

5 стадий: token_check → products → orders → analytics → xray.
Прогресс пушится через WebSocket (ws_callback) и хранится в таблице sync_state.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import random
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from email.utils import parsedate_to_datetime
from typing import Any

import httpx
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)


def _portal_user_pk(owner_key: str) -> int:
    """Convert the portal tenant key (user_<id>) to users.id."""
    prefix, separator, value = owner_key.partition("_")
    if prefix != "user" or not separator or not value.isdecimal():
        raise ValueError(f"Invalid portal owner key: {owner_key!r}")
    return int(value)


def shop_access_data(shop: Any) -> dict[str, Any]:
    """Доступы магазина из единственного источника в проекте.

    Реальный ORM-объект `Shop` отдаёт `shop_access_data(shop)` (свойство,
    `crm_app/db.py`), но тестовые стабы и урезанные объекты из фоновых задач
    такого свойства не имеют. Падать здесь нельзя — стадия синка обязана
    отработать со старым контрактом. Поэтому сперва пробуем свойство, затем
    читаем `access_data_encrypted`/`api_key_encrypted` напрямую через
    `crm_app.shop_store` — тот же путь, что используют portal_onboarding и
    api/modules.
    """
    getter = getattr(shop, "access_data", None)
    if getter is not None:
        try:
            data = getter() if callable(getter) else getter
        except Exception:  # noqa: BLE001 - повреждённый секрет не роняет синк
            data = None
        if isinstance(data, dict):
            return data

    from . import shop_store

    return shop_store.decrypt_access_data(shop)

# ── Константы ───────────────────────────────────────────────────────────────

STAGES = ["token_check", "products", "orders", "analytics", "xray", "advert", "finance"]
YAM_CATALOG_PAGE_SIZE = 100
YAM_CATALOG_MAX_PAGES = 100
STAGE_WEIGHTS = {
    "token_check": 10,
    "products": 25,
    "orders": 25,
    "analytics": 20,
    "xray": 10,
    "advert": 4,
    "finance": 6,
}

# Rate limits (секунды между запросами)
RATE_LIMIT_WB = 5.0
RATE_LIMIT_OZON = 0.06
RATE_LIMIT_YAM = 0.2

# Базовые URL площадок. Те же переменные читают и клиенты
# (tools/ozon_http_client.py, tools/yam_http_client.py), поэтому тесты
# с --mock-api подменяют их на локальные моки одним флагом.
# Читаются лениво (функцией), а не константой при импорте: тест выставляет
# окружение после того, как модуль уже загружен.
def _ozon_api_base() -> str:
    return os.getenv("OZON_API_BASE_URL", "https://api-seller.ozon.ru")


def _yam_api_base() -> str:
    return os.getenv("YAM_API_BASE_URL", "https://api.partner.market.yandex.ru")

# ── Модель ──────────────────────────────────────────────────────────────────


@dataclass
class SyncJob:
    """Состояние sync-задачи."""

    shop_id: str
    shop_uid: str
    marketplace: str
    user_id: str
    stages: list[str] = field(default_factory=lambda: list(STAGES))
    current_stage: str = ""
    progress_pct: int = 0
    status: str = "idle"  # idle | syncing | active | partial | error
    error: str = ""
    started_at: datetime | None = None
    finished_at: datetime | None = None
    metadata_json: str = "{}"

    def to_dict(self) -> dict[str, Any]:
        metadata = _load_metadata(self.metadata_json)
        partial = self.status == "partial"
        last_success = metadata.get("last_success") or {}
        return {
            "shop_id": self.shop_id,
            "shop_uid": self.shop_uid,
            "marketplace": self.marketplace,
            "current_stage": self.current_stage,
            "progress_pct": self.progress_pct,
            "status": self.status,
            "error": self.error,
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "finished_at": self.finished_at.isoformat() if self.finished_at else None,
            "metadata": metadata,
            # partial: стадия упала, предыдущие стадии записаны, синк не финален.
            "failed_stage": metadata.get("failed_stage") if partial else None,
            "completed_stages": metadata.get("completed_stages", []) if partial else [],
            # None = успешного синка ещё не было (не 0, не "").
            "last_success_at": last_success.get("finished_at"),
        }


def _load_metadata(raw: str | None) -> dict[str, Any]:
    """Безопасно разбирает metadata_json; битый JSON → пустой dict."""
    try:
        data = json.loads(raw or "{}")
    except (json.JSONDecodeError, TypeError):
        return {}
    return data if isinstance(data, dict) else {}


# ── Хранилище состояния (SQLite) ────────────────────────────────────────────

_SYNC_STATE_TABLE = """
CREATE TABLE IF NOT EXISTS sync_state (
    shop_uid TEXT PRIMARY KEY,
    marketplace TEXT NOT NULL,
    user_id TEXT NOT NULL,
    current_stage TEXT DEFAULT '',
    progress_pct INTEGER DEFAULT 0,
    status TEXT DEFAULT 'idle',
    error TEXT DEFAULT '',
    started_at TEXT,
    finished_at TEXT,
    metadata_json TEXT DEFAULT '{}'
)
"""

_subscribers: dict[str, list[Any]] = {}  # shop_uid -> [WebSocket, ...]
_jobs: dict[str, SyncJob] = {}  # shop_uid -> SyncJob (in-memory)
_tasks: set[asyncio.Task] = set()  # ссылки на фоновые задачи
_lock = asyncio.Lock()


async def _ensure_table(db: AsyncSession) -> None:
    await db.execute(text(_SYNC_STATE_TABLE))
    await db.execute(text(
        """
        CREATE TABLE IF NOT EXISTS wb_finance_sync_state (
            id INTEGER PRIMARY KEY,
            shop_uid VARCHAR(32) NOT NULL,
            owner_id VARCHAR(64) NOT NULL,
            date_from VARCHAR(10) NOT NULL,
            date_to VARCHAR(10) NOT NULL,
            cursor_rrd_id INTEGER NOT NULL DEFAULT 0,
            complete BOOLEAN NOT NULL DEFAULT 0,
            error VARCHAR(300),
            updated_at DATETIME NOT NULL,
            UNIQUE(shop_uid, date_from, date_to)
        )
        """
    ))
    await db.execute(text(
        "CREATE INDEX IF NOT EXISTS ix_wb_finance_sync_state_shop_uid "
        "ON wb_finance_sync_state (shop_uid)"
    ))
    await db.execute(text(
        "CREATE INDEX IF NOT EXISTS ix_wb_finance_sync_state_owner_id "
        "ON wb_finance_sync_state (owner_id)"
    ))
    await db.commit()


async def _persist_state(db: AsyncSession, job: SyncJob) -> None:
    await db.execute(
        text(
            """
            INSERT INTO sync_state (shop_uid, marketplace, user_id, current_stage,
                                     progress_pct, status, error, started_at, finished_at,
                                     metadata_json)
            VALUES (:suid, :mp, :uid, :stage, :pct, :status, :err, :started, :finished, :meta)
            ON CONFLICT(shop_uid) DO UPDATE SET
                current_stage = :stage,
                progress_pct = :pct,
                status = :status,
                error = :err,
                started_at = :started,
                finished_at = :finished,
                metadata_json = :meta
            """
        ),
        {
            "suid": job.shop_uid,
            "mp": job.marketplace,
            "uid": job.user_id,
            "stage": job.current_stage,
            "pct": job.progress_pct,
            "status": job.status,
            "err": job.error,
            "started": job.started_at.isoformat() if job.started_at else None,
            "finished": job.finished_at.isoformat() if job.finished_at else None,
            "meta": job.metadata_json,
        },
    )
    await db.commit()


async def _load_state(db: AsyncSession, shop_uid: str) -> SyncJob | None:
    result = await db.execute(
        text(
            "SELECT * FROM sync_state WHERE shop_uid = :suid"
        ),
        {"suid": shop_uid},
    )
    row = result.fetchone()
    if not row:
        return None
    return SyncJob(
        shop_id=str(row.shop_uid),
        shop_uid=row.shop_uid,
        marketplace=row.marketplace,
        user_id=row.user_id,
        current_stage=row.current_stage or "",
        progress_pct=row.progress_pct or 0,
        status=row.status or "idle",
        error=row.error or "",
        started_at=datetime.fromisoformat(row.started_at) if row.started_at else None,
        finished_at=datetime.fromisoformat(row.finished_at) if row.finished_at else None,
        metadata_json=row.metadata_json or "{}",
    )


# ── WebSocket пуш ───────────────────────────────────────────────────────────


async def _notify_ws(job: SyncJob) -> None:
    """Отправляет прогресс всем подписчикам магазина."""
    subscribers = _subscribers.get(job.shop_uid, [])
    dead = []
    payload = json.dumps({
        "type": "sync_progress",
        "shop_uid": job.shop_uid,
        "current_stage": job.current_stage,
        "progress_pct": job.progress_pct,
        "status": job.status,
        "error": job.error,
    }, ensure_ascii=False)
    for ws in list(subscribers):
        try:
            await ws.send_text(payload)
        except Exception:  # noqa: BLE001
            dead.append(ws)
    for ws in dead:
        subscribers.remove(ws)


async def _push_progress(
    db: AsyncSession,
    job: SyncJob,
    stage: str,
    pct: int,
    ws_callback: Callable[..., Awaitable[None]] | None,
) -> None:
    job.current_stage = stage
    job.progress_pct = pct
    await _persist_state(db, job)
    if ws_callback:
        await ws_callback({
            "stage": stage,
            "progress_pct": pct,
            "status": job.status,
            "shop_uid": job.shop_uid,
        })
    await _notify_ws(job)


# ── API-клиенты ─────────────────────────────────────────────────────────────


async def _wb_request(api_key: str, method: str, url: str, **kwargs: Any) -> dict[str, Any]:
    """Запрос к WB API с rate limit и retry на 429."""
    await asyncio.sleep(RATE_LIMIT_WB)
    async with httpx.AsyncClient(timeout=30) as client:
        for attempt in range(3):
            resp = await client.request(
                method, url, headers={"Authorization": api_key}, **kwargs
            )
            if resp.status_code != 429:
                break
            # Читаем X-RateLimit-Retry или используем backoff
            retry_after = resp.headers.get("X-RateLimit-Retry")
            if retry_after:
                try:
                    wait = float(retry_after)
                except ValueError:
                    wait = 5.0
            else:
                wait = 5.0 * (2 ** attempt)
            await asyncio.sleep(wait)
    resp.raise_for_status()
    return resp.json()


# ── Retry для Ozon/ЯМ ───────────────────────────────────────────────────────
# Retry-safe: 429, 5xx и сетевые/таймаут-ошибки. Terminal: прочие 4xx
# (400/401/403/404) — повтор не поможет, отдаём сразу.
# Пауза: Retry-After (секунды или HTTP-date), иначе exponential backoff + jitter.
# Retry-After длиннее RETRY_AFTER_MAX не ждём: стадия упадёт в partial явно.

RETRY_MAX_ATTEMPTS = 4  # 1 запрос + 3 повтора
RETRY_BASE_DELAY = 1.0  # сек, база экспоненты
RETRY_MIN_DELAY = 0.5  # сек, нижняя граница любой паузы (нет busy-loop)
RETRY_MAX_DELAY = 30.0  # сек, потолок паузы без Retry-After
RETRY_AFTER_MAX = 120.0  # сек, дольше не ждём
RETRYABLE_STATUSES = frozenset({429, 500, 502, 503, 504})


async def _retry_sleep(seconds: float) -> None:
    """Пауза между повторами. Отдельная функция, чтобы тесты не спали по-настоящему."""
    await asyncio.sleep(seconds)


def parse_retry_after(value: str | None, now: datetime | None = None) -> float | None:
    """Разбирает Retry-After: delta-seconds или HTTP-date (RFC 9110).

    Возвращает секунды ожидания (>= 0) или None, если заголовка нет или он не разобран.
    """
    if value is None or not value.strip():
        return None
    raw = value.strip()
    try:
        return max(0.0, float(raw))
    except ValueError:
        pass
    try:
        when = parsedate_to_datetime(raw)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    current = now or datetime.now(UTC)
    return max(0.0, (when - current).total_seconds())


def backoff_delay(attempt: int) -> float:
    """Exponential backoff с equal jitter: пауза в [ceiling/2, ceiling]."""
    ceiling = min(RETRY_MAX_DELAY, RETRY_BASE_DELAY * (2 ** attempt))
    return max(RETRY_MIN_DELAY, ceiling / 2 + random.uniform(0, ceiling / 2))  # noqa: S311 — jitter, не криптография


async def _send_with_retry(
    send: Callable[[], Awaitable[httpx.Response]], label: str
) -> httpx.Response:
    """Выполняет запрос с повторами только для retry-safe ошибок.

    Возвращает последний ответ (terminal 4xx и исчерпанные повторы — вызывающий
    делает raise_for_status). Сетевая ошибка на последней попытке пробрасывается.
    """
    for attempt in range(RETRY_MAX_ATTEMPTS):
        is_last = attempt == RETRY_MAX_ATTEMPTS - 1
        try:
            resp = await send()
        except httpx.TransportError as exc:
            if is_last:
                raise
            delay = backoff_delay(attempt)
            logger.warning(
                "%s: сеть (%s), повтор через %.1fs [%d/%d]",
                label, type(exc).__name__, delay, attempt + 2, RETRY_MAX_ATTEMPTS,
            )
            await _retry_sleep(delay)
            continue
        if resp.status_code not in RETRYABLE_STATUSES or is_last:
            return resp
        retry_after = parse_retry_after(resp.headers.get("Retry-After"))
        if retry_after is not None and retry_after > RETRY_AFTER_MAX:
            logger.warning(
                "%s: HTTP %s, Retry-After=%.0fs длиннее лимита %.0fs — не ждём",
                label, resp.status_code, retry_after, RETRY_AFTER_MAX,
            )
            return resp
        delay = (
            max(retry_after, RETRY_MIN_DELAY)
            if retry_after is not None
            else backoff_delay(attempt)
        )
        logger.warning(
            "%s: HTTP %s, повтор через %.1fs [%d/%d]",
            label, resp.status_code, delay, attempt + 2, RETRY_MAX_ATTEMPTS,
        )
        await _retry_sleep(delay)
    raise RuntimeError("unreachable: retry loop завершается return-ом")


async def _ozon_request(client_id: str, api_key: str, method: str, url: str, **kwargs: Any) -> dict[str, Any]:
    """Запрос к Ozon API с rate limit, retry (429/5xx) и terminal 4xx."""
    await asyncio.sleep(RATE_LIMIT_OZON)
    async with httpx.AsyncClient(timeout=30) as client:
        resp = await _send_with_retry(
            lambda: client.request(
                method, url,
                headers={"Client-Id": client_id, "Api-Key": api_key},
                **kwargs,
            ),
            label=f"Ozon {method} {url}",
        )
    resp.raise_for_status()
    return resp.json()


async def _yam_request(api_key: str, method: str, url: str, **kwargs: Any) -> dict[str, Any]:
    """Запрос к ЯМ API с rate limit, retry (429/5xx) и terminal 4xx."""
    await asyncio.sleep(RATE_LIMIT_YAM)
    async with httpx.AsyncClient(timeout=30) as client:
        resp = await _send_with_retry(
            lambda: client.request(
                method, url,
                headers={"Api-Key": api_key},
                **kwargs,
            ),
            label=f"YaM {method} {url}",
        )
    resp.raise_for_status()
    return resp.json()


# ── Стадии ──────────────────────────────────────────────────────────────────


async def _stage_token_check(
    db: AsyncSession, job: SyncJob, shop: Any,
    ws_callback: Callable[..., Awaitable[None]] | None,
) -> dict[str, Any]:
    """Стадия 1: проверка токена."""
    from .portal_onboarding import resolve_marketplace_secret

    secret = resolve_marketplace_secret(job.marketplace, shop_access_data(shop))
    access_data = shop_access_data(shop)

    if job.marketplace == "wb":
        result = await _wb_request(secret, "GET", "https://common-api.wildberries.ru/ping")
        return {"ok": True, "data": result}
    elif job.marketplace == "ozon":
        client_id = access_data.get("client_id", "")
        # /v1/warehouse/list устарел (code 9 даже с живым ключом) — пингуем
        # через живой /v1/seller/info.
        result = await _ozon_request(
            client_id, secret, "POST",
            f"{_ozon_api_base()}/v1/seller/info",
        )
        return {"ok": True, "data": result}
    elif job.marketplace == "yam":
        # /v2/businesses/{id} не существует (404 даже с живым ключом) —
        # проверяем ключ на списке кампаний.
        result = await _yam_request(secret, "GET", f"{_yam_api_base()}/v2/campaigns")
        return {"ok": True, "data": result}
    return {"ok": False, "message": f"Неизвестный маркетплейс: {job.marketplace}"}


async def _fetch_wb_prices(
    api_key: str, cards: list[dict[str, Any]]
) -> dict[int, dict[str, Decimal]]:
    """Цены WB из Prices API (``discounts-prices``).

    Content API не отдаёт ``sizes[].price``, поэтому цена берётся отдельным
    методом. Лимит метода — 1 запрос в минуту на продавца, поэтому запрос
    идёт через кэширующий ``xray.fetch_prices`` (ровно один вызов на окно).
    """
    from .xray import WBClient, fetch_prices

    nm_ids = [int(c.get("nmID") or c.get("nmId") or 0) for c in cards]
    nm_ids = [nm for nm in nm_ids if nm]
    if not nm_ids:
        return {}

    try:
        async with WBClient(api_key) as client:
            # Окно лимита Prices API бывает 15 минут: ждать его внутри синка
            # нельзя — стадия висит на 10% четверть часа. Если окно закрыто,
            # пропускаем цены; уже сохранённые в БД не затираются (см. ниже).
            prices = await fetch_prices(client, nm_ids, wait_on_429=0.0)
    except Exception as exc:  # noqa: BLE001 — цены не должны ронять синк
        logger.warning("WB Prices API недоступен: %s", exc)
        return {}

    if not prices:
        logger.warning(
            "WB Prices API вернул 0 цен на %d карточек (rate limit?)", len(nm_ids)
        )
    return prices


async def _persist_wb_catalog(
    db: AsyncSession,
    shop_id: int,
    cards: list[dict[str, Any]],
    prices: dict[int, dict[str, Decimal]],
    changes: list[dict[str, Any]] | None = None,
) -> tuple[int, int]:
    """Складывает карточки WB и их цены в ``products``/``skus``.

    Идемпотентно: повторный синк обновляет название и цену, а не дублирует
    строки (уникальные ключи ``shop_id+external_id`` и ``shop_id+sku_id``).

    Args:
        changes: необязательный список, в который складываются реальные
            изменения цены (``{"nm_id", "name", "old", "new"}``). Из него
            потом рождаются события Ленты; нужен только вызывающему коду.

    Returns:
        ``(saved_products, priced_products)``.
    """
    from sqlalchemy import select

    from .db import Product, Sku

    saved = priced = 0
    now = datetime.now(UTC).replace(tzinfo=None)  # SQLite не хранит tzinfo

    for item in cards:
        nm_raw = item.get("nmID") or item.get("nmId")
        if not nm_raw:
            continue
        external_id = str(nm_raw)
        name = (item.get("title") or item.get("vendorCode") or external_id)[:500]
        quote = prices.get(int(nm_raw)) or {}
        price = quote.get("price") or Decimal("0")

        product = (
            await db.execute(
                select(Product).where(
                    Product.shop_id == shop_id, Product.external_id == external_id
                )
            )
        ).scalar_one_or_none()

        if product is None:
            product = Product(
                shop_id=shop_id,
                external_id=external_id,
                name=name,
                brand=item.get("brand") or None,
                category=item.get("subjectName") or item.get("objectName") or None,
                current_price=price,
                stock=0,
                created_at=now,
                updated_at=now,
                vendor_code=item.get("vendorCode") or None,
            )
            db.add(product)
            await db.flush()
        else:
            product.name = name
            # Цену не затираем нулём: если Prices API в этот раз не ответил,
            # оставляем прошлое значение, а не обнуляем карточку.
            if price > 0:
                old_price = Decimal(str(product.current_price or 0))
                if old_price > 0 and old_price != price and changes is not None:
                    changes.append(
                        {
                            "nm_id": int(nm_raw),
                            "name": name,
                            "old": old_price,
                            "new": price,
                        }
                    )
                product.current_price = price
            product.updated_at = now

        saved += 1
        if price > 0:
            priced += 1

        for size in item.get("sizes") or []:
            for barcode in size.get("skus") or []:
                sku_id = str(barcode)
                sku = (
                    await db.execute(
                        select(Sku).where(Sku.shop_id == shop_id, Sku.sku_id == sku_id)
                    )
                ).scalar_one_or_none()
                if sku is None:
                    db.add(
                        Sku(
                            product_id=product.id,
                            shop_id=shop_id,
                            sku_id=sku_id,
                            current_price=price,
                            stock=0,
                            created_at=now,
                            updated_at=now,
                        )
                    )
                else:
                    sku.product_id = product.id
                    # Как и у продукта: не обнуляем цену SKU, если Prices API
                    # в этот раз не ответил (429/сеть).
                    if price > 0:
                        sku.current_price = price
                    sku.updated_at = now

    await db.commit()
    return saved, priced


async def _persist_ozon_catalog(
    db: AsyncSession,
    shop_id: int,
    cards: list[Any],
) -> tuple[int, int]:
    """Складывает карточки Ozon в ``products``.

    Идемпотентно: повторный синк обновляет название и цену, а не дублирует
    строки (уникальный ключ ``shop_id+external_id``).

    Returns:
        ``(saved_products, priced_products)``.
    """
    from sqlalchemy import select

    from .db import Product

    saved = priced = 0
    now = datetime.now(UTC).replace(tzinfo=None)

    for card in cards:
        external_id = str(getattr(card, "product_id", "") or "")
        if not external_id:
            continue
        name = (getattr(card, "name", "") or external_id)[:500]
        price = getattr(card, "price", Decimal("0")) or Decimal("0")

        product = (
            await db.execute(
                select(Product).where(
                    Product.shop_id == shop_id, Product.external_id == external_id
                )
            )
        ).scalar_one_or_none()

        if product is None:
            product = Product(
                shop_id=shop_id,
                external_id=external_id,
                name=name,
                brand=getattr(card, "brand", None) or None,
                category=getattr(card, "category", None) or None,
                current_price=price,
                stock=getattr(card, "stock", 0),
                created_at=now,
                updated_at=now,
                vendor_code=getattr(card, "offer_id", "") or None,
            )
            db.add(product)
            await db.flush()
        else:
            product.name = name
            if price > 0:
                product.current_price = price
            if card.offer_id:
                product.vendor_code = card.offer_id
            product.updated_at = now

        saved += 1
        if price > 0:
            priced += 1

    await db.commit()
    return saved, priced


async def _persist_yam_catalog(
    db: AsyncSession,
    shop_id: int,
    cards: list[Any],
) -> tuple[int, int]:
    """Складывает карточки Яндекс.Маркет в ``products``.

    Идемпотентно: повторный синк обновляет название и цену, а не дублирует
    строки (уникальный ключ ``shop_id+external_id``).

    Returns:
        ``(saved_products, priced_products)``.
    """
    from sqlalchemy import select

    from .db import Product

    saved = priced = 0
    now = datetime.now(UTC).replace(tzinfo=None)

    for card in cards:
        external_id = str(getattr(card, "offer_id", "") or "")
        if not external_id:
            continue
        name = (getattr(card, "name", "") or external_id)[:500]
        price = getattr(card, "price", Decimal("0")) or Decimal("0")

        product = (
            await db.execute(
                select(Product).where(
                    Product.shop_id == shop_id, Product.external_id == external_id
                )
            )
        ).scalar_one_or_none()

        if product is None:
            product = Product(
                shop_id=shop_id,
                external_id=external_id,
                name=name,
                brand=getattr(card, "vendor", None) or None,
                category=getattr(card, "category", None) or None,
                current_price=price,
                stock=getattr(card, "stock", 0),
                created_at=now,
                updated_at=now,
                vendor_code=external_id or None,
            )
            db.add(product)
            await db.flush()
        else:
            product.name = name
            if price > 0:
                product.current_price = price
            if external_id:
                product.vendor_code = external_id
            product.updated_at = now

        saved += 1
        if price > 0:
            priced += 1

    await db.commit()
    return saved, priced


async def _stage_products(
    db: AsyncSession, job: SyncJob, shop: Any,
    ws_callback: Callable[..., Awaitable[None]] | None,
) -> dict[str, Any]:
    """Стадия 2: загрузка товаров и цен."""
    from .portal_onboarding import resolve_marketplace_secret

    secret = resolve_marketplace_secret(job.marketplace, shop_access_data(shop))
    access_data = shop_access_data(shop)

    if job.marketplace == "wb":
        result = await _wb_request(
            secret, "POST",
            "https://content-api.wildberries.ru/content/v2/get/cards/list",
            json={"settings": {"cursor": {"limit": 100}}},
        )
        cards = result.get("cards") or []
        prices = await _fetch_wb_prices(secret, cards)
        price_changes: list[dict[str, Any]] = []
        saved, priced = await _persist_wb_catalog(
            db, int(shop.id), cards, prices, changes=price_changes
        )
        return {
            "ok": True,
            "count": len(cards),
            "saved": saved,
            "priced": priced,
            "price_changes": price_changes,
            "data": result,
        }
    elif job.marketplace == "ozon":
        from .xray_ozon import parse_product_list
        client_id = access_data.get("client_id", "")
        result = await _ozon_request(
            client_id, secret, "POST",
            f"{_ozon_api_base()}/v3/product/list",
            json={"filter": {"visibility": "ALL"}, "limit": 100},
        )
        cards = parse_product_list(result)
        saved, priced = await _persist_ozon_catalog(db, int(shop.id), cards)
        return {
            "ok": True,
            "count": len(cards),
            "saved": saved,
            "priced": priced,
            "data": result,
        }
    elif job.marketplace == "yam":
        from .xray_yam import parse_offer_mappings
        business_id = access_data.get("business_id", "")
        # `limit` and `pageToken` are query parameters; POST body is optional.
        # Follow the opaque forward cursor so catalogs larger than one page are
        # not silently truncated to the vendor default.
        catalog_url = f"{_yam_api_base()}/v2/businesses/{business_id}/offer-mappings"
        offer_mappings: list[dict[str, Any]] = []
        page_token: str | None = None
        seen_page_tokens: set[str] = set()
        for page_number in range(1, YAM_CATALOG_MAX_PAGES + 1):
            params: dict[str, Any] = {"limit": YAM_CATALOG_PAGE_SIZE}
            if page_token is not None:
                params["pageToken"] = page_token
            page = await _yam_request(secret, "POST", catalog_url, params=params)
            result_data = page.get("result") if isinstance(page, dict) else None
            page_mappings = (
                result_data.get("offerMappings") if isinstance(result_data, dict) else None
            )
            if not isinstance(page_mappings, list):
                raise RuntimeError("Yandex catalog response has no offerMappings array")
            offer_mappings.extend(
                item for item in page_mappings if isinstance(item, dict)
            )
            paging = result_data.get("paging") if isinstance(result_data, dict) else None
            next_page_token = (
                paging.get("nextPageToken") if isinstance(paging, dict) else None
            )
            if not next_page_token:
                break
            next_page_token = str(next_page_token)
            if next_page_token in seen_page_tokens:
                raise RuntimeError("Yandex catalog repeated a page token")
            if page_number == YAM_CATALOG_MAX_PAGES:
                raise RuntimeError("Yandex catalog exceeded the page safety limit")
            seen_page_tokens.add(next_page_token)
            page_token = next_page_token

        result = {"result": {"offerMappings": offer_mappings}}
        cards = parse_offer_mappings(result)
        saved, priced = await _persist_yam_catalog(db, int(shop.id), cards)
        return {
            "ok": True,
            "count": len(cards),
            "saved": saved,
            "priced": priced,
            "data": result,
        }
    return {"ok": False, "message": "Пропуск"}


def _order_key(row: dict[str, Any]) -> str | None:
    """Return a safe WB order identity for source-aware deduplication.

    WB documents Statistics `srid` and Marketplace `rid` as the same order ID.
    Other IDs are namespaced by their source operation, and basket-level
    `orderUid` is deliberately excluded because several assembly tasks may
    share it. Product/date fallbacks are not unique enough to merge records.
    """
    for key in ("srid", "rid"):
        value = row.get(key)
        if value is not None and value != "":
            return f"srid:{value}"
    source_operation = str(row.get("_hermes_source_operation") or "unknown-source")
    if " | " in source_operation:
        # A joined row should not be used as a new dedupe input.
        return None
    for key in ("odid", "id", "orderId", "orderID"):
        value = row.get(key)
        if value is not None and value != "":
            return f"{source_operation}|{key}:{value}"
    return None


async def _fetch_wb_supplier_orders(api_key: str, days: int = 30) -> list[dict[str, Any]]:
    """Заказы из Statistics API (``/api/v1/supplier/orders``) — массив.

    Это источник Statistics API для заказов за окно. Его `warehouseType` не
    является достаточным признаком конкретной fulfillment-модели. Лимит WB —
    1 запрос в минуту на токен, поэтому 429 не
    считается ошибкой синка: стадия просто вернёт пустой список, а заказы
    FBS подтянет второй источник.
    """
    date_from = (datetime.now(UTC) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S")
    try:
        data = await _wb_request(
            api_key,
            "GET",
            "https://statistics-api.wildberries.ru/api/v1/supplier/orders",
            params={"dateFrom": date_from, "limit": 1000},
        )
    except httpx.HTTPStatusError as exc:
        logger.warning(            "WB supplier/orders недоступен: HTTP %s — берём только FBS-заказы",
            exc.response.status_code,
        )
        return []
    if isinstance(data, list):
        rows = data
    elif isinstance(data, dict):
        rows = data.get("orders") or data.get("data") or []
    else:
        rows = []
    return [
        {**row, "_hermes_source_operation": "GET /api/v1/supplier/orders"}
        for row in rows if isinstance(row, dict)
    ]


async def _fetch_wb_marketplace_orders(api_key: str) -> list[dict[str, Any]]:
    """Заказы WB из Marketplace API (``v3/orders``) — только сборочные FBS.

    Боевой контур требует окно дат в RFC3339 за последние 30 дней, а тестовый
    отвергает параметры дат (400 ``IncorrectParameter``). Поэтому сначала идёт
    канонический запрос с окном, а при 400/422 — повтор без дат.
    """
    base = "https://marketplace-api.wildberries.ru/api/v3/orders"
    now = datetime.now(UTC)
    window = {
        "dateFrom": (now - timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "dateTo": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "limit": 100,
        "next": 0,
    }
    try:
        payload = await _wb_request(api_key, "GET", base, params=window)
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code not in (400, 422):
            logger.warning("WB v3/orders: HTTP %s", exc.response.status_code)
            return []
        logger.warning(
            "WB v3/orders отверг окно дат (%s) — повтор без дат",
            exc.response.status_code,
        )
        payload = await _wb_request(api_key, "GET", base, params={"limit": 100, "next": 0})
    if isinstance(payload, list):
        rows = [row for row in payload if isinstance(row, dict)]
    elif isinstance(payload, dict):
        rows = [row for row in (payload.get("orders") or []) if isinstance(row, dict)]
    else:
        rows = []
    return [{**row, "_hermes_source_operation": "GET /api/v3/orders"} for row in rows]


async def _fetch_wb_supplier_sales(
    api_key: str, days: int = 90,
) -> list[dict[str, Any]]:
    """Fetch sales and returns, following WB's lastChangeDate cursor."""
    date_from = (datetime.now(UTC) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S")
    cursor = date_from
    seen: set[str] = set()
    rows_out: list[dict[str, Any]] = []

    for _ in range(100):
        payload = await _wb_request(
            api_key,
            "GET",
            "https://statistics-api.wildberries.ru/api/v1/supplier/sales",
            params={"dateFrom": cursor},
        )
        rows = payload if isinstance(payload, list) else (
            payload.get("data") or payload.get("sales") or []
            if isinstance(payload, dict) else []
        )
        if not rows:
            return rows_out
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise RuntimeError("WB supplier/sales returned an invalid payload")

        for row in rows:
            event_id = str(row.get("saleID") or row.get("srid") or "")
            if event_id and event_id in seen:
                continue
            if event_id:
                seen.add(event_id)
            sale_id = str(row.get("saleID") or "")
            rows_out.append({
                **row,
                "record_type": "return" if sale_id.startswith("R") else "sale",
                "_hermes_source_operation": "GET /api/v1/supplier/sales",
            })

        if len(rows) < 80_000:
            return rows_out
        next_cursor = str(rows[-1].get("lastChangeDate") or "")
        if not next_cursor or next_cursor == cursor:
            raise RuntimeError("WB supplier/sales pagination cursor did not advance")
        cursor = next_cursor
        await asyncio.sleep(2)

    raise RuntimeError("WB supplier/sales exceeded the 100-page safety limit")


async def _fetch_wb_orders(api_key: str) -> dict[str, Any]:
    """Fetch order records and sale/return events as separate record types.

    Statistics and Marketplace endpoints can return the same order. Merge the
    source fields and preserve both operation names so a route-specific model
    signal is not discarded by deduplication.
    """
    def merge_rows(existing: dict[str, Any], incoming: dict[str, Any]) -> dict[str, Any]:
        old_operation = existing.get("_hermes_source_operation")
        new_operation = incoming.get("_hermes_source_operation")
        operations = []
        for operation in (old_operation, new_operation):
            for item in str(operation or "").split(" | "):
                if item and item not in operations:
                    operations.append(item)
        # Keep all non-empty source fields from both responses. The more
        # specialized Marketplace response wins only when both provide a field.
        merged = {
            **existing,
            **{
                name: value for name, value in incoming.items()
                if not name.startswith("_hermes_") and value not in (None, "")
            },
        }
        if operations:
            merged["_hermes_source_operation"] = " | ".join(operations)
        return merged

    orders: list[dict[str, Any]] = []
    seen: dict[str, int] = {}
    for row in await _fetch_wb_supplier_orders(api_key):
        key = _order_key(row)
        if key is not None and key in seen:
            index = seen[key]
            orders[index] = merge_rows(orders[index], row)
        else:
            if key is not None:
                seen[key] = len(orders)
            orders.append(row)
    for row in await _fetch_wb_marketplace_orders(api_key):
        key = _order_key(row)
        if key is None or key not in seen:
            if key is not None:
                seen[key] = len(orders)
            orders.append(row)
            continue

        index = seen[key]
        orders[index] = merge_rows(orders[index], row)
    for row in orders:
        row["record_type"] = "order"

    sales_error = None
    try:
        sales = await _fetch_wb_supplier_sales(api_key)
    except Exception as exc:  # noqa: BLE001 - preserve orders if sales API fails
        logger.warning("WB supplier/sales unavailable: %s", exc)
        sales = []
        sales_error = str(exc)[:200]

    combined = orders + sales
    return {
        "orders": combined,
        "count": len(combined),
        "order_count": len(orders),
        "sales_count": sum(row.get("record_type") == "sale" for row in sales),
        "returns_count": sum(row.get("record_type") == "return" for row in sales),
        "sales_error": sales_error,
        "source": "statistics",
    }

def _first_float(row: dict[str, Any], keys: tuple[str, ...]) -> float | None:
    """Первое числовое значение по списку ключей.

    None = поля нет в ответе API. 0.0 и None различаются намеренно:
    ноль — «цена ноль», None — «источник не отдал значение» (§8.1 плана).
    """
    for key in keys:
        val = row.get(key)
        if val is None:
            continue
        with contextlib.suppress(ValueError, TypeError):
            return float(val)
    return None


async def _persist_marketplace_orders(
    db: AsyncSession,
    shop_uid: str,
    marketplace: str,
    orders: list[dict[str, Any]],
) -> int:
    """Сохраняет заказы маркетплейса в таблицу marketplace_orders.

    Upsert по (shop_uid, order_id) — повторный синк не дублирует заказы.
    """
    import json as _json

    from .db import MarketplaceOrder
    from .marketplace_fulfillment import resolve_fulfillment_model

    if not orders:
        return 0

    saved = 0
    for row in orders:
        if not isinstance(row, dict):
            continue
        record_type = str(row.get("record_type") or "order")
        order_id = None
        keys = ("saleID", "srid", "id", "orderId", "orderUid", "odid") if record_type in ("sale", "return") else (
            "id", "orderId", "orderUid", "odid", "srid"
        )
        for key in keys:
            val = row.get(key)
            if val is not None:
                order_id = str(val)
                break
        if not order_id:
            continue

        nm_id = None
        for key in ("nmId", "nmID", "nm_id"):
            val = row.get(key)
            if val is not None:
                with contextlib.suppress(ValueError, TypeError):
                    nm_id = int(val)
                break

        # Legacy price: НЕ использовать как базу прибыли. Сюда пишем только
        # priceWithDisc (база продавца) — ради совместимости старых экранов.
        # forPay и finishedPrice сюда НЕ попадают (см. FINANCIAL_ENGINE_REFACTORING_PLAN.md §8.1).
        price = 0.0
        for key in ("priceWithDisc", "price", "totalPrice", "amount"):
            val = row.get(key)
            if val is not None:
                with contextlib.suppress(ValueError, TypeError):
                    price = float(val)
                break

        # Нормализованные базы цены WB (для финансового ledger).
        # None = данных нет, 0.0 — это не то же самое.
        seller_price_basis = _first_float(row, ("priceWithDisc",))
        buyer_paid_price = _first_float(row, ("finishedPrice",))

        # priceWithDisc отсутствует в supplier-ответах (там только totalPrice).
        # Молчать нельзя: иначе строки без базы тихо попадут в расчёт.
        price_basis_status = "missing_price_basis" if seller_price_basis is None else None

        quantity = 1
        for key in ("quantity", "count", "qty"):
            val = row.get(key)
            if val is not None:
                with contextlib.suppress(ValueError, TypeError):
                    quantity = int(val)
                break

        status = None
        for key in ("status", "state", "orderStatus"):
            val = row.get(key)
            if val is not None:
                status = str(val)
                break

        order_date = None
        for key in ("date", "lastChangeDate", "createdAt", "orderDate"):
            val = row.get(key)
            if val is not None:
                try:
                    if isinstance(val, str):
                        order_date = datetime.fromisoformat(val.replace("Z", "+00:00"))
                    elif isinstance(val, datetime):
                        order_date = val
                except (ValueError, TypeError):
                    pass
                break

        # raw_data ????????? ?????? ??? ??????????????? payload ????????. ??? Ozon FBS
        # posting list ??? privacy-minimized ????? ??? customer/addressee/price/finance ??????;
        # ?????????? price basis ???? ?????????? ??? missing_price_basis, ? ?? ??? ??????? ?????.
        # Merge ??????????? ??? ??????? ???????? ???????.
        # Never mutate the caller's row: internal source metadata is needed by
        # the resolver and persistence fields after raw_data serialization.
        raw_source = dict(row)
        raw_payload = row.get("raw")
        if isinstance(raw_payload, dict):
            raw_source = {**raw_payload, **row}
            raw_source.pop("raw", None)
        raw_source.pop("_hermes_source_operation", None)
        raw_source.pop("_hermes_campaign_placement", None)
        raw = _json.dumps(raw_source, ensure_ascii=False)

        model = resolve_fulfillment_model(
            marketplace,
            raw_source,
            source_operation=row.get("_hermes_source_operation"),
            campaign_placement=row.get("_hermes_campaign_placement"),
        )

        stored_order_id = (
            f"{record_type}:{order_id}" if record_type in ("sale", "return") else order_id
        )
        existing = await db.execute(
            select(MarketplaceOrder).where(
                MarketplaceOrder.shop_uid == shop_uid,
                MarketplaceOrder.order_id == stored_order_id,
            )
        )
        existing = existing.scalar_one_or_none()
        if existing:
            existing.price = price
            existing.seller_price_basis = seller_price_basis
            existing.buyer_paid_price = buyer_paid_price
            existing.price_basis_status = price_basis_status
            existing.quantity = quantity
            existing.status = status
            existing.order_date = order_date
            existing.record_type = record_type
            existing.raw_data = raw
            existing.fulfillment_model = model.fulfillment_model
            existing.fulfillment_variant = model.fulfillment_variant
            existing.model_resolution = model.model_resolution
            existing.model_evidence = model.model_evidence
            existing.vendor_model_value = model.vendor_model_value
            existing.source_operation = model.source_operation
            existing.source_platform = model.source_platform
            existing.delivery_route = model.delivery_route
        else:
            db.add(MarketplaceOrder(
                shop_uid=shop_uid,
                marketplace=marketplace,
                order_id=stored_order_id,
                nm_id=nm_id,
                price=price,
                seller_price_basis=seller_price_basis,
                buyer_paid_price=buyer_paid_price,
                price_basis_status=price_basis_status,
                quantity=quantity,
                status=status,
                order_date=order_date,
                record_type=record_type,
                raw_data=raw,
                fulfillment_model=model.fulfillment_model,
                fulfillment_variant=model.fulfillment_variant,
                model_resolution=model.model_resolution,
                model_evidence=model.model_evidence,
                vendor_model_value=model.vendor_model_value,
                source_operation=model.source_operation,
                source_platform=model.source_platform,
                delivery_route=model.delivery_route,
            ))
        saved += 1

    await db.commit()
    return saved


async def _stage_orders(
    db: AsyncSession, job: SyncJob, shop: Any,
    ws_callback: Callable[..., Awaitable[None]] | None,
) -> dict[str, Any]:
    """Стадия 3: загрузка заказов (последние 30 дней)."""
    from .portal_onboarding import resolve_marketplace_secret

    secret = resolve_marketplace_secret(job.marketplace, shop_access_data(shop))
    access_data = shop_access_data(shop)

    if job.marketplace == "wb":
        result = await _fetch_wb_orders(secret)
        orders = result.get("orders", [])
        # Сохраняем заказы в marketplace_orders
        saved = await _persist_marketplace_orders(db, job.shop_uid, "wb", orders)
        return {
            "ok": True,
            "count": len(orders),
            "saved": saved,
            "orders_count": result.get("order_count", 0),
            "sales_count": result.get("sales_count", 0),
            "returns_count": result.get("returns_count", 0),
            "sales_error": result.get("sales_error"),
            "data": result,
        }
    elif job.marketplace == "ozon":
        from tools.ozon_api import fetch_orders as fetch_ozon_orders
        from tools.ozon_http_client import OzonHttpClient

        client_id = access_data.get("client_id", "")
        if not client_id or not secret:
            return {"ok": False, "message": "Нет client_id или api_key Ozon"}
        date_from = (datetime.now(UTC) - timedelta(days=30)).strftime("%Y-%m-%d")
        orders = await fetch_ozon_orders(
            date_from, client=OzonHttpClient(client_id=client_id, api_key=secret),
        )
        saved = await _persist_marketplace_orders(db, job.shop_uid, "ozon", orders)
        return {"ok": True, "count": len(orders), "saved": saved}
    elif job.marketplace == "yam":
        from tools.yam_api import fetch_business_orders_since
        from tools.yam_http_client import YamHttpClient

        business_id = str(access_data.get("business_id") or "")
        if not business_id or not secret:
            return {"ok": False, "message": "Нет business_id или api_key Яндекс Маркета"}
        campaign_ids = access_data.get("campaign_ids")
        if campaign_ids is None:
            legacy_campaign_id = access_data.get("campaign_id")
            campaign_ids = [legacy_campaign_id] if legacy_campaign_id else None
        elif isinstance(campaign_ids, (str, int)):
            campaign_ids = [campaign_ids]
        date_from = (datetime.now(UTC) - timedelta(days=30)).strftime("%Y-%m-%d")
        orders = await fetch_business_orders_since(
            date_from,
            business_id,
            campaign_ids=campaign_ids,
            client=YamHttpClient(api_key=secret),
        )
        saved = await _persist_marketplace_orders(db, job.shop_uid, "yam", orders)
        return {"ok": True, "count": len(orders), "saved": saved}
    return {"ok": False, "message": "Пропуск"}




# Finance bootstrap and page budget; state persists the continuation cursor.
FINANCE_REPORT_MAX_AGE_H = 23.0
FINANCE_FIRST_LOAD_DAYS = 30
FINANCE_MAX_PAGES = 40
FINANCE_STAGE_BUDGET_SEC = 300  # одна итерация не дольше 5 мин — uvicorn не блокируется
FINANCE_CHECKPOINT_TIMEOUT_SEC = 120


@dataclass(frozen=True)
class FinanceAuditBounds:
    """Strict limits for the isolated M0 finance-stage audit harness."""

    date_from: str
    date_to: str
    page_size: int = 100
    max_pages: int = 2
    max_response_bytes: int = 512_000
    budget_seconds: int = 180

    def __post_init__(self) -> None:
        try:
            start = date.fromisoformat(self.date_from)
            end = date.fromisoformat(self.date_to)
        except ValueError as exc:
            raise ValueError("Audit dates must use YYYY-MM-DD.") from exc
        today = datetime.now(UTC).date()
        if start > end or (end - start).days >= 7:
            raise ValueError("Audit window must be between one and seven days.")
        if end >= today or end < today - timedelta(days=30):
            raise ValueError("Audit window must be closed and within the last 30 days.")
        if not 1 <= self.page_size <= 100:
            raise ValueError("Audit page size must be from 1 through 100 rows.")
        if not 1 <= self.max_pages <= 2:
            raise ValueError("Audit page count must be from 1 through 2.")
        if not 1 <= self.max_response_bytes <= 512_000:
            raise ValueError("Audit response byte cap must be from 1 through 512000 bytes.")
        if not 60 <= self.budget_seconds <= 180:
            raise ValueError("Audit time budget must be from 60 through 180 seconds.")


def _project_wb_finance_rows_for_audit(
    rows: list[dict[str, Any]], start_sequence: int,
) -> tuple[list[dict[str, Any]], int]:
    """Keep only normalized, non-identifying fields needed by the M0 summary audit."""
    projected: list[dict[str, Any]] = []
    sequence = start_sequence
    allowed_numeric_fields = (
        "retailAmount",
        "quantity",
        "returnAmount",
        "forPay",
        "deduction",
    )

    def safe_number(value: Any) -> str | None:
        if value is None or isinstance(value, bool):
            return None
        try:
            number = Decimal(str(value))
        except Exception:  # noqa: BLE001 - malformed upstream fields become unknown
            return None
        return str(number) if number.is_finite() else None

    def safe_date(value: Any) -> str | None:
        if value is None:
            return None
        try:
            return date.fromisoformat(str(value)[:10]).isoformat()
        except ValueError:
            return None

    for row in rows:
        if not isinstance(row, dict):
            continue
        sequence += 1
        raw_type = row.get("docTypeName")
        normalized_type = raw_type.strip().casefold() if isinstance(raw_type, str) else ""
        doc_type = (
            "Продажа" if normalized_type == "продажа"
            else "Возврат" if normalized_type == "возврат"
            else "Прочее"
        )
        safe_row: dict[str, Any] = {
            "rrdId": sequence,
            "docTypeName": doc_type,
            "rrDate": safe_date(row.get("rrDate")),
            "saleDt": safe_date(row.get("saleDt")),
        }
        safe_row.update({name: safe_number(row.get(name)) for name in allowed_numeric_fields})
        projected.append(safe_row)
    return projected, sequence


async def _finance_needs_refresh(
    db: AsyncSession, shop_uid: str, date_from: str, date_to: str,
) -> bool:
    """Compatibility helper: detect missing or older-than-daily finance rows."""
    from sqlalchemy import func

    from .db import WbFinanceReport

    result = await db.execute(
        select(func.count(WbFinanceReport.id), func.max(WbFinanceReport.updated_at))
        .where(
            WbFinanceReport.shop_uid == shop_uid,
            WbFinanceReport.date_from == date_from,
            WbFinanceReport.date_to == date_to,
        )
    )
    count, updated_at = result.one()
    if not count or updated_at is None:
        return True
    if updated_at.tzinfo is None:
        updated_at = updated_at.replace(tzinfo=UTC)
    age_hours = (datetime.now(UTC) - updated_at).total_seconds() / 3600
    return age_hours >= FINANCE_REPORT_MAX_AGE_H


async def _finance_last_loaded_to(db: AsyncSession, shop_uid: str) -> str | None:
    """Return the greatest persisted report end date (legacy callers)."""
    from sqlalchemy import func

    from .db import WbFinanceReport

    result = await db.execute(
        select(func.max(WbFinanceReport.date_to))
        .where(
            WbFinanceReport.shop_uid == shop_uid,
            WbFinanceReport.date_to.is_not(None),
        )
    )
    return result.scalar_one_or_none()


async def _stage_advert(
    db: AsyncSession, job: SyncJob, shop: Any,
    ws_callback: Callable[..., Awaitable[None]] | None,
) -> dict[str, Any]:
    """Replace the recent advertising window after a complete successful fetch."""
    if job.marketplace != "wb":
        return {"ok": True, "skipped": True, "message": "Advert API only supports WB"}

    from tools.advert_api import fetch_advert_costs_async

    from .db import AdvertCost
    from .portal_onboarding import resolve_marketplace_secret

    secret = resolve_marketplace_secret(job.marketplace, shop_access_data(shop))
    now = datetime.now(UTC)
    date_to = now.strftime("%Y-%m-%d")
    date_from = (now - timedelta(days=30)).strftime("%Y-%m-%d")

    try:
        owner_pk = _portal_user_pk(job.user_id)
        costs = await fetch_advert_costs_async(date_from, date_to, token=secret, raise_on_error=True)
    except Exception as exc:  # noqa: BLE001 - do not delete data on API errors
        logger.warning("Advert API unavailable for %s: %s", job.shop_uid, exc)
        return {"ok": True, "skipped": True, "message": str(exc)[:200]}

    from sqlalchemy import delete

    await db.execute(
        delete(AdvertCost).where(
            AdvertCost.user_id == owner_pk,
            AdvertCost.shop_uid == job.shop_uid,
            AdvertCost.date >= date_from,
            AdvertCost.date <= date_to,
        )
    )
    for cost in costs:
        db.add(AdvertCost(
            user_id=owner_pk,
            shop_uid=job.shop_uid,
            date=cost["date"],
            campaign_id=int(cost["advertId"]),
            spend=float(cost["sum"]),
            views=int(cost["views"]),
            clicks=int(cost["clicks"]),
        ))
    await db.commit()
    return {"ok": True, "count": len(costs), "period": {"from": date_from, "to": date_to}}


async def _persist_finance_rows(
    db: AsyncSession,
    job: SyncJob,
    rows: list[dict[str, Any]],
    date_from: str,
    date_to: str,
    period: str = "weekly",
    retain_raw_data: bool = True,
) -> int:
    """Idempotently upsert a finance page; partial periods remain hidden."""
    from .db import WbFinanceReport, finance_row_key, parse_finance_row

    if not rows:
        return 0
    result = await db.execute(
        select(WbFinanceReport).where(
            WbFinanceReport.shop_uid == job.shop_uid,
            WbFinanceReport.owner_id == job.user_id,
            WbFinanceReport.date_from == date_from,
            WbFinanceReport.date_to == date_to,
        )
    )
    by_key = {
        finance_row_key(row.to_dict()): row
        for row in result.scalars().all()
    }
    inserted = 0
    for raw in rows:
        if not isinstance(raw, dict):
            continue
        key = finance_row_key(raw)
        row = by_key.get(key)
        values = parse_finance_row(raw)
        try:
            values["report_id"] = int(raw["reportId"]) if raw.get("reportId") is not None else None
        except (TypeError, ValueError):
            values["report_id"] = None
        if row is None:
            row = WbFinanceReport(
                shop_uid=job.shop_uid,
                owner_id=job.user_id,
                marketplace=job.marketplace,
                date_from=date_from,
                date_to=date_to,
                period=period,
                report_id=values.get("report_id"),
                raw_data=(json.dumps(raw, ensure_ascii=False) if retain_raw_data else None),
            )
            db.add(row)
            by_key[key] = row
            inserted += 1
        for name, value in values.items():
            setattr(row, name, value)
        row.report_id = values.get("report_id")
        row.date_from = date_from
        row.date_to = date_to
        row.period = period
        row.raw_data = json.dumps(raw, ensure_ascii=False) if retain_raw_data else None
        row.updated_at = datetime.now(UTC)
    await db.commit()
    return inserted


async def _stage_finance(
    db: AsyncSession, job: SyncJob, shop: Any,
    ws_callback: Callable[..., Awaitable[None]] | None,
    *,
    audit_bounds: FinanceAuditBounds | None = None,
) -> dict[str, Any]:
    """Fetch finance pages with a durable rrdId cursor and completion state."""
    if job.marketplace != "wb":
        return {"ok": True, "skipped": True, "message": "Finance API only supports WB"}

    from tools import wb_api

    from .db import WbFinanceSyncState
    from .portal_onboarding import resolve_marketplace_secret

    token = resolve_marketplace_secret(job.marketplace, shop_access_data(shop))
    if not token:
        return {"ok": True, "skipped": True, "message": "Missing shop token"}

    now = datetime.now(UTC)
    last_closed_day = (now - timedelta(days=1)).strftime("%Y-%m-%d")
    state = None
    if audit_bounds is not None:
        date_from, date_to = audit_bounds.date_from, audit_bounds.date_to
        existing = await db.scalar(
            select(WbFinanceSyncState.id).where(
                WbFinanceSyncState.shop_uid == job.shop_uid,
                WbFinanceSyncState.owner_id == job.user_id,
                WbFinanceSyncState.date_from == date_from,
                WbFinanceSyncState.date_to == date_to,
            )
        )
        if existing is not None:
            raise RuntimeError("An audit finance period already exists in this isolated database.")
    else:
        result = await db.execute(
            select(WbFinanceSyncState)
            .where(
                WbFinanceSyncState.shop_uid == job.shop_uid,
                WbFinanceSyncState.owner_id == job.user_id,
                WbFinanceSyncState.complete.is_(False),
            )
            .order_by(WbFinanceSyncState.date_from)
            .limit(1)
        )
        state = result.scalar_one_or_none()

        if state is not None:
            date_from, date_to = state.date_from, state.date_to
        else:
            result = await db.execute(
                select(WbFinanceSyncState)
                .where(
                    WbFinanceSyncState.shop_uid == job.shop_uid,
                    WbFinanceSyncState.owner_id == job.user_id,
                    WbFinanceSyncState.complete.is_(True),
                )
                .order_by(WbFinanceSyncState.date_to.desc())
                .limit(1)
            )
            latest = result.scalar_one_or_none()
            if latest is None:
                date_from = (now - timedelta(days=FINANCE_FIRST_LOAD_DAYS)).strftime("%Y-%m-%d")
            else:
                date_from = (
                    datetime.strptime(latest.date_to, "%Y-%m-%d").replace(tzinfo=UTC) + timedelta(days=1)
                ).strftime("%Y-%m-%d")
            date_to = last_closed_day
            if date_from > date_to:
                return {"ok": True, "count": 0, "pages": 0, "skipped": True,
                        "message": "No new closed finance period"}

    if state is None:
        state = WbFinanceSyncState(
            shop_uid=job.shop_uid,
            owner_id=job.user_id,
            date_from=date_from,
            date_to=date_to,
            cursor_rrd_id=0,
            complete=False,
            updated_at=now,
        )
        db.add(state)
        await db.flush()

    checkpoint: dict[str, int] = {"count": 0}
    audit_sequence = {"value": 0}
    loop = asyncio.get_running_loop()

    async def _checkpoint(page_rows: list[dict[str, Any]], next_rrd_id: int) -> None:
        # Строки и курсор фиксируются после КАЖДОЙ страницы: упавший на 429 или
        # по таймауту запуск продолжит с сохранённого rrdId. Upsert идемпотентен,
        # поэтому повтор страницы после сбоя между коммитами безопасен.
        try:
            rows_to_persist = page_rows
            if audit_bounds is not None:
                rows_to_persist, audit_sequence["value"] = _project_wb_finance_rows_for_audit(
                    page_rows,
                    audit_sequence["value"],
                )
            checkpoint["count"] += await _persist_finance_rows(
                db,
                job,
                rows_to_persist,
                date_from,
                date_to,
                retain_raw_data=audit_bounds is None,
            )
            state.cursor_rrd_id = int(next_rrd_id)
            state.updated_at = datetime.now(UTC)
            await db.commit()
        except Exception:
            # Частичная страница не должна уехать в следующий коммит стадии.
            await db.rollback()
            await db.refresh(state)
            raise

    def _on_page(page_rows: list[dict[str, Any]], next_rrd_id: int) -> None:
        # Вызывается из потока to_thread; сессия БД работает в event loop.
        asyncio.run_coroutine_threadsafe(
            _checkpoint(page_rows, next_rrd_id), loop,
        ).result(timeout=FINANCE_CHECKPOINT_TIMEOUT_SEC)

    deadline = time.monotonic() + (
        audit_bounds.budget_seconds if audit_bounds is not None else FINANCE_STAGE_BUDGET_SEC
    )
    page_size = audit_bounds.page_size if audit_bounds is not None else 100000
    max_pages = audit_bounds.max_pages if audit_bounds is not None else FINANCE_MAX_PAGES
    try:
        try:
            report = await asyncio.to_thread(
                wb_api.fetch_finance_report,
                date_from,
                date_to,
                token,
                limit=page_size,
                start_rrd_id=state.cursor_rrd_id,
                max_pages=max_pages,
                on_page=_on_page,
                deadline=deadline,
                **({"max_response_bytes": audit_bounds.max_response_bytes}
                   if audit_bounds is not None else {}),
            )
        except TypeError as exc:
            # Keep older adapters/mocks usable during a rolling deployment.
            if "unexpected keyword" not in str(exc) or audit_bounds is not None:
                raise
            report = await asyncio.to_thread(
                wb_api.fetch_finance_report, date_from, date_to, token
            )
    except Exception as exc:  # noqa: BLE001 - one finance outage must not stop sync
        logger.warning("Finance API unavailable for %s: %s", job.shop_uid, exc)
        state.error = str(exc)[:300]
        state.updated_at = datetime.now(UTC)
        await db.commit()
        return {"ok": True, "skipped": True, "complete": False,
                "message": state.error, "cursor_rrd_id": state.cursor_rrd_id}

    # Страницы уже сохранены колбэком; здесь — только строки от адаптеров без
    # on_page (старый контракт), чтобы не потерять их при rolling deploy.
    inserted = checkpoint["count"]
    rows = report.get("rows") or []
    if rows:
        if audit_bounds is not None:
            rows, audit_sequence["value"] = _project_wb_finance_rows_for_audit(
                rows,
                audit_sequence["value"],
            )
        inserted += await _persist_finance_rows(
            db,
            job,
            rows,
            date_from,
            date_to,
            retain_raw_data=audit_bounds is None,
        )
    if report.get("next_rrd_id") is not None:
        state.cursor_rrd_id = int(report["next_rrd_id"])
    state.complete = bool(report.get("ok") and report.get("complete", True))
    state.error = None if report.get("ok") else str(report.get("error") or "Finance API failed")[:300]
    state.updated_at = datetime.now(UTC)
    await db.commit()
    return {
        "ok": True,
        "count": inserted,
        "pages": report.get("pages"),  # None = страницы неизвестны, не 0
        "period": {"from": date_from, "to": date_to},
        "complete": state.complete,
        "truncated": not state.complete,
        "stop_reason": report.get("stop_reason"),
        "cursor_rrd_id": state.cursor_rrd_id,
        "skipped": not bool(report.get("ok")),
        "message": state.error,
    }



async def _stage_analytics(
    db: AsyncSession, job: SyncJob, shop: Any,
    ws_callback: Callable[..., Awaitable[None]] | None,
) -> dict[str, Any]:
    """Стадия 4: аналитика (выручка, маржа)."""
    from .portal_onboarding import resolve_marketplace_secret

    secret = resolve_marketplace_secret(job.marketplace, shop_access_data(shop))
    access_data = shop_access_data(shop)

    if job.marketplace == "wb":
        # ``v3/supplies`` требует пагинацию (limit/next) — без них 400.
        try:
            result = await _wb_request(
                secret, "GET",
                "https://marketplace-api.wildberries.ru/api/v3/supplies",
                params={"limit": 1000, "next": 0},
            )
        except httpx.HTTPStatusError as exc:
            # Аналитика информационная: её падение не должно ронять весь синк.
            logger.warning("WB v3/supplies недоступен: %s", exc)
            return {"ok": False, "skipped": True, "message": str(exc)[:200]}
        return {"ok": True, "count": len(result.get("supplies", [])), "data": result}
    elif job.marketplace == "ozon":
        # /v1/analytics/stock_on_warehouses не существует (404) — берём
        # выручку через живой POST /v1/analytics/data.
        client_id = access_data.get("client_id", "")
        date_from = (datetime.now(UTC) - timedelta(days=30)).strftime("%Y-%m-%d")
        date_to = datetime.now(UTC).strftime("%Y-%m-%d")
        result = await _ozon_request(
            client_id, secret, "POST",
            f"{_ozon_api_base()}/v1/analytics/data",
            json={
                "date_from": date_from,
                "date_to": date_to,                "metrics": ["revenue", "orders", "units"],
                "dimension": ["day"],
                "limit": 100,
                "offset": 0,
            },
        )
        return {"ok": True, "data": result}
    elif job.marketplace == "yam":
        # /v2/businesses/{id}/stats не существует (404) — общая аналитика
        # ЯМ для синка информационная, выручка уже в заказах.
        return {"ok": True, "skipped": True, "message": "ЯМ аналитика не поддерживается в синке"}
    return {"ok": False, "message": "Пропуск"}


async def _stage_xray(
    db: AsyncSession, job: SyncJob, shop: Any,
    ws_callback: Callable[..., Awaitable[None]] | None,
) -> dict[str, Any]:
    """Стадия 5: X-Ray анализ (только WB)."""
    if job.marketplace != "wb":
        return {"ok": True, "skipped": True, "message": "X-Ray только для WB"}

    from .portal_onboarding import (
        _lock as _onboarding_lock,
    )
    from .portal_onboarding import (
        _run_xray_task,
        _tasks,
        resolve_marketplace_secret,
    )

    # Задача регистрируется в _tasks: _run_xray_task читает оттуда состояние.
    secret = resolve_marketplace_secret(job.marketplace, shop_access_data(shop))
    access_data = shop_access_data(shop)
    task_id = f"xray_{job.shop_uid}_{int(datetime.now(UTC).timestamp())}"

    async with _onboarding_lock:
        _tasks[task_id] = {
            "task_id": task_id,
            "shop_id": job.shop_uid,
            "user_id": job.user_id,
            "marketplace": job.marketplace,
            "status": "pending",
            "created_at": datetime.now(UTC).isoformat(),
        }

    task = asyncio.create_task(
        _run_xray_task(
            task_id,
            job.shop_uid,
            secret,
            job.user_id,
            job.marketplace,
            str(access_data.get("business_id") or ""),
            str(access_data.get("campaign_id") or ""),
            access_data,
        )
    )
    task.add_done_callback(lambda t: t.exception() if not t.cancelled() else None)
    return {"ok": True, "task_id": task_id}


# ── Главный pipeline ────────────────────────────────────────────────────────


def _stage_metadata(stages_data: dict[str, Any]) -> dict[str, Any]:
    """Сводка по стадиям: только реально пришедшие поля, без подстановки значений."""
    stage_meta: dict[str, Any] = {}
    for key, value in stages_data.items():
        stage_meta[key] = {
            field: value[field]
            for field in (
                "ok", "count", "skipped", "complete", "truncated", "pages",
                "period", "cursor_rrd_id", "orders_count", "sales_count",
                "returns_count", "message", "sales_error", "completed_at",
            )
            if field in value
        }
        if value.get("sales_error"):
            stage_meta[key]["sales_unavailable"] = True
    return stage_meta


def _partial_metadata(prev_raw: str | None, stages_data: dict[str, Any], failed_stage: str) -> str:
    """metadata для partial: стадии текущего прогона + failed_stage.

    last_success переносим из предыдущего состояния без изменений.
    """
    prev = _load_metadata(prev_raw)
    meta: dict[str, Any] = {
        "stages": _stage_metadata(stages_data),
        "completed_stages": [
            stage_name
            for stage_name, result in stages_data.items()
            if result.get("ok") is True
        ],
        "failed_stage": failed_stage,
    }
    if "last_success" in prev:
        meta["last_success"] = prev["last_success"]
    return json.dumps(meta, ensure_ascii=False, default=str)


async def run_sync(
    shop_uid: str,
    db: AsyncSession,
    ws_callback: Callable[..., Awaitable[None]] | None = None,
) -> SyncJob:
    """Запускает 7-стадийный sync pipeline для магазина."""
    await _ensure_table(db)

    # Загружаем магазин
    from sqlalchemy import select

    from .db import Shop
    result = await db.execute(
        select(Shop).where(Shop.shop_uid == shop_uid)
    )
    shop = result.scalar_one_or_none()
    if not shop:
        raise ValueError(f"Магазин {shop_uid} не найден")

    # Создаём/загружаем job
    job = await _load_state(db, shop_uid)
    if not job or job.status == "idle":
        job = SyncJob(
            shop_id=str(shop.id),
            shop_uid=shop_uid,
            marketplace=shop.marketplace,
            user_id=shop.user_id,
            started_at=datetime.now(UTC),
            status="syncing",
        )
    elif job.status == "syncing":
        # Прошлый прогон мог умереть вместе с процессом (рестарт/падение):
        # в БД остался status=syncing, задачи в памяти уже нет — новый синк
        # навсегда блокировался бы. Забираем зависшее состояние себе.
        running = _jobs.get(shop_uid)
        if running is not None and running.status == "syncing":
            logger.warning("Sync для %s уже запущен (в памяти процесса)", shop_uid)
            return running
        started = job.started_at
        if started is not None and started.tzinfo is None:
            started = started.replace(tzinfo=UTC)
        finished = job.finished_at
        if finished is not None and finished.tzinfo is None:
            finished = finished.replace(tzinfo=UTC)
        # Баг (нашёл DevOps): процесс умер до завершения синка, а finished_at
        # от предыдущего прогона не был сброшен → finished_at РАНЬШЕ
        # started_at. Живой синк в таком состоянии быть не может —
        # перезапускаем сразу, не дожидаясь 30-минутного порога.
        if finished is not None and (started is None or finished < started):
            logger.warning(
                "Sync для %s: зависший статус syncing (finished_at %s раньше started_at %s)"
                " — перезапускаем",
                shop_uid, finished, started,
            )
        else:
            stale_after = timedelta(minutes=30)
            if started is not None and datetime.now(UTC) - started < stale_after:
                logger.warning("Sync для %s уже запущен", shop_uid)
                return job
            logger.warning(
                "Sync для %s: статус syncing старше %s — перезапускаем", shop_uid, stale_after
            )

    job.status = "syncing"
    job.started_at = datetime.now(UTC)
    # finished_at от предыдущего прогона не должен переживать новый старт:
    # иначе до первой стадии в БД остаётся finished_at < started_at
    # (тот самый баг зависшего "syncing").
    job.finished_at = None
    job.error = ""
    async with _lock:
        _jobs[shop_uid] = job

    stages_data: dict[str, Any] = {}
    failed_stage: str | None = None
    try:
        stage_fns = {
            "token_check": _stage_token_check,
            "products": _stage_products,
            "orders": _stage_orders,
            "analytics": _stage_analytics,
            "xray": _stage_xray,
            "advert": _stage_advert,
            "finance": _stage_finance,
        }

        cumulative = 0
        for stage_name in STAGES:
            stage_fn = stage_fns[stage_name]
            weight = STAGE_WEIGHTS[stage_name]

            await _push_progress(db, job, stage_name, cumulative, ws_callback)

            try:
                result = await stage_fn(db, job, shop, ws_callback)
                if result.get("ok"):
                    result["completed_at"] = datetime.now(UTC).isoformat()
                stages_data[stage_name] = result
                if result.get("ok") is False and result.get("skipped") is not True:
                    failed_stage = stage_name
                    message = str(result.get("message") or "stage did not confirm success")
                    raise RuntimeError(
                        f"Стадия {stage_name}: {message[:300]}"
                    )
            except Exception as exc:
                logger.exception("Sync stage %s failed for %s", stage_name, shop_uid)
                failed_stage = stage_name
                raise RuntimeError(
                    f"Ошибка стадии {stage_name}: {str(exc)[:300]}"
                ) from exc

            cumulative += weight

        job.status = "active"
        job.progress_pct = 100
        job.finished_at = datetime.now(UTC)
        stage_meta = _stage_metadata(stages_data)
        job.metadata_json = json.dumps(
            {
                "stages": stage_meta,
                "last_success": {
                    "finished_at": job.finished_at.isoformat(),
                    "stages": stage_meta,
                },
            },
            ensure_ascii=False, default=str,
        )

        # Лента: пишем то, что реально изменилось. Падение Ленты не должно
        # ронять синк — данные магазина важнее истории событий.
        try:
            from .feed_events import emit_shop_sync_events

            products_stage = stages_data.get("products") or {}
            orders_stage = stages_data.get("orders") or {}
            events = await emit_shop_sync_events(
                db,
                shop=shop,
                products_count=int(products_stage.get("count") or 0),
                orders_count=int(orders_stage.get("count") or 0),
                price_changes=products_stage.get("price_changes") or [],
            )
            logger.info("Лента: записано событий для %s: %s", shop_uid, events)
        except Exception:
            logger.exception("Лента: не удалось записать события для %s", shop_uid)

    except Exception as exc:
        # Упала стадия → partial: данные уже записанных стадий остаются,
        # last_success не затирается. Ошибка до первой стадии → error.
        job.status = "partial" if failed_stage else "error"
        job.error = str(exc)[:500]
        job.finished_at = datetime.now(UTC)
        if failed_stage:
            job.metadata_json = _partial_metadata(job.metadata_json, stages_data, failed_stage)
        async with _lock:
            _jobs[shop_uid] = job
        await _persist_state(db, job)
        await _notify_ws(job)
        raise

    await _persist_state(db, job)
    await _notify_ws(job)
    return job


# ── Публичные функции для API ───────────────────────────────────────────────


async def get_sync_status(shop_uid: str, db: AsyncSession) -> SyncJob | None:
    """Возвращает текущий статус sync для магазина."""
    await _ensure_table(db)
    return await _load_state(db, shop_uid)


async def subscribe_ws(shop_uid: str, ws: Any) -> None:
    """Подписывает WebSocket на прогресс sync."""
    async with _lock:
        if shop_uid not in _subscribers:
            _subscribers[shop_uid] = []
        _subscribers[shop_uid].append(ws)


async def unsubscribe_ws(shop_uid: str, ws: Any) -> None:
    """Отписывает WebSocket от прогресса sync."""
    async with _lock:
        if shop_uid in _subscribers:
            _subscribers[shop_uid] = [w for w in _subscribers[shop_uid] if w is not ws]
            if not _subscribers[shop_uid]:
                del _subscribers[shop_uid]


def _track(task: asyncio.Task) -> None:
    """Сохраняет ссылку на задачу, чтобы сборщик мусора не удалил её."""
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


def get_running_job(shop_uid: str) -> SyncJob | None:
    """Возвращает in-memory job (для polling endpoint)."""
    return _jobs.get(shop_uid)