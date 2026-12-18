"""Subscription — апгрейды, даунгрейды, микротранзакции, скидки.

Деньги считаются в Decimal: float даёт ошибки округления
(0.1 + 0.2 != 0.3), а в биллинге это копейки, которые
накапливаются в расхождения с платежным провайдером.

Pro-rata при апгрейде:
    доплата = (New − Base) × Осталось / Всего

Правила:
- минимум 3 дня до апгрейда (иначе апгрейд не имеет смысла);
- 2+ апгрейда за 30 дней → флаг для ручной проверки;
- B2B — только со следующего цикла;
- даунгрейд — только со следующего цикла (возврат не делаем).

Модуль чистый: не ходит в БД, работает с in-memory Subscription.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

logger = logging.getLogger(__name__)

# ── Тарифы ───────────────────────────────────────────────────────────────────

#: Цены тарифов в рублях. Decimal, не float.
TIER_PRICES: dict[str, Decimal] = {
    "free": Decimal("0"),
    "basic": Decimal("2900"),
    "full": Decimal("12000"),
    "autopilot": Decimal("5000"),
    "enterprise": Decimal("30000"),
}

#: Порядок тарифов для сравнения (upgrade/downgrade).
TIER_ORDER: dict[str, int] = {
    "free": 0,
    "basic": 1,
    "autopilot": 2,
    "full": 3,
    "enterprise": 4,
}

#: Человекочитаемые названия тарифов для API responses.
TIER_NAMES: dict[str, str] = {
    "free": "Free",
    "basic": "Базовый",
    "autopilot": "Автопилот",
    "full": "Полный",
    "enterprise": "Enterprise",
}

#: Legacy-тарифы → маппинг на актуальные.
LEGACY_TIER_MAP: dict[str, str] = {
    "start": "basic",
    "pro": "full",
    "business": "autopilot",
}

#: Минимальное число дней до апгрейда.
MIN_DAYS_BEFORE_UPGRADE = 3

#: Окно, в котором считается частота апгрейдов.
UPGRADE_FLAG_WINDOW_DAYS = 30

#: Число апгрейдов за окно, после которого ставится флаг.
UPGRADE_FLAG_THRESHOLD = 2

#: Скидки за предоплату (месяцы → коэффициент скидки).
#: 1 мес — без скидки (ежемесячно, recurring).
#: 3 мес — 10%, 6 мес — 15%, 12 мес — 20%.
PERIOD_DISCOUNTS: dict[int, Decimal] = {
    1: Decimal("0"),
    3: Decimal("0.10"),
    6: Decimal("0.15"),
    12: Decimal("0.20"),
}

#: Legacy-маппинг для обратной совместимости.
LONG_TERM_DISCOUNTS: dict[int, Decimal] = {
    3: Decimal("10"),
    6: Decimal("15"),
    9: Decimal("22"),
    12: Decimal("30"),
}

#: Цены микротранзакций (фичи).
MICRO_TX_SINGLE = Decimal("700")
MICRO_TX_BUNDLE_3 = Decimal("1500")

#: Число фич, с которого выгоднее Автопилот.
MICRO_TX_AUTOPILOT_HINT = 5

STATUS_ACTIVE = "active"
STATUS_CANCELLED = "cancelled"


class SubscriptionError(RuntimeError):
    """Ошибка при работе с подпиской."""


@dataclass
class Subscription:
    """Подписка пользователя."""

    user_id: int
    tier: str
    started_at: datetime
    ends_at: datetime
    price: Decimal
    status: str = STATUS_ACTIVE
    is_b2b: bool = False

    def total_days(self) -> int:
        """Полная длительность подписки в днях."""
        start = self.started_at
        end = self.ends_at
        if start.tzinfo is None:
            start = start.replace(tzinfo=UTC)
        if end.tzinfo is None:
            end = end.replace(tzinfo=UTC)
        return max(0, (end - start).days)

    def days_left(self, now: datetime | None = None) -> int:
        """Дней до конца подписки."""
        now = now or datetime.now(UTC)
        end = self.ends_at
        if end.tzinfo is None:
            end = end.replace(tzinfo=UTC)
        return max(0, (end - now).days)

    def to_dict(self) -> dict[str, Any]:
        return {
            "user_id": self.user_id,
            "tier": self.tier,
            "started_at": self.started_at.isoformat(),
            "ends_at": self.ends_at.isoformat(),
            "price": str(self.price),
            "status": self.status,
            "is_b2b": self.is_b2b,
        }


def _now() -> datetime:
    return datetime.now(UTC)


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _money(value: Decimal) -> Decimal:
    """Округляет деньги до копеек (2 знака)."""
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def tier_price(tier: str) -> Decimal:
    """Цена тарифа.

    Raises:
        SubscriptionError: если тариф неизвестен.
    """
    if tier not in TIER_PRICES:
        known = ", ".join(TIER_PRICES)
        raise SubscriptionError(f"Неизвестный тариф: {tier!r}. Известные: {known}")
    return TIER_PRICES[tier]


def calc_price(tier: str, months: int) -> Decimal:
    """Цена подписки на N месяцев со скидкой.

    Для months=1 — без скидки (ежемесячная подписка, recurring).
    Для months=3 — 10%, 6 — 15%, 12 — 20% скидка на весь период.

    Args:
        tier: тариф (basic, autopilot, full, enterprise).
        months: 1, 3, 6 или 12.

    Returns:
        Итоговая цена (Decimal, 2 знака).

    Raises:
        SubscriptionError: если тариф или период неизвестен.
    """
    if tier not in TIER_PRICES:
        known = ", ".join(TIER_PRICES)
        raise SubscriptionError(f"Неизвестный тариф: {tier!r}. Известные: {known}")
    if months not in PERIOD_DISCOUNTS:
        known = ", ".join(str(m) for m in PERIOD_DISCOUNTS)
        raise SubscriptionError(f"Неизвестный период: {months!r}. Известные: {known}")

    base = TIER_PRICES[tier]
    discount = PERIOD_DISCOUNTS[months]
    return (base * months * (1 - discount)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


# ── Pro-rata ─────────────────────────────────────────────────────────────────


def calc_prorata(
    base_tier: str,
    new_tier: str,
    days_left: int,
    total_days: int,
) -> Decimal:
    """Считает доплату за апгрейд по pro-rata.

    Формула: (New − Base) × Осталось / Всего.

    Args:
        base_tier: текущий тариф.
        new_tier: новый тариф.
        days_left: сколько дней осталось от текущего периода.
        total_days: полная длительность текущего периода.

    Returns:
        Доплата в рублях (Decimal, 2 знака). Ноль, если разница
        отрицательная (это даунгрейд, доплаты нет).

    Raises:
        SubscriptionError: если total_days <= 0.
    """
    if total_days <= 0:
        raise SubscriptionError(f"total_days должен быть положительным: {total_days}")

    new_price = tier_price(new_tier)
    base_price = tier_price(base_tier)
    diff = new_price - base_price

    if diff <= 0:
        return _money(Decimal("0"))

    remaining = Decimal(days_left) / Decimal(total_days)
    return _money(diff * remaining)


# ── Апгрейд ──────────────────────────────────────────────────────────────────


def upgrade_mem(
    sub: Subscription,
    new_tier: str,
    now: datetime | None = None,
    upgrade_history: list[datetime] | None = None,
) -> dict[str, Any]:
    """Апгрейд подписки с pro-rata доплатой.

    Args:
        sub: текущая подписка.
        new_tier: целевой тариф.
        now: текущее время.
        upgrade_history: даты прошлых апгрейдов (для флага частоты).

    Returns:
        Словарь с доплатой, новым тарифом и флагом (если нужен).

    Raises:
        SubscriptionError: если новый тариф не выше текущего,
            апгрейд недоступен B2B в середине цикла, или до конца
            периода меньше MIN_DAYS_BEFORE_UPGRADE.
    """
    now = _aware(now or _now())

    if new_tier not in TIER_ORDER:
        raise SubscriptionError(f"Неизвестный тариф: {new_tier!r}")
    if TIER_ORDER[new_tier] <= TIER_ORDER[sub.tier]:
        raise SubscriptionError(
            f"Апгрейд возможен только на тариф выше: {sub.tier} → {new_tier}"
        )

    if sub.is_b2b:
        raise SubscriptionError("B2B: апгрейд только со следующего цикла")

    days_left = sub.days_left(now)
    if days_left < MIN_DAYS_BEFORE_UPGRADE:
        raise SubscriptionError(
            f"До конца периода {days_left} дн. — минимум {MIN_DAYS_BEFORE_UPGRADE} для апгрейда"
        )

    total = sub.total_days()
    prorata = calc_prorata(sub.tier, new_tier, days_left, total)

    # Флаг при частых апгрейдах.
    flagged = False
    if upgrade_history:
        window = timedelta(days=UPGRADE_FLAG_WINDOW_DAYS)
        recent = [ts for ts in upgrade_history if (now - _aware(ts)) <= window]
        if len(recent) + 1 >= UPGRADE_FLAG_THRESHOLD:
            flagged = True

    result = {
        "user_id": sub.user_id,
        "from_tier": sub.tier,
        "to_tier": new_tier,
        "prorata_amount": str(prorata),
        "days_left": days_left,
        "total_days": total,
        "flagged": flagged,
    }

    sub.tier = new_tier
    sub.price = tier_price(new_tier)
    return result


def downgrade_mem(
    sub: Subscription,
    new_tier: str,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Даунгрейд — только со следующего цикла, без возврата.

    Args:
        sub: текущая подписка.
        new_tier: целевой тариф.
        now: текущее время.

    Returns:
        Словарь с планом даунгрейда.

    Raises:
        SubscriptionError: если тариф не ниже текущего.
    """
    now = _aware(now or _now())

    if new_tier not in TIER_ORDER:
        raise SubscriptionError(f"Неизвестный тариф: {new_tier!r}")
    if TIER_ORDER[new_tier] >= TIER_ORDER[sub.tier]:
        raise SubscriptionError(
            f"Даунгрейд возможен только на тариф ниже: {sub.tier} → {new_tier}"
        )

    return {
        "user_id": sub.user_id,
        "from_tier": sub.tier,
        "to_tier": new_tier,
        "effective_from": sub.ends_at.isoformat(),
        "refund": "0.00",
        "message": "Даунгрейд вступит в силу со следующего цикла",
    }


# ── Микротранзакции ──────────────────────────────────────────────────────────


def add_micro_tx_mem(feature_count: int) -> dict[str, Any]:
    """Считает стоимость микротранзакций.

    Правила: 1 фича — 700 руб./мес, 3 фичи — 1500 руб./мес (пакет),
    5+ — подсказка про Автопилот.

    Args:
        feature_count: число подключаемых фич.

    Returns:
        Словарь со стоимостью и подсказкой.

    Raises:
        SubscriptionError: если число фич не положительное.
    """
    if feature_count <= 0:
        raise SubscriptionError(f"Число фич должно быть положительным: {feature_count}")

    if feature_count >= MICRO_TX_AUTOPILOT_HINT:
        autopilot = tier_price("autopilot")
        return {
            "feature_count": feature_count,
            "price": str(_money(MICRO_TX_SINGLE * feature_count)),
            "hint": f"Выгоднее Автопилот — {autopilot} руб./мес",
            "recommend_autopilot": True,
        }

    if feature_count == 3:
        return {
            "feature_count": feature_count,
            "price": str(_money(MICRO_TX_BUNDLE_3)),
            "hint": "Пакет из 3 фич",
            "recommend_autopilot": False,
        }

    price = _money(MICRO_TX_SINGLE * feature_count)
    return {
        "feature_count": feature_count,
        "price": str(price),
        "hint": "3 фичи — пакет за 1500 руб./мес",
        "recommend_autopilot": False,
    }


# ── Скидки за срок ───────────────────────────────────────────────────────────


def apply_long_term_discount_mem(
    tier: str,
    months: int,
) -> dict[str, Any]:
    """Считает цену тарифа со скидкой за длительный срок.

    Args:
        tier: тариф.
        months: срок в месяцах (3/6/9/12).

    Returns:
        Словарь: базовая цена за месяц, скидка, итог за месяц и за срок.

    Raises:
        SubscriptionError: если срок не из списка.
    """
    if months not in LONG_TERM_DISCOUNTS:
        known = ", ".join(str(m) for m in sorted(LONG_TERM_DISCOUNTS))
        raise SubscriptionError(f"Срок {months} мес. не поддерживается. Доступно: {known}")

    base_month = tier_price(tier)
    discount_pct = LONG_TERM_DISCOUNTS[months]
    factor = (Decimal("100") - discount_pct) / Decimal("100")

    month_price = _money(base_month * factor)
    total = _money(month_price * months)
    savings = _money(base_month * months - total)

    return {
        "tier": tier,
        "months": months,
        "base_month_price": str(_money(base_month)),
        "discount_pct": str(discount_pct),
        "month_price": str(month_price),
        "total_price": str(total),
        "savings": str(savings),
    }


# ── Persistence (SQLAlchemy) ────────────────────────────────────────────────


def _is_session(obj: Any) -> bool:
    """Отличает AsyncSession от Subscription."""
    return hasattr(obj, "execute") and hasattr(obj, "commit")


async def get_subscription(db: Any, user_id: int) -> Any | None:
    """Активная подписка пользователя или None."""
    from sqlalchemy import select

    from .db import Subscription as SubRow

    stmt = (
        select(SubRow)
        .where(SubRow.user_id == user_id, SubRow.status == STATUS_ACTIVE)
        .order_by(SubRow.id.desc())
        .limit(1)
    )
    result = await db.execute(stmt)
    return result.scalars().first()


async def _log_trust_event(
    db: Any,
    user_id: int,
    event_type: str,
    score_delta: int = 0,
) -> Any:
    """Пишет TrustEvent — след каждого действия с подпиской."""
    from .db import TrustEvent

    event = TrustEvent(user_id=user_id, event_type=event_type, score_delta=score_delta)
    db.add(event)
    return event


async def upgrade_db(
    db: Any,
    user_id: int,
    new_tier: str,
    current_tier: str | None = None,
    now: datetime | None = None,
) -> Any:
    """Апгрейд подписки в БД с pro-rata доплатой.

    Если подписки нет — создаёт её на new_tier. Если есть — обновляет
    тариф, считает pro-rata от остатка периода и пишет TrustEvent.

    Args:
        db: AsyncSession.
        user_id: пользователь.
        new_tier: целевой тариф.
        current_tier: текущий тариф (если подписки в БД ещё нет).
        now: текущее время.

    Returns:
        ORM-модель Subscription.

    Raises:
        SubscriptionError: при неверном тарифе, отсутствии подписки
            для апгрейда или нарушении правил (мин. 3 дня, B2B).
    """
    now = _aware(now or _now())

    # Маппинг legacy-тарифов
    new_tier = LEGACY_TIER_MAP.get(new_tier, new_tier)

    row = await get_subscription(db, user_id)

    if new_tier not in TIER_ORDER:
        known = ", ".join(TIER_ORDER)
        raise SubscriptionError(f"Неизвестный тариф: {new_tier!r}. Известные: {known}")

    if row is None:
        # Первая подписка — просто создаём, pro-rata не нужна.
        if current_tier and TIER_ORDER.get(new_tier, 0) <= TIER_ORDER.get(current_tier, 0):
            raise SubscriptionError(
                f"Апгрейд возможен только на тариф выше: {current_tier} → {new_tier}"
            )
        from .db import Subscription as SubRow

        row = SubRow(
            user_id=user_id,
            tier=new_tier,
            started_at=now,
            ends_at=now + timedelta(days=30),
            price=tier_price(new_tier),
            status=STATUS_ACTIVE,
        )
        db.add(row)
        await _log_trust_event(db, user_id, "subscription_created", 0)
        await db.commit()
        await db.refresh(row)
        return row

    if row.is_b2b:
        raise SubscriptionError("B2B: апгрейд только со следующего цикла")

    days_left = max(0, (_aware(row.ends_at) - now).days)
    if days_left < MIN_DAYS_BEFORE_UPGRADE:
        raise SubscriptionError(
            f"До конца периода {days_left} дн. — минимум {MIN_DAYS_BEFORE_UPGRADE} для апгрейда"
        )

    if TIER_ORDER.get(new_tier, -1) <= TIER_ORDER.get(row.tier, -1):
        raise SubscriptionError(
            f"Апгрейд возможен только на тариф выше: {row.tier} → {new_tier}"
        )

    total = max(1, (_aware(row.ends_at) - _aware(row.started_at)).days)
    prorata = calc_prorata(row.tier, new_tier, days_left, total)

    row.tier = new_tier
    row.price = tier_price(new_tier)
    await _log_trust_event(db, user_id, f"upgrade:{new_tier}:{prorata}", 0)
    await db.commit()
    await db.refresh(row)
    return row


async def downgrade_db(
    db: Any,
    user_id: int,
    new_tier: str,
    now: datetime | None = None,
) -> Any:
    """Даунгрейд подписки в БД со следующего цикла.

    Тариф НЕ меняется сразу — сохраняется status=downgrade_pending,
    применится при следующем process_recurring. TrustEvent фиксирует действие.
    Возврат не делается.

    Raises:
        SubscriptionError: если подписки нет или тариф не ниже текущего.
    """
    from .db import SubscriptionStatus

    row = await get_subscription(db, user_id)
    if row is None:
        raise SubscriptionError(f"У пользователя {user_id} нет активной подписки")

    if TIER_ORDER.get(new_tier, -1) >= TIER_ORDER.get(row.tier, -1):
        raise SubscriptionError(
            f"Даунгрейд возможен только на тариф ниже: {row.tier} → {new_tier}"
        )

    row.status = SubscriptionStatus.downgrade_pending
    row.next_tier = new_tier
    await _log_trust_event(db, user_id, f"downgrade:{new_tier}", 0)
    await db.commit()
    await db.refresh(row)
    return row


async def add_micro_tx_db(
    db: Any,
    user_id: int,
    feature_count: int,
    now: datetime | None = None,
) -> Any:
    """Микротранзакция в БД: увеличивает цену подписки на стоимость фич.

    Raises:
        SubscriptionError: если подписки нет или число фич неверно.
    """
    row = await get_subscription(db, user_id)
    if row is None:
        raise SubscriptionError(f"У пользователя {user_id} нет активной подписки")

    calc = add_micro_tx_mem(feature_count)
    delta = Decimal(calc["price"])

    row.price = _money(Decimal(str(row.price)) + delta)
    await _log_trust_event(db, user_id, f"micro_tx:{feature_count}", 0)
    await db.commit()
    await db.refresh(row)
    return row


async def apply_long_term_discount_db(
    db: Any,
    user_id: int,
    months: int,
    now: datetime | None = None,
) -> Any:
    """Скидка за длительный срок в БД: продлевает период и снижает цену.

    Raises:
        SubscriptionError: если подписки нет или срок не поддерживается.
    """
    row = await get_subscription(db, user_id)
    if row is None:
        raise SubscriptionError(f"У пользователя {user_id} нет активной подписки")

    calc = apply_long_term_discount_mem(row.tier, months)

    row.price = Decimal(calc["month_price"])
    row.ends_at = _aware(row.ends_at) + timedelta(days=30 * months)
    await _log_trust_event(db, user_id, f"long_term:{months}", 0)
    await db.commit()
    await db.refresh(row)
    return row


# ── Диспетчеры: память (sync) / БД (async) ──────────────────────────────────


def upgrade(*args, **kwargs):
    """Апгрейд: с сессией — в БД, с Subscription — в памяти."""
    if args and _is_session(args[0]):
        return upgrade_db(*args, **kwargs)
    return upgrade_mem(*args, **kwargs)


def downgrade(*args, **kwargs):
    """Даунгрейд: с сессией — в БД, с Subscription — в памяти."""
    if args and _is_session(args[0]):
        return downgrade_db(*args, **kwargs)
    return downgrade_mem(*args, **kwargs)


def add_micro_tx(*args, **kwargs):
    """Микротранзакция: с сессией — в БД, иначе — расчёт цены."""
    if args and _is_session(args[0]):
        return add_micro_tx_db(*args, **kwargs)
    return add_micro_tx_mem(*args, **kwargs)


def apply_long_term_discount(*args, **kwargs):
    """Скидка за срок: с сессией — в БД, иначе — расчёт цены."""
    if args and _is_session(args[0]):
        return apply_long_term_discount_db(*args, **kwargs)
    return apply_long_term_discount_mem(*args, **kwargs)


# ── Совместимость с app.py (async-обёртки) ───────────────────────────────────


async def upgrade_async(
    sub: Subscription,
    new_tier: str,
    now: datetime | None = None,
    upgrade_history: list[datetime] | None = None,
) -> dict[str, Any]:
    """Async-обёртка upgrade для роутов FastAPI."""
    return upgrade_mem(sub, new_tier, now=now, upgrade_history=upgrade_history)


async def downgrade_async(
    sub: Subscription,
    new_tier: str,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Async-обёртка downgrade для роутов FastAPI."""
    return downgrade_mem(sub, new_tier, now=now)


async def add_micro_tx_async(feature_count: int) -> dict[str, Any]:
    """Async-обёртка add_micro_tx для роутов FastAPI."""
    return add_micro_tx_mem(feature_count)


async def apply_long_term_discount_async(tier: str, months: int) -> dict[str, Any]:
    """Async-обёртка apply_long_term_discount для роутов FastAPI."""
    return apply_long_term_discount_mem(tier, months)


# ── Лимиты магазинов и SKU по тарифу ────────────────────────────────────────

#: Лимит магазинов для тарифа. None = безлимит.
SHOP_LIMITS: dict[str, int | None] = {
    "free": 1,
    "basic": 3,
    "autopilot": 10,
    "full": None,
    "enterprise": None,
}

#: Лимит SKU для тарифа. None = безлимит.
SKU_LIMITS: dict[str, int | None] = {
    "free": 10,
    "basic": 100,
    "autopilot": 1000,
    "full": None,
    "enterprise": None,
}

#: Лимит AI-вызовов (LLM) на магазин в сутки. None = безлимит.
#:
#: Считаются только реальные вызовы LLM: скан без ``OPENROUTER_API_KEY``
#: работает на заглушках и квоту не расходует. Квота отдельная для каждого
#: магазина и обнуляется сменой календарных суток UTC.
AI_DAILY_LIMITS: dict[str, int | None] = {
    "free": 10,
    "basic": 100,
    "autopilot": 500,
    "full": 2000,
    "enterprise": None,
}


async def get_user_tier(db: Any, user_id: int) -> str:
    """Тариф пользователя из активной подписки или 'free'."""
    row = await get_subscription(db, user_id)
    if row is None:
        return "free"
    return LEGACY_TIER_MAP.get(row.tier, row.tier)


async def check_shop_limit(db: Any, user_id: int) -> None:
    """Проверить лимит магазинов перед подключением нового.

    Raises:
        HTTPException(402): лимит исчерпан.
    """
    from fastapi import HTTPException, status
    from sqlalchemy import func, select

    from .db import Shop

    tier = await get_user_tier(db, user_id)
    limit = SHOP_LIMITS.get(tier, 1)
    if limit is None:
        return
    count = await db.scalar(
        select(func.count())
        .select_from(Shop)
        .where(Shop.user_id == f"user_{user_id}", Shop.deleted_at.is_(None))
    )
    if count is None:
        count = 0
    if count >= limit:
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail=(
                f"Достигнут лимит магазинов для тарифа {tier} ({limit}). "
                f"Апгрейд → /account/billing/upgrade"
            ),
        )


async def check_sku_limit(db: Any, user_id: int, new_sku_count: int) -> None:
    """Проверить лимит SKU перед добавлением товаров.

    Raises:
        HTTPException(402): лимит исчерпан.
    """
    from fastapi import HTTPException, status

    tier = await get_user_tier(db, user_id)
    limit = SKU_LIMITS.get(tier, 10)
    if limit is None:
        return
    if new_sku_count > limit:
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail=f"Достигнут лимит SKU для тарифа {tier} ({limit})",
        )


# ── Лимит AI-вызовов (S6) ───────────────────────────────────────────────────


def _ai_usage_day() -> Any:
    """Календарная дата UTC — ключ суточного счётчика AI-вызовов."""
    from datetime import UTC, datetime

    return datetime.now(UTC).date()


async def ai_calls_today(db: Any, shop_id: int, day: Any = None) -> int:
    """Сколько реальных AI-вызовов магазин потратил за ``day`` (по умолчанию — сегодня)."""
    from sqlalchemy import select

    from .db import AiUsageDaily

    day = day or _ai_usage_day()
    used = await db.scalar(
        select(AiUsageDaily.calls).where(
            AiUsageDaily.shop_id == shop_id, AiUsageDaily.day == day
        )
    )
    return int(used or 0)


async def check_ai_daily_limit(db: Any, shop_id: int, user_id: int) -> tuple[int | None, int]:
    """Проверить суточную квоту AI-вызовов магазина перед постановкой скана.

    Возвращает ``(limit, used)``: ``limit is None`` — тариф безлимитный
    (enterprise), ``used`` — сколько вызовов уже потрачено сегодня.
    Тариф без подписки — ``free``.

    Проверку надо делать СИНХРОННО в обработчике запроса: из ``BackgroundTasks``
    код ответа до клиента уже не доходит, 429 там превратился бы в тихий лог.

    Raises:
        HTTPException(429): суточный лимит тарифа исчерпан.
    """
    from fastapi import HTTPException, status

    tier = await get_user_tier(db, user_id)
    limit = AI_DAILY_LIMITS.get(tier, AI_DAILY_LIMITS["free"])
    used = await ai_calls_today(db, shop_id)
    if limit is None:
        return None, used
    if used >= limit:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=(
                f"Дневной лимит AI-вызовов для тарифа {tier} исчерпан: "
                f"{used} из {limit} за сегодня. "
                "Апгрейд → /account/billing/upgrade"
            ),
        )
    return limit, used


async def register_ai_call(db: Any, shop_id: int, day: Any = None) -> int:
    """Учесть один реальный AI-вызов магазина и вернуть новое значение счётчика.

    UPSERT по ``(shop_id, day)``: атомарный инкремент без гонки
    «прочитал-прибавил-записал» при параллельных сканах. Вызывать только после
    реального вызова LLM — заглушка квоту не расходует.
    """
    from sqlalchemy.dialects.sqlite import insert as sqlite_insert

    from .db import AiUsageDaily

    day = day or _ai_usage_day()
    stmt = sqlite_insert(AiUsageDaily).values(shop_id=shop_id, day=day, calls=1)
    await db.execute(
        stmt.on_conflict_do_update(
            index_elements=["shop_id", "day"],
            set_={"calls": AiUsageDaily.calls + 1},
        )
    )
    await db.commit()
    return await ai_calls_today(db, shop_id, day)


# ── Paywall: доступ к фичам по тарифу ───────────────────────────────────────


#: Минимальный тариф для фичи. Фичи, которых нет в словаре, свободны.
FEATURE_MIN_TIER: dict[str, str] = {
    "margin_control": "basic",
    "unit_econ": "basic",
    "bulk_cost": "free",
    "xray_full": "basic",
    "auto_pricing": "autopilot",
    "competitor_monitor": "autopilot",
    "full_audit": "full",
    "api_access": "enterprise",
    # Алиасы из спецификации S2
    "xray": "basic",
    "predictive_stock": "basic",
    "abc_xyz": "basic",
    "forecast": "basic",
    "auto_rules": "autopilot",
    "white_label": "enterprise",
    # Фичи S3: отчёты/SEO/ответы на отзывы — с Базового
    "reviews_reply": "basic",    # Аудит удержаний WB: штрафы, хранение — с Базового
    "finance_audit": "basic",
    "pdf_reports": "basic",
    "seo": "basic",
}

#: Лимит X-ray за месяц для тарифа basic.
XRAY_LIMIT_BASIC = 10

#: Лимит прогнозов ARIMAX за месяц.
FORECAST_LIMIT_BASIC = 20
FORECAST_LIMIT_AUTOPILOT = 100
FORECAST_LIMIT_FULL = None  # безлимит
FORECAST_LIMIT_ENTERPRISE = None  # безлимит

#: Лимит PDF-отчётов за месяц.
PDF_LIMIT_BASIC = 10
PDF_LIMIT_AUTOPILOT = 50
PDF_LIMIT_FULL = None  # безлимит

#: Тарифы, открытые в Beta. Апгрейд только free → basic, остальные «Скоро».
BETA_UPGRADE_TARGETS: frozenset[str] = frozenset({"basic", "autopilot", "full", "enterprise"})

#: Длительность периода подписки по умолчанию (дней).
DEFAULT_PERIOD_DAYS = 30

#: Фичи микротранзакций: id → (название, цена за месяц).
MICRO_TX_FEATURES: dict[str, tuple[str, Decimal]] = {
    "extra_sku_500": ("Дополнительные SKU (500 шт)", Decimal("1500")),
    "extra_shop": ("Дополнительные магазины", Decimal("700")),
}


def feature_min_tier(feature: str) -> str | None:
    """Минимальный тариф для фичи или None, если фича доступна всем."""
    return FEATURE_MIN_TIER.get(feature)


def micro_tx_catalog() -> list[dict[str, str]]:
    """Каталог микротранзакций для модалки «Добавить фичу»."""
    return [
        {"id": fid, "name": name, "price": str(_money(price))}
        for fid, (name, price) in MICRO_TX_FEATURES.items()
    ]


async def check_feature_access(
    db: Any,
    user_id: int,
    feature: str,
    *,
    raise_http: bool = False,
    user_tier: str | None = None,
) -> bool:
    """Есть ли у пользователя доступ к фиче.

    Тариф берётся из активной подписки; нет подписка → free.

    Production callers MUST use raise_http=True.

    Args:
        db: AsyncSession.
        user_id: пользователь.
        feature: идентификатор фичи (например, margin_control).
        raise_http: если True, поднимает HTTPException вместо bool.
        user_tier: текущий тариф (для сообщений об ошибке).

    Returns:
        True, если тариф пользователя не ниже минимального для фичи.

    Raises:
        HTTPException(400): неизвестная фича (при raise_http=True).
        HTTPException(402): фича недоступна на текущем тарифе (при raise_http=True).
    """
    from fastapi import HTTPException, status

    required = FEATURE_MIN_TIER.get(feature)
    if required is None:
        if raise_http:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Unknown feature: {feature}. Add to FEATURE_MIN_TIER registry.",
            )
        logger.warning("Unknown feature %r — returning True for backward compat", feature)
        return True  # обратная совместимость: неизвестная фича = свободная

    row = await get_subscription(db, user_id)
    current = user_tier or (LEGACY_TIER_MAP.get(row.tier, row.tier) if row is not None else "free")

    if TIER_ORDER.get(current, 0) < TIER_ORDER.get(required, 0):
        if raise_http:
            tier_name = TIER_NAMES.get(required, required)
            # FB-EVT-01 writer: paywall_shown — server-confirmed (before 402 raise)
            try:
                import hashlib
                import json

                from .db import SiteEvent
                session_hash = hashlib.sha256(str(user_id).encode()).hexdigest()
                event = SiteEvent(
                    event_name="paywall_shown",
                    props_json=json.dumps({"feature": feature, "required_tier": required}, ensure_ascii=False),
                    session_hash=session_hash,
                )
                from .db_context import get_session_factory
                async with get_session_factory()() as event_db:
                    event_db.add(event)
                    await event_db.commit()
            except Exception:  # noqa: BLE001
                logger.warning("FB-EVT-01: paywall_shown writer failed (non-blocking)")

            raise HTTPException(
                status_code=status.HTTP_402_PAYMENT_REQUIRED,
                detail={
                    "feature": feature,
                    "required_tier": required,
                    "required_tier_name": tier_name,
                    "message": f"Фича доступна на тарифе {tier_name}",
                },
            )
        return False

    # X-ray лимит для basic: 10 запусков в месяц
    if feature == "xray" and current == "basic":
        from sqlalchemy import text
        month_ago = datetime.now(UTC) - timedelta(days=30)
        result = await db.execute(
            text(
                "SELECT COUNT(*) FROM xray_runs xr "
                "JOIN shops s ON xr.shop_id = s.shop_uid "
                "WHERE s.user_id = :user_id AND xr.completed_at >= :month_ago"
            ),
            {"user_id": f"user_{user_id}", "month_ago": month_ago},
        )
        runs_this_month = result.scalar() or 0
        if runs_this_month >= XRAY_LIMIT_BASIC:
            if raise_http:
                raise HTTPException(
                    status_code=status.HTTP_402_PAYMENT_REQUIRED,
                    detail={
                        "feature": "xray",
                        "required_tier": "autopilot",
                        "required_tier_name": TIER_NAMES.get("autopilot", "Автопилот"),
                        "message": f"Лимит X-ray исчерпан: {runs_this_month}/{XRAY_LIMIT_BASIC} за месяц",
                        "limit": XRAY_LIMIT_BASIC,
                        "used": runs_this_month,
                    },
                )
            return False

    # Лимит прогнозов ARIMAX: 20/мес basic, 100/mес autopilot
    if feature == "forecast":
        from sqlalchemy import text

        forecast_limits = {
            "basic": FORECAST_LIMIT_BASIC,
            "autopilot": FORECAST_LIMIT_AUTOPILOT,
            "full": FORECAST_LIMIT_FULL,  # None = безлимит
            "enterprise": FORECAST_LIMIT_ENTERPRISE,  # None
        }
        limit = forecast_limits.get(current, FORECAST_LIMIT_BASIC)
        month_ago = datetime.now(UTC) - timedelta(days=30)
        result = await db.execute(
            text(
                "SELECT COUNT(*) FROM forecast_runs fr "
                "WHERE fr.user_id = :user_id AND fr.created_at >= :month_ago"
            ),
            {"user_id": f"user_{user_id}", "month_ago": month_ago},
        )
        runs_this_month = result.scalar() or 0
        if limit is not None and runs_this_month >= limit:
            if raise_http:
                next_tier = "autopilot" if current == "basic" else current
                raise HTTPException(
                    status_code=status.HTTP_402_PAYMENT_REQUIRED,
                    detail={
                        "feature": "forecast",
                        "required_tier": next_tier,
                        "required_tier_name": TIER_NAMES.get(next_tier, next_tier),
                        "message": f"Лимит прогнозов исчерпан: {runs_this_month}/{limit} за месяц",
                        "limit": limit,
                        "used": runs_this_month,
                    },
                )
            return False

    # Лимит PDF-отчётов: 10/мес basic, 50/мес autopilot, безлимит full
    if feature == "pdf_reports":
        from sqlalchemy import text

        pdf_limit = PDF_LIMIT_FULL if current == "full" else (
            PDF_LIMIT_AUTOPILOT if current == "autopilot" else PDF_LIMIT_BASIC
        )
        if pdf_limit is not None:
            month_ago = datetime.now(UTC) - timedelta(days=30)
            result = await db.execute(
                text(
                    "SELECT COUNT(*) FROM pdf_reports "
                    "WHERE user_id = :user_id AND generated_at >= :month_ago"
                ),
                {"user_id": user_id, "month_ago": month_ago},
            )
            pdfs_this_month = result.scalar() or 0
            if pdfs_this_month >= pdf_limit:
                if raise_http:
                    next_tier = "autopilot" if current == "basic" else "full"
                    raise HTTPException(
                        status_code=status.HTTP_402_PAYMENT_REQUIRED,
                        detail={
                            "feature": "pdf_reports",
                            "required_tier": next_tier,
                            "required_tier_name": TIER_NAMES.get(next_tier, next_tier),
                            "message": f"Лимит PDF-отчётов исчерпан: {pdfs_this_month}/{pdf_limit} за месяц",
                            "limit": pdf_limit,
                            "used": pdfs_this_month,
                        },
                    )
                return False

    return True


async def calculate_upgrade_prorata(
    db: Any,
    subscription_id: int,
    new_tier: str,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Расчёт доплаты за апгрейд по pro-rata.

    Формула доплаты: (New − Base) × Осталось / Всего — та же, что в
    calc_prorata, но с разбивкой на составляющие для модалки.

    Args:
        db: AsyncSession.
        subscription_id: ID подписки (subscriptions.id).
        new_tier: целевой тариф.
        now: текущее время.

    Returns:
        Словарь: base/new тарифы, дни (total/used/remaining),
        суммы (paid/used_amount/remaining_amount/surcharge),
        дата окончания нового периода.

    Raises:
        SubscriptionError: если подписка не найдена, тариф неизвестен,
            не выше текущего или ещё не открыт в Beta («Скоро»).
    """
    from sqlalchemy import select

    from .db import Subscription as SubRow

    now = _aware(now or _now())
    new_tier = LEGACY_TIER_MAP.get(new_tier, new_tier)

    if new_tier not in TIER_ORDER:
        known = ", ".join(TIER_ORDER)
        raise SubscriptionError(f"Неизвестный тариф: {new_tier!r}. Известные: {known}")
    if new_tier not in BETA_UPGRADE_TARGETS:
        raise SubscriptionError(f"Тариф {new_tier!r} пока недоступен — «Скоро»")

    result = await db.execute(select(SubRow).where(SubRow.id == subscription_id))
    row = result.scalars().first()
    if row is None:
        raise SubscriptionError(f"Подписка {subscription_id} не найдена")

    base_tier = LEGACY_TIER_MAP.get(row.tier, row.tier)
    if TIER_ORDER[new_tier] <= TIER_ORDER.get(base_tier, 0):
        raise SubscriptionError(
            f"Апгрейд возможен только на тариф выше: {base_tier} → {new_tier}"
        )

    started = _aware(row.started_at)
    ends = _aware(row.ends_at)
    total = max(1, (ends - started).days)
    used = min(total, max(0, (now - started).days))
    remaining = max(0, total - used)

    base_price = _money(Decimal(str(row.price)))
    new_price = tier_price(new_tier)

    paid = _money(base_price * total)
    used_amount = _money(base_price * used)
    remaining_amount = _money(base_price * remaining)
    surcharge = calc_prorata(base_tier, new_tier, remaining, total)

    return {
        "subscription_id": subscription_id,
        "user_id": row.user_id,
        "base_tier": base_tier,
        "new_tier": new_tier,
        "base_price": str(base_price),
        "new_price": str(new_price),
        "total_days": total,
        "used_days": used,
        "remaining_days": remaining,
        "paid": str(paid),
        "used_amount": str(used_amount),
        "remaining_amount": str(remaining_amount),
        "surcharge": str(surcharge),
        "amount": str(surcharge),
        "new_ends_at": (ends + timedelta(days=remaining)).isoformat(),
    }


async def apply_downgrade(
    db: Any,
    subscription_id: int,
    new_tier: str,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Планирует понижение тарифа со следующего цикла.

    Текущий период не трогается: тариф меняется в дату `ends_at`,
    возврат за неиспользованные дни не делается. Намерение
    фиксируется TrustEvent-ом.

    Args:
        db: AsyncSession.
        subscription_id: ID подписки.
        new_tier: целевой тариф (ниже текущего).
        now: текущее время.

    Returns:
        Словарь: откуда/куда, дата вступления, возврат.

    Raises:
        SubscriptionError: если подписка не найдена или тариф не ниже.
    """
    from sqlalchemy import select

    from .db import Subscription as SubRow

    now = _aware(now or _now())
    new_tier = LEGACY_TIER_MAP.get(new_tier, new_tier)

    if new_tier not in TIER_ORDER:
        raise SubscriptionError(f"Неизвестный тариф: {new_tier!r}")

    result = await db.execute(select(SubRow).where(SubRow.id == subscription_id))
    row = result.scalars().first()
    if row is None:
        raise SubscriptionError(f"Подписка {subscription_id} не найдена")

    base_tier = LEGACY_TIER_MAP.get(row.tier, row.tier)
    if TIER_ORDER[new_tier] >= TIER_ORDER.get(base_tier, 0):
        raise SubscriptionError(
            f"Даунгрейд возможен только на тариф ниже: {base_tier} → {new_tier}"
        )

    ends = _aware(row.ends_at)
    await _log_trust_event(db, row.user_id, f"downgrade_scheduled:{new_tier}", 0)
    await db.commit()

    return {
        "subscription_id": subscription_id,
        "user_id": row.user_id,
        "from_tier": base_tier,
        "to_tier": new_tier,
        "effective_from": ends.isoformat(),
        "refund": "0.00",
        "message": "Даунгрейд вступит в силу со следующего цикла",
    }