"""API дашборда: KPI, последние действия, алерты.

Контракт S3 (f9a400d):
- GET /api/dashboard/kpi?period_days=30&shop_id=all → {revenue, orders, buyouts, margin, currency, period, trend, has_data}
- GET /api/dashboard/recent-actions → [{id, type, title, impact_rub, created_at, applied}]
- GET /api/dashboard/alerts → [{severity, title, body, cta_url}]
- GET /api/dashboard/health → {status, last_payment_at, last_user_action_at}  (§14)

Revenue считается по фактическим выкупам из XRayRun.result_json (kpi.total_revenue_30d),
а не по платежам за тарифы. Маржа = прибыль live-sales (finance WB, реклама вычтена) / выручка finance-строк окна
(sales_profit.build_profit_window). Нет finance-строк → margin null; часть продаж вне finance
→ margin_estimated=true.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import uuid
from contextlib import suppress
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from sqlalchemy import func, inspect, or_, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth import verify_token
from ..db import (
    GlobalSyncRun,
    MarketplaceOrder,
    Payment,
    Product,
    Shop,
    User,
    UserAction,
    WbFinanceReport,
    WbFinanceSyncState,
    create_db,
    get_engine,
    get_session_maker,
)
from ..services.order_revenue import has_confirmed_order_price_basis, summarize_order_revenue
from ..services.sales_profit import build_profit_window, known_cost, live_sales_period_start

router = APIRouter()
logger = logging.getLogger(__name__)

# The map keeps local task references alive. Status and duplicate protection
# are stored in the shared database, so they survive process restarts/workers.
_GLOBAL_SYNC_TASKS: dict[int, asyncio.Task[None]] = {}

# Rate limit для глобального синка: минимальный интервал между запусками.
# У WB лимит на Prices API — 1 запрос в 15 минут, поэтому это безопасное окно.
GLOBAL_SYNC_RATE_LIMIT_SEC = 15 * 60  # 15 минут
GLOBAL_SYNC_HEARTBEAT_SEC = 5
GLOBAL_SYNC_LEASE_SEC = 30


def _global_sync_heartbeat_is_stale(run: GlobalSyncRun, now: datetime) -> bool:
    heartbeat = run.heartbeat_at
    if heartbeat.tzinfo is None:
        heartbeat = heartbeat.replace(tzinfo=UTC)
    return now - heartbeat > timedelta(seconds=GLOBAL_SYNC_LEASE_SEC)


async def _active_global_sync_run(
    db: AsyncSession, user_id: int, *, now: datetime | None = None
) -> GlobalSyncRun | None:
    """Return this user's active global sync, expiring a dead process lease."""
    now = now or datetime.now(UTC)
    result = await db.execute(
        select(GlobalSyncRun)
        .where(GlobalSyncRun.user_id == user_id, GlobalSyncRun.status == "syncing")
        .order_by(GlobalSyncRun.started_at.desc())
        .limit(1)
    )
    run = result.scalar_one_or_none()
    if run is None:
        return None

    if _global_sync_heartbeat_is_stale(run, now):
        cutoff = now - timedelta(seconds=GLOBAL_SYNC_LEASE_SEC)
        changed = await db.execute(
            update(GlobalSyncRun)
            .where(
                GlobalSyncRun.id == run.id,
                GlobalSyncRun.status == "syncing",
                GlobalSyncRun.heartbeat_at < cutoff,
            )
            .values(status="interrupted", finished_at=now, heartbeat_at=now)
            .execution_options(synchronize_session=False)
        )
        if changed.rowcount:
            await db.commit()
            await db.refresh(run)
            return None
        # Another process renewed the lease between our read and update.
        await db.refresh(run)
        if run.status != "syncing" or _global_sync_heartbeat_is_stale(run, now):
            return None
    return run


async def _write_global_sync_heartbeat(
    session_maker, run_id: str
) -> bool:
    async with session_maker() as db:
        result = await db.execute(
            update(GlobalSyncRun)
            .where(GlobalSyncRun.id == run_id, GlobalSyncRun.status == "syncing")
            .values(heartbeat_at=datetime.now(UTC))
        )
        await db.commit()
        return bool(result.rowcount)


async def _global_sync_heartbeat(session_maker, run_id: str) -> None:
    while True:
        await asyncio.sleep(GLOBAL_SYNC_HEARTBEAT_SEC)
        if not await _write_global_sync_heartbeat(session_maker, run_id):
            return


async def _finish_global_sync_run(
    session_maker,
    run_id: str,
    *,
    result_status: str,
    failed_shop_count: int,
) -> None:
    now = datetime.now(UTC)
    async with session_maker() as db:
        await db.execute(
            update(GlobalSyncRun)
            .where(GlobalSyncRun.id == run_id, GlobalSyncRun.status == "syncing")
            .values(
                status=result_status,
                failed_shop_count=failed_shop_count,
                heartbeat_at=now,
                finished_at=now,
            )
        )
        await db.commit()

# ── Константы ───────────────────────────────────────────────────────────────

TEST_EMAIL_PREFIXES = ("test_", "e2e_", "diag_")
TEST_EMAIL_DOMAINS = ("@example.com", "@test.com")

# ── Утилиты ─────────────────────────────────────────────────────────────────


async def _get_session() -> AsyncSession:
    """Создаёт и возвращает async session."""
    db_path = os.getenv("CRM_DB_PATH", "crm_app/data/crm.db")
    await create_db(db_path)
    engine = get_engine(db_path)
    session_maker = get_session_maker(engine)
    async with session_maker() as session:
        yield session


async def get_current_user(
    access_token: str | None = Query(default=None),
    authorization: str | None = Header(default=None),
    db: AsyncSession = Depends(_get_session),
) -> User:
    """Извлекает текущего пользователя из access token.

    Поддерживает два способа передачи токена:
    1. Query-параметр ?access_token=...
    2. Заголовок Authorization: Bearer <token>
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


def _is_test_user_email(email: str) -> bool:
    """Проверяет, является ли email тестовым."""
    if email.startswith(TEST_EMAIL_PREFIXES):
        return True
    return any(email.endswith(d) for d in TEST_EMAIL_DOMAINS)


def _real_user_email_clause():
    """SQL-условие для фильтрации тестовых email (NOT LIKE/NOT END)."""
    conditions = [User.email.like(f"{prefix}%") for prefix in TEST_EMAIL_PREFIXES]
    conditions.extend(User.email.endswith(domain) for domain in TEST_EMAIL_DOMAINS)
    from sqlalchemy import not_
    return not_(or_(*conditions))


def _snapshot_sales_count(snap: Any) -> int:
    """Выкупы из снапшота (``data_json.sales_count``), 0 если поля нет."""
    if not snap.data_json:
        return 0
    try:
        data = json.loads(snap.data_json)
    except (TypeError, ValueError):
        return 0
    if not isinstance(data, dict):
        return 0
    try:
        return int(data.get("sales_count") or 0)
    except (TypeError, ValueError):
        return 0


# ── Маршруты ─────────────────────────────────────────────────────────────────


def _marketplace_color(marketplace: str | None) -> str:
    """Брендовый цвет маркетплейса для таблицы магазинов (fallback — акцент)."""
    colors = {"wb": "#8B31F6", "ozon": "#005BFF", "yam": "#FC3F1D"}
    return colors.get((marketplace or "").lower(), "#8B5CF6")


def _sum_known_costs(cost_jsons: list[Any]) -> tuple[Decimal | None, int]:
    """Сумма известных себестоимостей по cost_json товаров.

    Возвращает (сумма или None, число товаров без известной себестоимости).
    Нет ни одной известной себестоимости → None, не 0: маржа не считается.
    """
    total: Decimal | None = None
    unknown = 0
    for cost_json in cost_jsons:
        cost = _known_cost(cost_json)
        if cost is None:
            unknown += 1
            continue
        total = (total or Decimal("0")) + cost
    return total, unknown


def _known_cost(cost_json: Any) -> Decimal | None:
    """Себестоимость из cost_json товара. Нет или не распарсилась → None, не 0."""
    if not cost_json:
        return None
    try:
        costs = json.loads(cost_json)
        raw_cost = costs.get("cost") if isinstance(costs, dict) else None
        if raw_cost is None:
            return None
        return Decimal(str(raw_cost))
    except (json.JSONDecodeError, TypeError, ValueError, InvalidOperation):
        return None


def _known_costs_by_nm(
    shop_uids_by_id: dict[int, str], product_rows: list[Any]
) -> dict[tuple[str, str], float]:
    """(shop_uid, nm_id) → себестоимость. Товар без известной себестоимости не попадает."""
    costs: dict[tuple[str, str], float] = {}
    for shop_id, external_id, cost_json in product_rows:
        cost = known_cost(cost_json)
        shop_uid = shop_uids_by_id.get(shop_id)
        if cost is None or shop_uid is None:
            continue
        costs.setdefault((shop_uid, str(external_id)), cost)
    return costs


_SUMMARY_MAX_SOURCE_AGE = timedelta(hours=24)
_SUMMARY_MAX_WEEKLY_REPORT_LAG = timedelta(days=7)


def _summary_datetime(value: datetime | str | None) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _summary_iso_datetime(value: datetime | None) -> str | None:
    normalized = _summary_datetime(value)
    return normalized.isoformat() if normalized else None


def _summary_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _summary_decimal(value: Any) -> Decimal | None:
    if value is None:
        return None
    try:
        result = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return result if result.is_finite() else None


def _summary_sum(rows: list[Any], field: str, *, empty_is_zero: bool) -> tuple[Decimal | None, bool]:
    """Sum a source field without turning absent/invalid values into zero."""
    if not rows:
        return (Decimal("0"), True) if empty_is_zero else (None, False)
    total = Decimal("0")
    complete = True
    found = False
    for row in rows:
        value = _summary_decimal(getattr(row, field, None))
        if value is None:
            complete = False
            continue
        total += value
        found = True
    return (total if found else None), complete


def _summary_period_is_covered(start: date, end: date, intervals: list[tuple[date, date]]) -> bool:
    """Return true only when complete sync intervals cover every requested day."""
    cursor = start
    for interval_start, interval_end in sorted(intervals):
        if interval_end < cursor:
            continue
        if interval_start > cursor:
            return False
        cursor = max(cursor, interval_end + timedelta(days=1))
        if cursor > end:
            return True
    return cursor > end


def _business_summary_metric(
    *,
    amount: Decimal | None,
    quantity: Decimal | None,
    has_source: bool,
    coverage_complete: bool,
    field_complete: bool,
    updated_at: datetime | None,
    data_through: date | None,
    expected_through: date | None = None,
    now: datetime,
    source: str | None,
    classification: str,
    note: str | None = None,
    force_delayed: bool = False,
) -> dict[str, Any]:
    if not has_source:
        availability = "missing"
    elif coverage_complete and field_complete:
        availability = "available"
    else:
        availability = "partial"

    normalized_update = _summary_datetime(updated_at)
    freshness = (
        "delayed"
        if force_delayed
        else "unknown"
        if normalized_update is None
        else "delayed"
        if now - normalized_update > _SUMMARY_MAX_SOURCE_AGE
        or (expected_through is not None and data_through is not None and data_through < expected_through)
        else "fresh"
    )

    def money(value: Decimal | None) -> float | None:
        return round(float(value), 2) if value is not None else None

    def count(value: Decimal | None) -> int | float | None:
        if value is None:
            return None
        numeric = float(value)
        return int(numeric) if numeric.is_integer() else round(numeric, 3)

    return {
        "amount": money(amount),
        "quantity": count(quantity),
        "currency": "RUB" if amount is not None else None,
        "availability": availability,
        "freshness": freshness,
        "classification": classification,
        "source": source,
        "updated_at": _summary_iso_datetime(updated_at),
        "data_through": data_through.isoformat() if data_through else None,
        "note": note,
    }


async def _marketplace_sync_state(db: AsyncSession, shop: Shop) -> dict[str, Any]:
    """Read durable sync metadata only when the sync subsystem has created its table."""
    connection = await db.connection()
    has_table = await connection.run_sync(
        lambda sync_connection: inspect(sync_connection).has_table("sync_state")
    )
    if not has_table:
        return {}
    result = await db.execute(
        text(
            """
            SELECT status, error, current_stage, metadata_json
            FROM sync_state
            WHERE shop_uid = :shop_uid AND marketplace = :marketplace AND user_id = :user_id
            """
        ),
        {
            "shop_uid": shop.shop_uid,
            "marketplace": shop.marketplace,
            "user_id": shop.user_id,
        },
    )
    row = result.mappings().first()
    if row is None:
        return {}
    try:
        metadata = json.loads(row["metadata_json"] or "{}")
    except (json.JSONDecodeError, TypeError):
        metadata = {}
    if not isinstance(metadata, dict):
        metadata = {}
    return {
        "status": row["status"],
        "error": row["error"],
        "current_stage": row["current_stage"],
        "metadata": metadata,
    }


def _successful_stage_metadata(sync_state: dict[str, Any], stage_name: str) -> dict[str, Any]:
    """Prefer the latest successful stage in this run, then the last full success."""
    metadata = sync_state.get("metadata") or {}
    stage = (metadata.get("stages") or {}).get(stage_name) or {}
    if stage.get("ok") is True and _summary_datetime(stage.get("completed_at")) is not None:
        return stage
    last_success = metadata.get("last_success") or {}
    previous_stage = (last_success.get("stages") or {}).get(stage_name) or {}
    if previous_stage.get("ok") is True and _summary_datetime(previous_stage.get("completed_at")) is not None:
        return previous_stage
    return {}


async def _wb_business_summary_metrics(
    db: AsyncSession,
    shop: Shop,
    *,
    start: date,
    end: date,
    now: datetime,
) -> dict[str, dict[str, Any]]:
    """Summarize only complete WB finance-report periods, preserving source meaning."""
    start_text = start.isoformat()
    end_text = end.isoformat()
    state_result = await db.execute(
        select(WbFinanceSyncState).where(
            WbFinanceSyncState.shop_uid == shop.shop_uid,
            WbFinanceSyncState.owner_id == shop.user_id,
            WbFinanceSyncState.date_from <= end_text,
            WbFinanceSyncState.date_to >= start_text,
        )
    )
    states = state_result.scalars().all()
    failed_attempt = any(not state.complete and bool(state.error) for state in states)
    complete_intervals: list[tuple[date, date]] = []
    complete_periods: set[tuple[str, str]] = set()
    incomplete_periods: set[tuple[str, str]] = set()
    for state in states:
        interval_start = _summary_date(state.date_from)
        interval_end = _summary_date(state.date_to)
        if interval_start is None or interval_end is None:
            continue
        if state.complete:
            complete_intervals.append((interval_start, interval_end))
            complete_periods.add((state.date_from, state.date_to))
        else:
            incomplete_periods.add((state.date_from, state.date_to))
    coverage_complete = _summary_period_is_covered(start, end, complete_intervals)

    rows_result = await db.execute(
        select(WbFinanceReport).where(
            WbFinanceReport.shop_uid == shop.shop_uid,
            WbFinanceReport.owner_id == shop.user_id,
            WbFinanceReport.marketplace == "wb",
            WbFinanceReport.date_from <= end_text,
            WbFinanceReport.date_to >= start_text,
        )
    )
    source_rows = rows_result.scalars().all()
    finance_rows: list[WbFinanceReport] = []
    unmapped_date = False
    for row in source_rows:
        period_key = (row.date_from or "", row.date_to or "")
        if period_key not in complete_periods:
            continue
        doc_type = (row.doc_type_name or "").strip().casefold()
        operation_date = _summary_date(row.rr_date if doc_type == "возврат" else (row.sale_dt or row.rr_date))
        if operation_date is None:
            unmapped_date = True
            continue
        if start <= operation_date <= end:
            finance_rows.append(row)

    coverage_complete = coverage_complete and not incomplete_periods and not unmapped_date
    data_through = max((period_end for _, period_end in complete_intervals), default=None)
    if data_through is not None:
        data_through = min(data_through, end)
    state_updated = max(
        (
            _summary_datetime(state.updated_at)
            for state in states
            if state.complete and state.updated_at
        ),
        default=None,
    )
    report_updated = max(
        (_summary_datetime(row.updated_at) for row in finance_rows if row.updated_at),
        default=None,
    )
    updated_at = max((value for value in (state_updated, report_updated) if value), default=None)

    sales_rows = [row for row in finance_rows if (row.doc_type_name or "").strip().casefold() == "продажа"]
    return_rows = [row for row in finance_rows if (row.doc_type_name or "").strip().casefold() == "возврат"]
    has_unclassified_return_signal = any(
        (row.doc_type_name or "").strip().casefold() != "возврат"
        and (return_value := _summary_decimal(row.return_amount)) is not None
        and return_value != 0
        for row in finance_rows
    )
    has_source = bool(states) or bool(finance_rows)

    sales_amount, sales_fields_complete = _summary_sum(
        sales_rows, "retail_amount", empty_is_zero=coverage_complete
    )
    sales_quantity, sales_quantity_complete = _summary_sum(
        sales_rows, "quantity", empty_is_zero=coverage_complete
    )
    return_quantity, return_quantity_complete = _summary_sum(
        return_rows,
        "return_amount",
        empty_is_zero=coverage_complete and not has_unclassified_return_signal,
    )
    return_quantity_complete = return_quantity_complete and not has_unclassified_return_signal
    payable_amount, payable_fields_complete = _summary_sum(
        sales_rows, "for_pay", empty_is_zero=coverage_complete
    )
    deductions_amount, _ = _summary_sum(
        finance_rows, "deduction", empty_is_zero=coverage_complete
    )

    data_args = {
        "has_source": has_source,
        "coverage_complete": coverage_complete,
        "updated_at": updated_at,
        "data_through": data_through,
        # WB finance reports are weekly. A report ending within the latest
        # seven days can be the normal complete-report cadence, not a stale sync.
        "expected_through": end - _SUMMARY_MAX_WEEKLY_REPORT_LAG,
        "now": now,
        "source": "WB finance report" if has_source else None,
        "force_delayed": failed_attempt,
    }
    fetch_failure_note = (
        " Последняя попытка обновления WB завершилась ошибкой; время ниже относится к последним успешно сохранённым данным."
        if failed_attempt
        else ""
    )
    return_note = (
        "Количество по полю WB «Число возвратов». Денежную сумму возврата не показываем: знак и база суммы не подтверждены."
    )
    if has_unclassified_return_signal:
        return_note += " Итог может быть неполным: есть строки с числом возвратов без подтверждённого типа операции."
    return {
        "sales": _business_summary_metric(
            amount=sales_amount,
            quantity=sales_quantity,
            field_complete=sales_fields_complete and sales_quantity_complete,
            classification="reported" if sales_amount is not None or sales_quantity is not None else "unknown",
            note="Розничная сумма и количество по строкам отчёта WB с типом «Продажа»." + fetch_failure_note,
            **data_args,
        ),
        "returns": _business_summary_metric(
            amount=None,
            quantity=return_quantity,
            field_complete=return_quantity_complete,
            classification="reported" if return_quantity is not None else "unknown",
            note=return_note + fetch_failure_note,
            **data_args,
        ),
        "marketplace_payable": _business_summary_metric(
            amount=payable_amount,
            quantity=None,
            field_complete=payable_fields_complete,
            classification="reported" if payable_amount is not None else "unknown",
            note="Начисление WB по строкам «Продажа»; не подтверждает зачисление на банковский счёт и не включает сумму возвратов." + fetch_failure_note,
            **data_args,
        ),
        "cash_receipts": _business_summary_metric(
            amount=None,
            quantity=None,
            field_complete=False,
            classification="unknown",
            note="Банковские поступления в HermesOS не подключены к этому источнику.",
            **{**data_args, "has_source": False, "source": None, "updated_at": None},
        ),
        "deductions": _business_summary_metric(
            amount=deductions_amount,
            quantity=None,
            field_complete=False,
            classification="reported" if deductions_amount is not None else "unknown",
            note="Только поле WB «Удержание»; полный состав расходов и взаимное исключение полей не подтверждены." + fetch_failure_note,
            **data_args,
        ),
    }


async def _business_summary_metrics(
    db: AsyncSession,
    shop: Shop,
    *,
    start: date,
    end: date,
    now: datetime,
    sync_state: dict[str, Any] | None = None,
) -> dict[str, dict[str, Any]]:
    if shop.marketplace == "wb":
        return await _wb_business_summary_metrics(db, shop, start=start, end=end, now=now)

    start_dt = datetime.combine(start, datetime.min.time(), tzinfo=UTC)
    end_dt = datetime.combine(end + timedelta(days=1), datetime.min.time(), tzinfo=UTC)
    order_result = await db.execute(
        select(MarketplaceOrder).where(
            MarketplaceOrder.shop_uid == shop.shop_uid,
            MarketplaceOrder.marketplace == shop.marketplace,
            MarketplaceOrder.record_type == "sale",
            MarketplaceOrder.order_date >= start_dt,
            MarketplaceOrder.order_date < end_dt,
        )
    )
    sales_rows = order_result.scalars().all()
    quantity_values = [_summary_decimal(row.quantity) for row in sales_rows]
    sales_quantity = (
        sum((value for value in quantity_values if value is not None), Decimal("0"))
        if sales_rows and any(value is not None for value in quantity_values)
        else None
    )
    sync_state = sync_state or {}
    orders_stage = _successful_stage_metadata(sync_state, "orders")
    orders_updated = _summary_datetime(orders_stage.get("completed_at"))
    # MarketplaceOrder.created_at and order_date are not source-sync timestamps or coverage watermarks.
    # Never infer either from the latest event row.
    sales_has_source = bool(sales_rows)
    order_source_checked = orders_stage.get("ok") is True and orders_updated is not None
    source_available = sales_has_source or order_source_checked
    metadata = sync_state.get("metadata") or {}
    failed_stage = metadata.get("failed_stage")
    current_orders_stage = (metadata.get("stages") or {}).get("orders") or {}
    stage_failed = (
        failed_stage == "orders"
        or (
            current_orders_stage.get("ok") is False
            and current_orders_stage.get("skipped") is not True
        )
        or (
            sync_state.get("status") in {"partial", "error"}
            and sync_state.get("current_stage") == "orders"
        )
    )
    if sales_has_source:
        sales_note = (
            "Количество по строкам, помеченным как продажа. Финансовая база этой площадки "
            "не подтверждена; окно полного покрытия также не подтверждено."
        )
    elif order_source_checked:
        sales_note = (
            "Последняя успешная синхронизация проверила источник заказов. Заказ сам по себе "
            "не подтверждает состоявшуюся продажу; подтверждённые продажи пока недоступны."
        )
    else:
        sales_note = (
            "Подтверждённый источник продаж пока не доступен. Данные заказов, если они есть, "
            "не считаются продажами."
        )
    if stage_failed:
        sales_note += " Последняя попытка синхронизации заказов завершилась ошибкой; время указано по последнему успешному чтению."
    sales = _business_summary_metric(
        amount=None,
        quantity=sales_quantity,
        has_source=sales_has_source,
        coverage_complete=False,
        field_complete=False,
        updated_at=orders_updated,
        data_through=None,
        now=now,
        source="marketplace_orders" if source_available else None,
        classification="reported" if sales_quantity is not None and sales_has_source else "unknown",
        note=sales_note,
    )
    def missing(note: str) -> dict[str, Any]:
        return _business_summary_metric(
            amount=None,
            quantity=None,
            has_source=False,
            coverage_complete=False,
            field_complete=False,
            updated_at=None,
            data_through=None,
            now=now,
            source=None,
            classification="unknown",
            note=note,
        )
    return {
        "sales": sales,
        "returns": missing("Для этой площадки возвратный источник в сводке пока не подключён."),
        "marketplace_payable": missing("Финансовый источник начислений для этой площадки пока не подключён."),
        "cash_receipts": missing("Банковские поступления в HermesOS не подключены."),
        "deductions": missing("Финансовый источник удержаний для этой площадки пока не подключён."),
    }


async def _wb_finance_sync_has_error(
    db: AsyncSession,
    shop: Shop,
    *,
    start: date,
    end: date,
) -> bool:
    """Return whether an overlapping WB finance refresh failed."""
    result = await db.execute(
        select(WbFinanceSyncState.id)
        .where(
            WbFinanceSyncState.shop_uid == shop.shop_uid,
            WbFinanceSyncState.owner_id == shop.user_id,
            WbFinanceSyncState.date_from <= end.isoformat(),
            WbFinanceSyncState.date_to >= start.isoformat(),
            WbFinanceSyncState.complete.is_(False),
            WbFinanceSyncState.error.is_not(None),
        )
        .limit(1)
    )
    return result.scalar_one_or_none() is not None


@router.get("/business-summary")
async def get_business_summary(
    period_days: int = Query(default=30, ge=1, le=90),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(_get_session),
) -> dict[str, Any]:
    """Read-only seller summary with per-marketplace provenance and freshness."""
    now = datetime.now(UTC)
    end = now.date()
    start = end - timedelta(days=period_days - 1)
    shops_result = await db.execute(
        select(Shop)
        .where(Shop.user_id == f"user_{current_user.id}", Shop.deleted_at.is_(None))
        .order_by(Shop.id)
    )
    shops = shops_result.scalars().all()
    marketplaces = []
    for shop in shops:
        sync_state = await _marketplace_sync_state(db, shop)
        metadata = sync_state.get("metadata") or {}
        last_success = metadata.get("last_success") or {}
        last_sync_at = _summary_datetime(last_success.get("finished_at"))
        if last_sync_at is None:
            orders_stage = _successful_stage_metadata(sync_state, "orders")
            last_sync_at = _summary_datetime(orders_stage.get("completed_at"))
        if last_sync_at is None:
            last_sync_at = _summary_datetime(shop.last_synced_at)
        sync_stages = metadata.get("stages") or {}
        any_stage_failed = any(
            isinstance(stage, dict)
            and stage.get("ok") is False
            and stage.get("skipped") is not True
            for stage in sync_stages.values()
        )
        wb_finance_failed = (
            await _wb_finance_sync_has_error(db, shop, start=start, end=end)
            if shop.marketplace == "wb"
            else False
        )
        marketplaces.append(
            {
                "marketplace": shop.marketplace,
                "shop_uid": shop.shop_uid,
                "shop_name": shop.shop_name or shop.name,
                "connection_status": shop.status,
                "last_sync_at": _summary_iso_datetime(last_sync_at),
                "sync_has_error": (
                    bool(shop.last_error)
                    or sync_state.get("status") in {"partial", "error"}
                    or any_stage_failed
                    or wb_finance_failed
                ),
                "metrics": await _business_summary_metrics(
                    db, shop, start=start, end=end, now=now, sync_state=sync_state
                ),
            }
        )
    return {
        "period": {"days": period_days, "from": start.isoformat(), "to": end.isoformat()},
        "generated_at": now.isoformat(),
        "marketplaces": marketplaces,
    }


async def _finance_margin(
    db: AsyncSession,
    shops: list[Shop],
    user_id: int,
    period_days: int,
    cost_by_nm: dict[tuple[str, str], float],
) -> tuple[float | None, bool]:
    """Маржа дашборда = прибыль live-sales / выручка finance-строк, по тем же правилам.

    Окно, finance-отчёт WB и реклама — из sales_profit (та же реализация, что у live-sales).
    Прибыль: net_profit_estimate окна (после рекламы, минус нераспределённая реклама).
    Знаменатель: priceWithDisc строк, у которых есть finance-прибыль.
    Нет ни одной finance-строки → (None, ...), не 0. margin_estimated=true, если часть продаж
    окна не на finance-отчёте и в маржу не вошла.
    """
    window_start = live_sales_period_start(datetime.now(UTC), period_days)
    profit_total = 0.0
    revenue_total = 0.0
    has_profit = False
    all_sales = 0
    for shop in shops:
        stmt = (
            select(MarketplaceOrder)
            .where(
                MarketplaceOrder.shop_uid == shop.shop_uid,
                MarketplaceOrder.record_type == "sale",
                MarketplaceOrder.order_date >= window_start,
            )
            .order_by(MarketplaceOrder.order_date.desc())
        )
        sales = (await db.execute(stmt)).scalars().all()
        if not sales:
            continue
        items = [
            (mo, cost_by_nm.get((shop.shop_uid, str(mo.nm_id)))) if mo.nm_id is not None else (mo, None)
            for mo in sales
        ]
        window = await build_profit_window(
            db, user_id=user_id, shop_uid=shop.shop_uid, period_start=window_start, sales=items
        )
        all_sales += len(sales)
        estimate = window.net_profit_estimate()
        if estimate is None:
            continue
        has_profit = True
        profit_total += estimate
        for mo in sales:
            row = window.rows[mo.id]
            if row.finance_used:
                revenue_total += row.price_with_disc
    if not has_profit or revenue_total <= 0:
        return None, all_sales > 0
    # This is always a calculation, not actual profit: returns and non-overlapping
    # expense semantics have not been independently verified for this period.
    return profit_total / revenue_total * 100, True


async def _write_first_value_viewed(
    db: AsyncSession, user_id: int, margin_value: float, cost_ready: bool
) -> None:
    """Идемпотентный writer first_value_viewed (FB-EVT-01).

    Событие пишется один раз на пользователя: повторный запрос KPI его не дублирует
    (проверка по session_hash = SHA-256(user_<id>), как в других writer'ах).
    Ошибка записи не ломает KPI: аналитика не должна блокировать продукт.
    """    try:
        from ..db import SiteEvent

        session_hash = hashlib.sha256(f"user_{user_id}".encode()).hexdigest()
        existing = await db.execute(
            select(SiteEvent.id)
            .where(
                SiteEvent.event_name == "first_value_viewed",
                SiteEvent.session_hash == session_hash,
            )
            .limit(1)
        )
        if existing.scalar() is not None:
            return
        db.add(
            SiteEvent(
                event_name="first_value_viewed",
                props_json=json.dumps(
                    {
                        "user_id": user_id,
                        "tenant_id": f"user_{user_id}",
                        "cost_ready": cost_ready,
                        "margin_value": margin_value,
                    },
                    ensure_ascii=False,
                ),
                session_hash=session_hash,
            )
        )
        await db.commit()
    except Exception:  # noqa: BLE001
        logging.getLogger(__name__).warning(
            "FB-EVT-01: first_value_viewed writer failed (non-blocking)"
        )


@router.get("/kpi")
async def get_kpi(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(_get_session),
    shop_id: str = Query(default="all", description="ID магазина или 'all'"),
    period_days: int = Query(default=30, ge=1, le=90, description="Период в днях"),
):
    """KPI дашборда: revenue, orders, buyouts, margin, trend.

    Revenue считается из marketplace_orders (сырые заказы/продажи WB),
    записанных daily_snapshot.py. Фильтрация по order_date >= now - period_days.
    Chart revenue — массив {date, value} по дням.
    """
    now = datetime.now(UTC)
    period_start = now - timedelta(days=period_days)
    prev_period_start = now - timedelta(days=period_days * 2)
    prev_period_end = now - timedelta(days=period_days)

    def _empty_response() -> dict:
        """Пустой KPI: ни магазина, ни данных — одинаковый контракт полей."""
        return {
            "revenue": None,
            "revenue_status": "unknown",
            "revenue_known_orders": 0,
            "revenue_unknown_orders": 0,
            "orders": 0,
            "buyouts": 0,
            # Отсутствие данных ≠ нулевая маржа (P0 §2.2): неизвестная маржа — null.
            "margin": None,
            "margin_estimated": False,
            "currency": "RUB",
            "period": f"{period_days}d",
            "trend": {"revenue_pct": None, "margin_pct": 0.0},
            # Паритет с заполненным ответом: клиент читает chart.margin
            # без проверки на undefined (portal/lib/api/endpoints.ts:253).
            "chart": {"revenue": [], "margin": []},
            "stores": [],
            "source": "marketplace_orders",
            # §2.2 data contract: пустой ответ обязан нести те же поля, что и
            # заполненный, иначе клиент читает undefined. Магазина нет →
            # состояние not_connected (не error).
            "state": "not_connected",
            "has_data": False,
            "sync_health": {"status": "ok", "errors": []},
        }

    owner_key = f"user_{current_user.id}"

    # Список магазинов пользователя
    stmt_shops = (
        select(Shop)
        .where(Shop.user_id == owner_key, Shop.deleted_at.is_(None))
        .order_by(Shop.id)
    )
    result = await db.execute(stmt_shops)
    shops = result.scalars().all()

    if not shops:
        resp = _empty_response()
        resp["empty_reason"] = "no_shop"
        return resp

    # Фильтр по магазину
    if shop_id != "all":
        shops = [s for s in shops if str(s.id) == shop_id or s.shop_uid == shop_id]
        if not shops:
            resp = _empty_response()
            resp["empty_reason"] = "no_shop"
            return resp

    shop_uids = [s.shop_uid for s in shops]

    # ── Revenue & Orders: marketplace_orders (сырые данные) ────────────────
    # Считаем из таблицы marketplace_orders, где daily_snapshot.py пишет
    # сырые заказы и продажи из statistics-api.
    stmt_orders = (
        select(MarketplaceOrder)
        .where(
            MarketplaceOrder.shop_uid.in_(shop_uids),
            MarketplaceOrder.order_date >= period_start,
        )
    )
    result = await db.execute(stmt_orders)
    orders = result.scalars().all()

    # Revenue: sum(priceWithDisc) по orders (как в ЛК WB)
    # В ЛК WB выручка за период = sum(priceWithDisc) по заказам (не по продажам)
    order_rows = [o for o in orders if o.record_type == "order"]
    sale_rows = [o for o in orders if o.record_type == "sale"]

    # Исключаем отменённые заказы из revenue (isCancel в raw_data)
    non_cancelled_orders = []
    for o in order_rows:
        try:
            raw = json.loads(o.raw_data or "{}")
            if not raw.get("isCancel", False):
                non_cancelled_orders.append(o)
        except (json.JSONDecodeError, TypeError):
            non_cancelled_orders.append(o)

    revenue_summary = summarize_order_revenue(non_cancelled_orders)
    priced_orders = revenue_summary["priced_orders"]
    unknown_price_orders = revenue_summary["unknown_orders"]
    orders_count = len(non_cancelled_orders)
    revenue_status = revenue_summary["status"]
    revenue: Decimal | None = revenue_summary["revenue"]

    # ── По магазинам: те же данные, что и сводные KPI, разрезанные по магазинам ──
    # Таблица должна совпадать с KPI по периоду и набору магазинов — иначе
    # «183 заказа сверху / 0 в таблице» неизбежно.
    store_uids = {s.shop_uid: s for s in shops}
    by_shop: dict[str, dict[str, Any]] = {}
    for o in orders:
        uid = o.shop_uid
        if uid not in store_uids:
            continue
        row = by_shop.setdefault(uid, {
            "revenue": Decimal("0"), "orders": 0, "sales": 0,
            "revenue_known_orders": 0, "revenue_unknown_orders": 0,
        })
        if o.record_type == "order":
            try:
                raw = json.loads(o.raw_data or "{}")
                cancelled = bool(raw.get("isCancel", False))
            except (json.JSONDecodeError, TypeError):
                cancelled = False
            if not cancelled:
                row["orders"] += 1
                if has_confirmed_order_price_basis(o):
                    row["revenue"] += Decimal(str(o.price))
                    row["revenue_known_orders"] += 1
                else:
                    row["revenue_unknown_orders"] += 1
        elif o.record_type == "sale":
            row["sales"] += 1

    per_shop_margin: dict[str, float | None] = {}

    # ── Buyouts: только record_type == 'sale' ──────────────────────────────
    buyouts = len(sale_rows)

    # ── Margin: прибыль по проданным строкам (financial_engine) ────────────
    stmt_products = (
        select(Product.shop_id, Product.external_id, Product.cost_json)
        .where(Product.shop_id.in_([s.id for s in shops]))
    )
    result = await db.execute(stmt_products)
    cost_by_nm = _known_costs_by_nm({s.id: s.shop_uid for s in shops}, result.all())

    margin_pct, margin_estimated = await _finance_margin(
        db, shops, current_user.id, period_days, cost_by_nm
    )

    # Маржа по магазинам — тем же расчётом, тем же окном (sales_profit).
    for shop in shops:
        shop_margin, _ = await _finance_margin(
            db, [shop], current_user.id, period_days, cost_by_nm
        )
        per_shop_margin[shop.shop_uid] = shop_margin

    # ── Chart revenue: агрегация по дням (заказы, как и revenue выше) ───────
    chart_by_date: dict[str, Decimal] = {}
    for order in priced_orders:
        day = order.order_date.date().isoformat() if isinstance(order.order_date, datetime) else str(order.order_date)[:10]
        chart_by_date[day] = chart_by_date.get(day, Decimal("0")) + Decimal(str(order.price))
    chart_revenue = [
        {"date": day, "value": float(value)}
        for day, value in sorted(chart_by_date.items())
    ]

    # ── Маржа по дням ── окно sales_profit одно на период, поэтому в графике ──
    # одна точка на конец ряда выручки: итоговая маржа окна. Нет finance-строк
    # (margin_pct is None) → точки нет: 0% врал бы, «нет данных» — честно.
    margin_value: float | None = float(margin_pct) if margin_pct is not None else None
    chart_margin = (
        [{"date": str(chart_revenue[-1]["date"]), "value": margin_value}]
        if margin_value is not None and chart_revenue
        else []
    )

    # ── Trend: сравнение с предыдущим периодом ─────────────────────────────
    stmt_prev = (
        select(MarketplaceOrder)
        .where(
            MarketplaceOrder.shop_uid.in_(shop_uids),
            MarketplaceOrder.record_type == "order",
            MarketplaceOrder.order_date >= prev_period_start,
            MarketplaceOrder.order_date < prev_period_end,
        )
    )
    result = await db.execute(stmt_prev)
    previous_orders = result.scalars().all()
    previous_non_cancelled: list[MarketplaceOrder] = []
    for order in previous_orders:
        try:
            raw = json.loads(order.raw_data or "{}")
            if not raw.get("isCancel", False):
                previous_non_cancelled.append(order)
        except (json.JSONDecodeError, TypeError):
            previous_non_cancelled.append(order)
    previous_unknown = [o for o in previous_non_cancelled if not has_confirmed_order_price_basis(o)]
    previous_priced = [o for o in previous_non_cancelled if has_confirmed_order_price_basis(o)]
    prev_revenue = sum((Decimal(str(o.price)) for o in previous_priced), Decimal("0"))

    revenue_pct: float | None = None if unknown_price_orders or previous_unknown else 0.0
    if revenue_pct is not None and prev_revenue > 0 and revenue is not None:
        revenue_pct = float((revenue - prev_revenue) / prev_revenue * 100)

    has_data = orders_count > 0 or buyouts > 0

    # ── sync_health: были ли ошибки синка у магазинов пользователя ──────────
    # WB statistics-api (429 и др.) приводит к частичным данным: orders есть,
    # sales — нет. Клиент должен видеть «частичные данные», а не пустой график.
    from ..sync import get_sync_status

    sync_health = "ok"
    health_errors: list[str] = []
    for s in shops:
        sync_job = await get_sync_status(s.shop_uid, db)
        if sync_job is None:
            continue
        sync_meta = sync_job.to_dict().get("metadata") or {}
        for stage_name, stage_info in (sync_meta.get("stages") or {}).items():
            if not isinstance(stage_info, dict):
                continue
            stage_err = stage_info.get("sales_error")
            if not stage_err and stage_info.get("complete") is False:
                # Провал стадии finance: период остался неполным, старые
                # данные показываются, но новых нет → честный partial.
                stage_err = stage_info.get("message") or "period incomplete"
            if stage_err:
                sync_health = "partial"
                health_errors.append(f"{s.shop_uid}/{stage_name}: {stage_err}")

    # ── Таблица магазинов: те же период и набор магазинов, что у KPI ──────────
    # Магазин без данных за период не показываем — иначе таблица рисует нули,
    # которых нет ни в KPI, ни в БД.
    stores_payload: list[dict[str, Any]] = []
    for s in shops:
        stat = by_shop.get(s.shop_uid)
        if not stat or (stat["orders"] == 0 and stat["sales"] == 0):
            continue
        shop_margin = per_shop_margin.get(s.shop_uid)
        stores_payload.append(
            {
                "id": s.marketplace or "wb",
                "name": s.shop_name or s.name or s.shop_ref or s.shop_uid,
                "count": 1,
                "color": _marketplace_color(s.marketplace),
                "revenue": (
                    float(stat["revenue"])
                    if stat["revenue_known_orders"] > 0 or stat["revenue_unknown_orders"] == 0
                    else None
                ),
                "revenue_status": (
                    "unknown" if stat["revenue_unknown_orders"] and not stat["revenue_known_orders"]
                    else "partial" if stat["revenue_unknown_orders"]
                    else "known"
                ),
                "revenue_known_orders": stat["revenue_known_orders"],
                "revenue_unknown_orders": stat["revenue_unknown_orders"],
                "orders": stat["orders"],
                "margin": round(float(shop_margin), 1) if shop_margin is not None else None,
                "pulse": "normal" if (shop_margin or 0) >= 15 else "warning",
                "trend": ("up" if revenue_pct >= 0 else "down") if revenue_pct is not None else "unknown",
            }
        )

    response = {
        "revenue": float(revenue) if revenue is not None else None,
        "revenue_status": revenue_status,
        "revenue_known_orders": len(priced_orders),
        "revenue_unknown_orders": len(unknown_price_orders),
        "orders": orders_count,
        "buyouts": buyouts,
        "margin": margin_pct,
        # True — часть продаж без полной оценки прибыли (комиссия, логистика или себестоимость).
        "margin_estimated": margin_estimated,
        "currency": "RUB",
        "period": f"{period_days}d",
        "trend": {
            "revenue_pct": round(revenue_pct, 1) if revenue_pct is not None else None,
            "margin_pct": 0.0,
        },
        "chart": {"revenue": chart_revenue, "margin": chart_margin},
        "stores": stores_payload,
        "source": "marketplace_orders",
        "state": (
            "not_connected" if not shops
            else "partial" if sync_health == "partial" or (has_data and revenue_status != "known")
            else "success" if has_data
            else "empty"
        ),
        "has_data": has_data,
        "sync_health": {
            "status": sync_health,
            "errors": health_errors,
        },
    }
    if not has_data:
        response["empty_reason"] = "no_data_period"

    # FB-EVT-01: first_value_viewed — только когда показаны реальные цифры:
    # state=success (не not_connected/empty/partial), маржа не None, есть себестоимость.
    cost_ready = bool(cost_by_nm)
    if response["state"] == "success" and margin_value is not None and cost_ready:
        try:
            await _write_first_value_viewed(db, current_user.id, margin_value, cost_ready)
        except Exception:  # noqa: BLE001
            logging.getLogger(__name__).warning(
                "FB-EVT-01: first_value_viewed writer failed (non-blocking)"
            )

    return response


@router.get("/recent-actions")
async def get_recent_actions(
    limit: int = Query(default=20, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(_get_session),
):
    """Последние действия пользователя.

    Возвращает список действий из UserAction, отсортированных по дате.
    """
    # Tenant isolation: только действия текущего пользователя (UserAction.user_id).
    stmt = (
        select(UserAction)
        .where(UserAction.user_id == current_user.id)
        .order_by(UserAction.applied_at.desc())
        .limit(limit)
    )
    result = await db.execute(stmt)
    actions = result.scalars().all()

    return [
        {
            "id": a.id,
            "type": a.action_type,
            "title": a.action_type.replace("_", " ").title(),
            "impact_rub": 0,
            "created_at": a.applied_at.isoformat() if a.applied_at else None,
            "applied": True,
        }
        for a in actions
    ]


@router.get("/alerts")
async def get_alerts(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(_get_session),
):
    """Алерты дашборда.

    Возвращает список алертов на основе состояния аккаунта пользователя.
    """
    alerts = []

    # Проверяем подключённые магазины только текущего пользователя (P0 §2.4):
    # глобальный подсчёт XRayRun ломал tenant isolation — активность другого
    # пользователя могла подавить или вызвать алерт текущему.
    stmt_shops = select(func.count(Shop.id)).where(
        Shop.user_id == f"user_{current_user.id}",
        Shop.deleted_at.is_(None),
    )
    result = await db.execute(stmt_shops)
    shops_count = int(result.scalar() or 0)

    if shops_count == 0:
        alerts.append({
            "severity": "info",
            "title": "Подключите магазин",
            "body": "Для получения аналитики подключите ваш магазин",
            "cta_url": "/onboarding/connect",
        })

    # Проверяем наличие платежей
    stmt_payments = (
        select(func.count(Payment.id))
        .join(User, Payment.user_id == User.id)
        .where(
            Payment.user_id == current_user.id,
            Payment.status == "succeeded",
            _real_user_email_clause(),
        )
    )
    result = await db.execute(stmt_payments)
    payments_count = result.scalar() or 0

    if payments_count == 0:
        alerts.append({
            "severity": "warning",
            "title": "Нет платежей",
            "body": "У вас пока нет успешных платежей",
            "cta_url": "/billing",
        })

    # Проверяем Trust Score
    if current_user.trust_score < 30:
        alerts.append({
            "severity": "warning",
            "title": "Низкий Trust Score",
            "body": f"Ваш Trust Score: {current_user.trust_score}. "
                   "Повысьте его для получения доступа к функциям",
            "cta_url": "/trust",
        })

    return alerts


@router.get("/store-health")
async def get_store_health(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(_get_session),
) -> dict[str, Any]:
    """Статус интеграций только для магазинов текущего пользователя (P0 §2.3).

    Отсутствующая запись Shop означает not_connected, а не error.
    В ответ не включаются токены, сырые payload или внутренние тексты ошибок.
    """
    provider_keys = ("wb", "ozon", "yam")
    providers: dict[str, dict[str, Any]] = {
        key: {
            "status": "not_connected",
            "connected": False,
            "shop_count": 0,
            "sync_error_count": 0,
        }
        for key in provider_keys
    }

    owner_key = f"user_{current_user.id}"
    result = await db.execute(
        select(Shop)
        .where(
            Shop.user_id == owner_key,
            Shop.deleted_at.is_(None),
        )
        .order_by(Shop.id)
    )
    shops = result.scalars().all()

    aliases = {
        "wildberries": "wb",
        "wb": "wb",
        "ozon": "ozon",
        "yam": "yam",
        "yandex_market": "yam",
        "yandex-market": "yam",
        "yandex market": "yam",
    }

    from ..sync import get_sync_status

    for shop in shops:
        raw_marketplace = (shop.marketplace or "").strip().lower()
        provider = aliases.get(raw_marketplace)
        if provider is None:
            # Не угадываем провайдера, если в БД неизвестное значение.
            continue

        item = providers[provider]
        item["connected"] = True
        item["shop_count"] += 1
        if item["status"] == "not_connected":
            item["status"] = "connected"

        try:
            sync_job = await get_sync_status(shop.shop_uid, db)
        except Exception:  # noqa: BLE001
            # Для существующего магазина ошибка чтения состояния синка —
            # техническая ошибка; не раскрываем исключение клиенту.
            item["status"] = "error"
            item["sync_error_count"] += 1
            continue

        if sync_job is None:
            # Магазин подключён, но sync-state ещё отсутствует.
            continue

        sync_meta = sync_job.to_dict().get("metadata") or {}
        stages = sync_meta.get("stages") or {}
        for stage_info in stages.values():
            if not isinstance(stage_info, dict):
                continue

            has_stage_error = bool(stage_info.get("sales_error")) or (
                stage_info.get("complete") is False
            )
            if has_stage_error:
                item["status"] = "error"
                item["sync_error_count"] += 1

    return {
        "providers": providers,
        "has_connected_shop": any(
            item["connected"] for item in providers.values()
        ),
    }


@router.get("/health")
async def get_health(
    db: AsyncSession = Depends(_get_session),
):
    """Health check для дашборда (§14).

    Возвращает статус и временные метки последних событий.
    """
    # Последний платёж
    stmt_last_payment = (
        select(func.max(Payment.paid_at))
        .where(Payment.status == "succeeded")
    )
    result = await db.execute(stmt_last_payment)
    last_payment_at = result.scalar()

    # Последнее действие пользователя
    stmt_last_action = select(func.max(UserAction.applied_at))
    result = await db.execute(stmt_last_action)
    last_user_action_at = result.scalar()

    return {
        "status": "ok",
        "last_payment_at": last_payment_at.isoformat() if last_payment_at else None,
        "last_user_action_at": (
            last_user_action_at.isoformat() if last_user_action_at else None
        ),
    }


@router.post("/sync/global")
async def sync_global(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(_get_session),
):
    """Глобальная синхронизация всех магазинов пользователя.

    Проверяет rate-limit (15 минут между запусками) и запускает фоновый sync.
    Возвращает 429 если синк запускался менее 15 минут назад.
    """
    now = datetime.now(UTC)
    from ..sync import _ensure_table

    await _ensure_table(db)

    # A running request is shared across API processes through the database.
    # Expired heartbeats become an explicit interrupted result before a retry.
    active_run = await _active_global_sync_run(db, current_user.id, now=now)
    if active_run is not None:
        return {
            "status": "syncing",
            "message": "Синхронизация уже выполняется",
            "run_id": active_run.id,
        }

    # ── Проверка rate-limit по времени последнего успешного синка ───────────────
    # Берём max(finished_at) из sync_state по всем магазинам пользователя
    from sqlalchemy import text as sql_text

    result = await db.execute(
        sql_text(
            """
            SELECT MAX(s.finished_at)
            FROM sync_state s
            JOIN shops sh ON sh.shop_uid = s.shop_uid
            WHERE sh.user_id = :user_id AND sh.deleted_at IS NULL
              AND s.status = 'active'
              AND s.finished_at IS NOT NULL
            """
        ),
        {"user_id": f"user_{current_user.id}"},
    )
    last_sync_at = result.scalar()

    if last_sync_at:
        # SQLite возвращает naive datetime — добавляем tzinfo
        last_sync_dt = datetime.fromisoformat(last_sync_at)
        if last_sync_dt.tzinfo is None:
            last_sync_dt = last_sync_dt.replace(tzinfo=UTC)
        elapsed_sec = (now - last_sync_dt).total_seconds()
        if elapsed_sec < GLOBAL_SYNC_RATE_LIMIT_SEC:
            retry_after = int(GLOBAL_SYNC_RATE_LIMIT_SEC - elapsed_sec)
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail={
                    "status": "rate_limited",
                    "retry_after_seconds": retry_after,
                    "message": f"Слишком частые запросы к API маркетплейсов. Подождите {retry_after // 60} мин.",
                },
            )

    # ── Получаем список магазинов для синка ────────────────────────────────────
    stmt_shops = (
        select(Shop)
        .where(Shop.user_id == f"user_{current_user.id}", Shop.deleted_at.is_(None))
        .order_by(Shop.id)
    )
    result = await db.execute(stmt_shops)
    shops = result.scalars().all()

    if not shops:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Нет подключённых магазинов для синхронизации",
        )

    # Persist acceptance before scheduling work. The partial unique index on
    # user_id/status is the final cross-process guard against duplicate runs.
    run_id = str(uuid.uuid4())
    run = GlobalSyncRun(
        id=run_id,
        user_id=current_user.id,
        status="syncing",
        shops_count=len(shops),
        failed_shop_count=0,
        started_at=now,
        heartbeat_at=now,
    )
    db.add(run)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        active_run = await _active_global_sync_run(db, current_user.id)
        if active_run is not None:
            return {
                "status": "syncing",
                "message": "Синхронизация уже выполняется",
                "run_id": active_run.id,
            }
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Не удалось зарегистрировать синхронизацию",
        ) from None

    # ── Запускаем фоновый sync для всех магазинов ──────────────────────────────
    from ..sync import _track, run_sync

    shop_uids = [shop.shop_uid for shop in shops]
    shop_session_maker = get_session_maker(
        get_engine(os.getenv("CRM_DB_PATH", "crm_app/data/crm.db"))
    )

    async def _run_all_shops() -> None:
        heartbeat_task = asyncio.create_task(
            _global_sync_heartbeat(shop_session_maker, run_id)
        )
        failures = 0
        try:
            for shop_uid in shop_uids:
                try:
                    async with shop_session_maker() as shop_db:
                        job = await run_sync(shop_uid, shop_db)
                    if getattr(job, "status", None) != "active":
                        failures += 1
                except asyncio.CancelledError:
                    raise
                except Exception:
                    logger.exception("Global sync failed for shop %s", shop_uid)
                    failures += 1
            await _finish_global_sync_run(
                shop_session_maker,
                run_id,
                result_status="partial" if failures else "complete",
                failed_shop_count=failures,
            )
        except asyncio.CancelledError:
            await _finish_global_sync_run(
                shop_session_maker,
                run_id,
                result_status="interrupted",
                failed_shop_count=failures,
            )
            raise
        except Exception:
            logger.exception("Global sync run failed")
            await _finish_global_sync_run(
                shop_session_maker,
                run_id,
                result_status="error",
                failed_shop_count=failures,
            )
        finally:
            heartbeat_task.cancel()
            with suppress(asyncio.CancelledError):
                await heartbeat_task

    background_coro = _run_all_shops()
    try:
        task = asyncio.create_task(background_coro)
    except RuntimeError:
        background_coro.close()
        await _finish_global_sync_run(
            shop_session_maker,
            run_id,
            result_status="error",
            failed_shop_count=0,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Не удалось запустить синхронизацию",
        ) from None
    _GLOBAL_SYNC_TASKS[current_user.id] = task
    _track(task)

    def _forget_finished_task(finished_task: asyncio.Task[None]) -> None:
        if _GLOBAL_SYNC_TASKS.get(current_user.id) is finished_task:
            _GLOBAL_SYNC_TASKS.pop(current_user.id, None)

    task.add_done_callback(_forget_finished_task)

    return {
        "status": "syncing",
        "message": "Синхронизация запущена",
        "shops_count": len(shops),
        "run_id": run_id,
    }


@router.get("/sync/global/status")
async def sync_global_status(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(_get_session),
):
    """Return the durable status of the current user's latest global sync."""
    result = await db.execute(
        select(GlobalSyncRun)
        .where(GlobalSyncRun.user_id == current_user.id)
        .order_by(GlobalSyncRun.started_at.desc(), GlobalSyncRun.id.desc())
        .limit(1)
    )
    run = result.scalar_one_or_none()
    if run is None:
        return {"status": "idle"}
    if run.status == "syncing":
        run = await _active_global_sync_run(db, current_user.id) or run
    return {
        "status": run.status,
        "run_id": run.id,
        "shops_count": run.shops_count,
        "failed_shop_count": run.failed_shop_count,
    }