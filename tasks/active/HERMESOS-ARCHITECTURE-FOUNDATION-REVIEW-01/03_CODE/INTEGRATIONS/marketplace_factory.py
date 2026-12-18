"""Единая точка входа расчёта выплаты и маржи по маркетплейсам.

Зачем: формулы выплат у МП разные (WB — кВВ + эквайринг + логистика по
объёму; Ozon — сегментированная комиссия + последняя миля + логистика;
ЯМ — комиссия категории + платёжный перевод + мили). Вызывающему коду
(например, ``api/modules.py::_unit_econ``) не нужно знать эти различия —
он спрашивает: «сколько заплатит маркетплейс и какая будет маржа».

Формулы здесь не дублируются: фабрика только маршрутизирует запрос в
изолированный калькулятор конкретного МП (``wb_calc``/``ozon_calc``/
``yam_calc``) и приводит его ответ к единому виду::

    {"payout": 788.7, "margin_rub": 388.7, "margin_percent": 38.87, ...}

Маржа считается одинаково для всех МП: ``payout − cost``. Процент маржи —
от цены, которую передал вызывающий (``price``), а не от цены покупателя:
у WB СПП — справочная величина и выплату продавца не уменьшает, поэтому
сравнение МП между собой идёт по одной базе.
"""

from __future__ import annotations

import inspect
from collections.abc import Callable
from typing import Any

from . import ozon_calc, wb_calc, yam_calc

#: Канонические имена маркетплейсов.
MARKETPLACES: tuple[str, ...] = ("wb", "ozon", "yam")

#: Алиасы ввода → каноническое имя. Ключи сравниваются без регистра.
_MARKETPLACE_ALIASES: dict[str, str] = {
    "wb": "wb",
    "wildberries": "wb",
    "вайлдберриз": "wb",
    "вб": "wb",
    "ozon": "ozon",
    "ozon.ru": "ozon",
    "ozon_ru": "ozon",
    "озон": "ozon",
    "yam": "yam",
    "ym": "yam",
    "yandex": "yam",
    "yandex_market": "yam",
    "яндекс": "yam",
    "яндекс_маркет": "yam",
}

#: Маршрутизация: каноническое имя МП → его калькулятор выплаты.
_CALCULATORS: dict[str, Callable[..., dict]] = {
    "wb": wb_calc.calculate_payout,
    "ozon": ozon_calc.calculate_payout,
    "yam": yam_calc.calculate_payout,
}


def normalize_marketplace(marketplace: str) -> str:
    """Привести имя МП к каноническому (``Wildberries`` → ``wb``).

    Raises:
        ValueError: если имя пустое, не строка или МП не поддерживается.
    """
    if not isinstance(marketplace, str):
        raise ValueError(f"marketplace должен быть строкой, получено: {type(marketplace).__name__}")
    key = marketplace.strip().lower()
    canonical = _MARKETPLACE_ALIASES.get(key)
    if canonical is None:
        raise ValueError(
            f"Неизвестный маркетплейс: {marketplace!r}. Поддерживаются: {list(MARKETPLACES)} "
            f"(алиасы: {sorted(_MARKETPLACE_ALIASES)})"
        )
    return canonical


def _resolve_kwargs(
    canonical: str,
    calculator: Callable[..., dict],
    kwargs: dict[str, Any],
) -> dict[str, Any]:
    """Проверить, что калькулятор МП примет переданные параметры.

    Опечатка в имени параметра (``fee`` вместо ``fee_percent``) не должна
    молча превращаться в расчёт по ставке по умолчанию — это ошибка в деньгах,
    поэтому неизвестные параметры отвергаются.

    Raises:
        TypeError: если передан неизвестный параметр или пропущен обязательный.
    """
    parameters = inspect.signature(calculator).parameters
    unknown = sorted(set(kwargs) - set(parameters))
    if unknown:
        accepted = sorted(name for name in parameters if name != "price")
        raise TypeError(
            f"Калькулятор {canonical} не принимает параметры {unknown}. Допустимые: {accepted}"
        )

    missing = sorted(
        name
        for name, param in parameters.items()
        if name not in ("price", "kwargs")
        and param.default is inspect.Parameter.empty
        and param.kind
        in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
        and name not in kwargs
    )
    if missing:
        raise TypeError(f"Для {canonical} обязательны параметры: {missing}")
    return kwargs


def calculate_marketplace_payout(
    marketplace: str,
    price: float,
    cost: float,
    **kwargs: Any,
) -> dict:
    """Посчитать выплату и маржу по любому поддерживаемому МП.

    Args:
        marketplace: ``wb``/``wildberries``, ``ozon``, ``yam``/``yandex_market``
            (без учёта регистра, см. ``_MARKETPLACE_ALIASES``).
        price: Цена товара (для WB — РРЦ), ₽.
        cost: Себестоимость единицы, ₽. Обязательна: маржа при нулевой
            себестоимости — завышенная прибыль, то есть враньё клиенту.
        **kwargs: Параметры конкретного МП, которые принимает его калькулятор
            (например, ``kvv_percent``/``spp_percent`` для WB,
            ``fee_percent`` для ЯМ, ``category_tier`` для Ozon).

    Returns:
        Единый ответ::

            {
              "marketplace": "wb",
              "price": 1000.0,
              "cost": 400.0,
              "payout": 788.7,          # сколько заплатит МП
              "margin_rub": 388.7,      # payout − cost
              "margin_percent": 38.87,  # margin_rub / price × 100
              "details": {...},         # полная разбивка от калькулятора МП
            }

        ``payout``, ``margin_rub`` и ``margin_percent`` присутствуют всегда.

    Raises:
        ValueError: неизвестный МП; ``price <= 0``; ``cost <= 0``; а также
            ошибки валидации ставок от калькулятора МП.
        TypeError: неизвестный или пропущенный параметр для этого МП.
    """
    canonical = normalize_marketplace(marketplace)

    price = float(price)
    cost = float(cost)
    if price <= 0:
        raise ValueError(f"Цена должна быть больше нуля, получено: {price}")
    if cost <= 0:
        raise ValueError(
            f"Себестоимость должна быть больше нуля, получено: {cost}. "
            "Маржа по нулевой себестоимости завышена — сначала введите затраты."
        )

    calculator = _CALCULATORS[canonical]
    details = calculator(price=price, **_resolve_kwargs(canonical, calculator, dict(kwargs)))

    payout = float(details["payout"])
    margin_rub = payout - cost
    margin_percent = margin_rub / price * 100.0

    return {
        "marketplace": canonical,
        "price": round(price, 2),
        "cost": round(cost, 2),
        "payout": round(payout, 2),
        "margin_rub": round(margin_rub, 2),
        "margin_percent": round(margin_percent, 2),
        "details": details,
    }
