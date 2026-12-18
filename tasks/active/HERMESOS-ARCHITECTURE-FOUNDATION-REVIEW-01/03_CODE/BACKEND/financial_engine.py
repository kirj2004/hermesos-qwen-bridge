"""Единый расчёт чистой прибыли (КВВ) по строке продажи.

Формулы перенесены из crm_app/api/modules.py без изменений: порядок
вычитаний сохранён, поэтому float-результаты совпадают побитово.

Модуль — чистая арифметика: без I/O, без FastAPI и SQLAlchemy. Решение
«какую ветку использовать» (finance-API или оценка) принимает вызывающий
код по данным из БД; здесь — только сами формулы.

None означает «данных нет», а не ноль: см. financial-null-semantics.

Этап 2: Decimal + Estimator/ActualLedger.
Все денежные вычисления выполняются через Decimal; отсутствующие данные
не подменяются нулем или произвольным default (§5 ТЗ).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from enum import Enum
from typing import Any

from frozendict import frozendict

# Константы округления
CENT = Decimal("0.01")
HUNDRED = Decimal("100")


def _to_decimal(value: Any) -> Decimal | None:
    """Привести к Decimal. None → None, float/str/int → Decimal(str(value))."""
    if value is None:
        return None
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value))
    except (ValueError, TypeError, ArithmeticError):
        return None


def _money(value: Decimal) -> Decimal:
    """Округлить до копеек (ROUND_HALF_UP)."""
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


# ──────────────────────────────────────────────────────────────────────────────
# Legасу функции (float API) — сохранены для обратной совместимости
# ──────────────────────────────────────────────────────────────────────────────

def calculate_wb_commission(
    total_price: float | None,
    discount_percent: float | None,
    spp_percent: float | None,
) -> float | None:
    """Комиссия WB по строке продажи: totalPrice × (скидка + СПП) / 100."""
    if total_price is None or discount_percent is None or spp_percent is None:
        return None
    return total_price * (discount_percent + spp_percent) / 100


def calculate_wb_acquiring(
    price_with_disc: float,
    acquiring_percent: float = 2.13,
) -> float:
    """Эквайринг WB: priceWithDisc × ставка / 100. По умолчанию ставка v3 = 2.13%."""
    return price_with_disc * acquiring_percent / 100


def calculate_wb_logistics(
    price_with_disc: float,
    for_pay: float | None,
    commission: float | None,
    acquiring: float,
) -> float | None:
    """Логистика WB = priceWithDisc − forPay − комиссия − эквайринг, не ниже 0."""
    if for_pay is None or commission is None:
        return None
    return max(0.0, price_with_disc - for_pay - commission - acquiring)


def estimated_net_profit(
    price_with_disc: float,
    commission: float,
    delivery: float | None,
    cost: float | None,
) -> float | None:
    """Оценочная прибыль: priceWithDisc - (commission + delivery) - cost."""
    if delivery is None or cost is None:
        return None
    return price_with_disc - commission - delivery - cost


def finance_net_profit(
    for_pay: float,
    cost: float,
    penalty: float,
    storage: float,
    deduction: float,
) -> float:
    """Прибыль по finance-отчёту WB: forPay - cost - penalty - storage - deduction."""
    return for_pay - cost - penalty - storage - deduction


def apply_advert_cost(net_profit: float | None, advert_cost: float) -> float | None:
    """Прибыль после вычета рекламы, выделенной на строку продажи."""
    return None if net_profit is None else net_profit - advert_cost


# ──────────────────────────────────────────────────────────────────────────────
# Decimal API — новые функции для Estimator/ActualLedger
# ──────────────────────────────────────────────────────────────────────────────

class AmountBasis(Enum):
    """База цены для расчёта."""
    SELLER_PRICE_AFTER_SELLER_DISCOUNT = "seller_price_after_seller_discount"  # priceWithDisc
    ACTUAL_ITEM_PROCEEDS = "actual_item_proceeds"  # forPay / net item proceeds


@dataclass(frozen=True)
class MoneyAmount:
    """Цена с указанием базы для §11 тестов."""
    value: Decimal
    basis: AmountBasis


class WbEstimateTariff:
    """Тариф для Estimator WB."""

    def __init__(
        self,
        effective_commission_percent: Decimal,
        payment_service_percent: Decimal,
        logistics_rub: Decimal,
    ) -> None:
        self.effective_commission_percent = effective_commission_percent
        self.payment_service_percent = payment_service_percent
        self.logistics_rub = logistics_rub


def estimate_wb_payout(
    seller_price: MoneyAmount,
    tariff: WbEstimateTariff,
) -> dict[str, Decimal]:
    """
    Прогноз выплаты WB по цене продавца и тарифу.

    Правило: принимает ТОЛЬКО цену продавца после скидки продавца
    (AmountBasis.SELLER_PRICE_AFTER_SELLER_DISCOUNT). Передача forPay/
    ACTUAL_ITEM_PROCEEDS вызывает ValueError.
    """
    if seller_price.basis != AmountBasis.SELLER_PRICE_AFTER_SELLER_DISCOUNT:
        raise ValueError("Estimator WB принимает только цену продавца после скидки продавца")

    price = seller_price.value

    commission = _money(price * tariff.effective_commission_percent / HUNDRED)
    payment_service = _money(price * tariff.payment_service_percent / HUNDRED)
    logistics = tariff.logistics_rub

    total_deductions = commission + payment_service + logistics
    estimated_payout = price - total_deductions

    return {
        "seller_price_basis": price,
        "commission": commission,
        "payment_service": payment_service,
        "logistics": logistics,
        "total_deductions": total_deductions,
        "estimated_payout": _money(estimated_payout),
    }


def wb_actual_profit(
    actual_item_proceeds_net_of_commission_and_payment: Decimal,
    cogs: Decimal,
    separate_actual_expenses: Decimal,
    recognized_compensations: Decimal = Decimal("0"),
) -> Decimal:
    """
    Фактическая прибыль по WB.

    Вход: уже нетто-начисление (forPay) — комиссия и платёжная услуга УЖЕ ВЫЧЕТЫ.
    Вычитаем: себестоимость + отдельные расходы (логистика не в forPay, штрафы, хранение).
    Добавляем: признанные компенсации.

    НЕ вычитаем комиссию и платёжную услугу второй раз.
    """
    return _money(
        actual_item_proceeds_net_of_commission_and_payment
        - cogs
        - separate_actual_expenses
        + recognized_compensations
    )


# ──────────────────────────────────────────────────────────────────────────────
# TariffSnapshot (конфиг для Ozon/ЯМ Estimator)
# ──────────────────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class TariffSnapshot:
    """Снимок тарифа на дату операции (для Estimator Ozon/ЯМ)."""
    marketplace: str
    seller_account_id: str
    category_id: str
    sku: str
    fulfillment_model: str
    effective_from: date
    effective_to: date | None
    sale_commission_percent: Decimal | None
    payment_service_percent: Decimal | None
    payment_transfer_percent: Decimal | None
    payment_acceptance_per_distinct_sku: Decimal | None
    logistics_rule_id: str | None
    source_kind: str
    source_reference: str
    source_payload_hash: str | None
    schema_version: str
    retrieved_at: datetime
    verified_at: datetime
    status: str  # "active" | "missing" | "expired"


def estimate_ozon_settlement(
    seller_price: Decimal,
    tariff: TariffSnapshot,
    payment_service_rub: Decimal,
    logistics_rub: Decimal,
) -> dict[str, Decimal]:
    """
    Прогноз выплаты Ozon.

    Требует актуальный подтверждённый тариф (tariff.status == "active"
    и sale_commission_percent не None). Иначе — ValueError.
    """
    if tariff.status != "active" or tariff.sale_commission_percent is None:
        raise ValueError("Оценка Ozon требует актуального подтверждённого тарифа")

    commission = _money(seller_price * tariff.sale_commission_percent / HUNDRED)
    payment_service = payment_service_rub
    logistics = logistics_rub

    total_deductions = commission + payment_service + logistics
    estimated_payout = seller_price - total_deductions

    return {
        "seller_price": seller_price,
        "commission": commission,
        "payment_service": payment_service,
        "logistics": logistics,
        "total_deductions": total_deductions,
        "estimated_payout": _money(estimated_payout),
    }


# ──────────────────────────────────────────────────────────────────────────────
# ActualLedger — фактический учёт
# ──────────────────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class ActualFact:
    """Фактическая финансовая операция из отчёта площадки."""
    operation_id: str
    transaction_id: str
    amount: Decimal
    kind: str  # "net_item_proceeds" | "commission" | "payment_service" | "logistics" | "compensation" | "penalty" | "storage" | "other"
    includes: frozenset[str]  # какие компоненты уже включены в amount


class ActualLedger:
    """
    Накопитель фактов для одного заказа/транзакции.

    Защита от двойного учёта: если факт с kind="net_item_proceeds"
    уже включает {"commission", "payment_service"}, добавить отдельный
    факт kind="commission" с тем же transaction_id нельзя.
    """

    def __init__(self) -> None:
        self._facts: list[ActualFact] = []

    def add(self, fact: ActualFact) -> None:
        # Проверка дубля комиссии/услуги
        if fact.kind in ("commission", "payment_service"):
            for existing in self._facts:
                if (
                    existing.transaction_id == fact.transaction_id
                    and existing.kind == "net_item_proceeds"
                    and fact.kind in existing.includes
                ):
                    raise ValueError(f"{fact.kind} уже включен в net_item_proceeds для транзакции {fact.transaction_id}")
        self._facts.append(fact)

    def total(self) -> Decimal:
        """Сумма всех фактов (прибыль/убыток по транзакции)."""
        return _money(sum(f.amount for f in self._facts))

    def get_facts(self) -> list[ActualFact]:
        return list(self._facts)


# ──────────────────────────────────────────────────────────────────────────────
# Яндекс Маркет: платёжный перевод по графику
# ──────────────────────────────────────────────────────────────────────────────

# Ставки из data/tariffs/yandex_market/payment_transfer.json
_YM_SCHEDULES = frozendict({
    "weekly_4w": Decimal("1.6"),
    "weekly_2w": Decimal("2.3"),
    "weekly_1w": Decimal("2.8"),
    "daily": Decimal("3.3"),
})


def yandex_payment_transfer_fee(
    price: Decimal,
    schedule: str,
    dbs_paid_directly_to_seller: bool = False,
) -> Decimal:
    """
    Платёжный перевод ЯМ по графику выплат.

    Args:
        price: Цена товара.
        schedule: График выплат (weekly_4w, weekly_2w, weekly_1w, daily).
        dbs_paid_directly_to_seller: Для DBS с прямой оплатой продавцу — 0%.

    Returns:
        Сумма платёжного перевода в рублях (Decimal, округлена до копеек).
    """
    if dbs_paid_directly_to_seller:
        return Decimal("0")

    rate_percent = _YM_SCHEDULES.get(schedule)
    if rate_percent is None:
        raise ValueError(f"Неизвестный график выплат ЯМ: {schedule}")

    return _money(price * rate_percent / HUNDRED)


# ──────────────────────────────────────────────────────────────────────────────
# Обратная совместимость: алиасы для старых импортов
# ──────────────────────────────────────────────────────────────────────────────

# DEFAULT_ACQUIRING_PERCENT уже импортируется из wb_calc
# Переэкспортируем для legacy-кода
try:
    from .marketplaces.wb_calc import DEFAULT_ACQUIRING_PERCENT
except ImportError:
    DEFAULT_ACQUIRING_PERCENT = 2.13

# Экспорт для тестов §11

# Экспорт для тестов §11
__all__ = [
    "DEFAULT_ACQUIRING_PERCENT",
    "ActualFact",
    "ActualLedger",
    "AmountBasis",
    "MoneyAmount",
    "TariffSnapshot",
    "WbEstimateTariff",
    "apply_advert_cost",
    "calculate_wb_acquiring",
    "calculate_wb_commission",
    "calculate_wb_logistics",
    "estimate_ozon_settlement",
    "estimate_wb_payout",
    "estimated_net_profit",
    "finance_net_profit",
    "wb_actual_profit",
    "yandex_payment_transfer_fee",
]
