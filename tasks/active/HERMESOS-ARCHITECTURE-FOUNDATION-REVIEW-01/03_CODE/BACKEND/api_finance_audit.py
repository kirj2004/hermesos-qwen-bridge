#!/usr/bin/env python3
"""Аудит удержаний WB: штрафы, хранение, прочие удержания.

Эндпоинт:
- ``GET /api/modules/finance-audit`` — KPI + топ-5 товаров по штрафам +
  динамика по неделям + маркер качества данных.

Источник данных — ``wb_finance_reports`` (finance-api, отчёт о реализации).
Строки из незавершённых периодов синка (``wb_finance_sync_state.complete
== False``) не учитываются: частичный период дал бы заниженные суммы,
выглядящие как факт. Периоды без записи в sync-state считаются завершёнными
(наследие — синк до появления курсоров).

Требует тариф не ниже Basic (``finance_audit``). Тенант-изоляция — по
``WbFinanceReport.owner_id == shop.user_id``: чужие строки не читаются.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..api.auth import get_current_user
from ..db import Product, Shop, User, WbFinanceReport, WbFinanceSyncState
from ..db_context import get_db
from ..subscription import check_feature_access

router = APIRouter(prefix="/api/modules/finance-audit", tags=["modules"])

#: Фича модуля аудита удержаний.
_FEATURE_FINANCE_AUDIT = "finance_audit"

#: Плашка Data Quality: нет полных периодов синка — суммы оценочные.
_ESTIMATED_MESSAGE = "Данные уточняются, ждем синхронизацию"

#: Плашка Data Quality: есть хотя бы один полный период.
_ACTUAL_MESSAGE = "Данные из WB Finance API"


def _num(value: Any) -> float:
    """None → 0.0, иначе float. WB шлёт пустые суммы в части строк."""
    try:
        return float(value or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _week_start(date_str: str | None) -> str | None:
    """Дата начала ISO-недели (понедельник) для строки вида YYYY-MM-DD."""
    if not date_str:
        return None
    raw = str(date_str)[:10]
    try:
        # SQLite не хранит tzinfo; наивная дата недели — ок (DTZ007 заглушен).
        day = datetime.strptime(raw, "%Y-%m-%d")  # noqa: DTZ007
    except ValueError:
        return None
    return (day - timedelta(days=day.weekday())).strftime("%Y-%m-%d")


@router.get("")
@router.get("/")
async def get_finance_audit(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """KPI удержаний + топ-5 товаров по штрафам + динамика по неделям."""
    await check_feature_access(db, current_user.id, _FEATURE_FINANCE_AUDIT, raise_http=True)

    shop = await db.scalar(
        select(Shop).where(
            Shop.user_id == f"user_{current_user.id}",
            Shop.marketplace == "wb",
        )
    )
    if shop is None:
        raise HTTPException(
            status_code=400,
            detail="Нет подключенного магазина Wildberries. Подключите магазин во вкладке «Магазины».",
        )

    # Полнота периодов: complete=False → период ещё догружается.
    state_result = await db.execute(
        select(
            WbFinanceSyncState.date_from,
            WbFinanceSyncState.date_to,
            WbFinanceSyncState.complete,
        ).where(
            WbFinanceSyncState.shop_uid == shop.shop_uid,
            WbFinanceSyncState.owner_id == shop.user_id,
        )
    )
    state_rows = state_result.all()
    incomplete_periods = {
        (date_from, date_to)
        for date_from, date_to, complete in state_rows
        if not complete
    }
    complete_periods = {
        (date_from, date_to)
        for date_from, date_to, complete in state_rows
        if complete
    }

    rows_result = await db.execute(
        select(WbFinanceReport).where(
            WbFinanceReport.shop_uid == shop.shop_uid,
            WbFinanceReport.owner_id == shop.user_id,
            WbFinanceReport.marketplace == "wb",
        )
    )
    finance_rows = [
        fr
        for fr in rows_result.scalars().all()
        if (fr.date_from, fr.date_to) not in incomplete_periods
    ]

    penalty_total = 0.0
    storage_total = 0.0
    deduction_total = 0.0
    ops_count = 0

    by_nm: dict[str, dict[str, Any]] = {}
    by_week: dict[str, dict[str, float]] = {}

    for fr in finance_rows:
        penalty = _num(fr.penalty)
        storage = _num(fr.paid_storage)
        deduction = _num(fr.deduction)
        penalty_total += penalty
        storage_total += storage
        deduction_total += deduction
        ops_count += 1

        # Топ по товарам: nm_id — Float-колонка, приводим к int-строке.
        nm_raw = fr.nm_id
        try:
            nm_key = str(int(nm_raw)) if nm_raw else ""
        except (TypeError, ValueError):
            nm_key = ""
        bucket = by_nm.setdefault(
            nm_key, {"nm_id": nm_key or None, "penalty_total": 0.0, "ops_count": 0}
        )
        bucket["penalty_total"] += penalty
        bucket["ops_count"] += 1

        week = _week_start(fr.rr_date or fr.sale_dt)
        if week:
            agg = by_week.setdefault(
                week, {"penalty": 0.0, "storage": 0.0, "deduction": 0.0}
            )
            agg["penalty"] += penalty
            agg["storage"] += storage
            agg["deduction"] += deduction

    # Названия товаров для топа — из products (external_id = nmId).
    nm_ids = [b["nm_id"] for b in by_nm.values() if b["nm_id"]]
    names: dict[str, str] = {}
    if nm_ids:
        prod_result = await db.execute(
            select(Product.external_id, Product.name).where(
                Product.shop_id == shop.id,
                Product.external_id.in_(nm_ids),
            )
        )
        names = dict(prod_result.all())

    top_penalties = sorted(
        by_nm.values(), key=lambda b: abs(b["penalty_total"]), reverse=True
    )[:5]
    top_penalties = [
        {
            "nm_id": b["nm_id"],
            "name": names.get(b["nm_id"]),
            "penalty_total": round(b["penalty_total"], 2),
            "ops_count": b["ops_count"],
        }
        for b in top_penalties
    ]

    weekly = [
        {
            "week": week,
            "penalty": round(agg["penalty"], 2),
            "storage": round(agg["storage"], 2),
            "deduction": round(agg["deduction"], 2),
        }
        for week, agg in sorted(by_week.items())
    ][-12:]

    # Data Quality: нет полных периодов (или вовсе нет строк) → данные
    # оценочные, пока синк finance не отработает до конца.
    is_estimated = not (complete_periods and finance_rows)
    if not finance_rows:
        is_estimated = True

    return {
        "shop_uid": shop.shop_uid,
        "kpi": {
            "penalty_total": round(penalty_total, 2),
            "storage_total": round(storage_total, 2),
            "deduction_total": round(deduction_total, 2),
            "ops_count": ops_count,
        },
        "top_penalties": top_penalties,
        "weekly": weekly,
        "data_quality": {
            "is_estimated": is_estimated,
            "message": _ESTIMATED_MESSAGE if is_estimated else _ACTUAL_MESSAGE,
            "complete_periods": len(complete_periods),
            "rows": len(finance_rows),
        },
    }
