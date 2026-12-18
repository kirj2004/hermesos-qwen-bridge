"""Единый rate-limiter/retry для внешних API (Ozon, Яндекс Маркет).

Основано на tenacity (docs/v1.1_TECH_DEBT_AND_STABILITY.md, §4.3, уровень 2).

Политика:
  * Retry: httpx.HTTPStatusError с 429/500/502/503/504 + httpx.TransportError
    (сеть/таймаут). Прочие 4xx — terminal: повтор не поможет.
  * Пауза: Retry-After (delta-seconds или HTTP-date), иначе exponential
    backoff min=2s / max=60s с jitter.
  * Retry-After больше RETRY_AFTER_MAX не ждём — отдаём ответ сразу,
    чтобы стадия упала в partial явно, а не висела минутами.
  * Максимум 5 попыток (1 запрос + 4 повтора).

Паузы идут через AsyncRetrying(sleep=...) → asyncio.sleep; тесты
перехватывают tenacity_rate_limit_sleep или monkeypatch-ат asyncio.sleep.
"""
from __future__ import annotations

import asyncio
import logging
import random
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any

import httpx
from tenacity import AsyncRetrying, RetryCallState, retry_base, stop_after_attempt
from tenacity.wait import wait_base

logger = logging.getLogger(__name__)

RETRY_MAX_ATTEMPTS = 5  # 1 запрос + 4 повтора
RETRY_MIN_DELAY = 2.0  # сек, нижняя граница backoff
RETRY_MAX_DELAY = 60.0  # сек, потолок backoff
RETRY_AFTER_MAX = 120.0  # сек, Retry-After дольше не ждём
RETRYABLE_STATUSES = frozenset({429, 500, 502, 503, 504})


def parse_retry_after(value: str | None, now: datetime | None = None) -> float | None:
    """Разбирает Retry-After: delta-seconds или HTTP-date (RFC 9110).

    Возвращает секунды ожидания (>= 0) или None, если заголовка нет
    или он не разобран.
    """
    if not isinstance(value, str) or not value.strip():
        # Заголовок может прийти не строкой (тестовые MagicMock-ответы) —
        # не пытаемся парсить, уходим на exponential backoff.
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


async def tenacity_rate_limit_sleep(seconds: float) -> None:
    """Пауза между повторами. Отдельная функция, чтобы тесты не спали по-настоящему."""
    await asyncio.sleep(seconds)


class _RetryIfApiError(retry_base):
    """Retry только для retry-safe ошибок: 429/5xx и сетевые/таймаут-ошибки."""

    def __call__(self, retry_state: RetryCallState) -> bool:
        outcome = retry_state.outcome
        if outcome is None or not outcome.failed:
            return False
        exc = outcome.exception()
        if isinstance(exc, httpx.HTTPStatusError):
            return exc.response.status_code in RETRYABLE_STATUSES
        return isinstance(exc, httpx.TransportError)


class _WaitRetryAfterOrBackoff(wait_base):
    """Пауза: Retry-After из ответа, иначе exponential backoff с equal jitter.

    Retry-After длиннее ``retry_after_max`` не ждём — возвращаем 0, а сам
    retry-цикл прерываем (см. ``retry_on_retry_after_overflow``).
    """

    def __init__(self, retry_after_max: float = RETRY_AFTER_MAX) -> None:
        self.retry_after_max = retry_after_max

    def __call__(self, retry_state: RetryCallState) -> float:
        outcome = retry_state.outcome
        exc = outcome.exception() if outcome is not None and outcome.failed else None
        retry_after: float | None = None
        if isinstance(exc, httpx.HTTPStatusError):
            retry_after = parse_retry_after(exc.response.headers.get("Retry-After"))
        if retry_after is not None and retry_after > self.retry_after_max:
            # Превышение лимита: не спим. Основной код после первой же паузы
            # прервёт цикл через retry_on_retry_after_overflow.
            return 0.0
        if retry_after is not None:
            return max(retry_after, 0.0)
        # Equal jitter: [ceiling/2, ceiling], attempt 0 → [1, 2]
        ceiling = min(
            RETRY_MAX_DELAY, RETRY_MIN_DELAY * (2 ** (retry_state.attempt_number - 1))
        )
        return ceiling / 2 + random.uniform(0, ceiling / 2)  # noqa: S311 — jitter, не криптография


def retry_on_retry_after_overflow(retry_state: RetryCallState) -> None:
    """Прерывает retry-цикл, если Retry-After длиннее RETRY_AFTER_MAX.

    Вызывается как before_sleep: если предыдущая пауза была 0 при живом
    Retry-After — бросаем исходный HTTPStatusError (reraise-семантика).
    """
    outcome = retry_state.outcome
    exc = outcome.exception() if outcome is not None and outcome.failed else None
    if isinstance(exc, httpx.HTTPStatusError):
        retry_after = parse_retry_after(exc.response.headers.get("Retry-After"))
        if retry_after is not None and retry_after > RETRY_AFTER_MAX:
            raise exc


def _log_retry(label: str) -> Any:
    """Логирует повтор перед сном (before_sleep-хук tenacity)."""

    def log_it(retry_state: RetryCallState) -> None:
        outcome = retry_state.outcome
        exc = outcome.exception() if outcome is not None and outcome.failed else None
        name = type(exc).__name__ if exc is not None else "unknown"
        status = (
            getattr(getattr(exc, "response", None), "status_code", None)
            if isinstance(exc, httpx.HTTPStatusError)
            else None
        )
        detail = f"HTTP {status}" if status is not None else name
        logger.warning(
            "%s: %s, повтор через %.1fs [%d/%d]",
            label, detail, retry_state.upcoming_sleep,
            retry_state.attempt_number + 1, RETRY_MAX_ATTEMPTS,
        )

    return log_it


def build_api_retry(
    label: str,
    *,
    max_attempts: int = RETRY_MAX_ATTEMPTS,
    sleep: Any = tenacity_rate_limit_sleep,
    before_sleep: Any = retry_on_retry_after_overflow,
    after: Any = None,
) -> AsyncRetrying:
    """Собирает AsyncRetrying для внешних API (Ozon/ЯМ).

    ``sleep`` — точка инъекции пауз в тестах. ``label`` — префикс логов.
    ``before_sleep``/``after`` можно переопределить, чтобы добавить свои хуки
    (например, запись метрик retry) поверх штатного overflow-проверки и лога.
    """
    return AsyncRetrying(
        sleep=sleep,
        stop=stop_after_attempt(max_attempts),
        retry=_RetryIfApiError(),
        wait=_WaitRetryAfterOrBackoff(),
        before_sleep=before_sleep,
        after=after if after is not None else _log_retry(label),
        reraise=True,
    )


def _as_status_error(resp: httpx.Response) -> httpx.HTTPStatusError:
    """Строит HTTPStatusError для retryable-статуса.

    Реальный httpx сам поднимает его в raise_for_status(); здесь конструируем
    явно, чтобы retry-политика не зависела от типа объекта ответа (тесты
    подают MagicMock, у которого raise_for_status() не бросает).
    """
    request = getattr(resp, "request", None)
    if not isinstance(request, httpx.Request):
        request = httpx.Request("GET", "https://retry.internal/")
    return httpx.HTTPStatusError(
        f"HTTP {resp.status_code}", request=request, response=resp
    )


async def _send_with_retry(
    send: Any,
    max_retries: int,
    label: str,
    *,
    on_retryable: Any = None,
    on_retry: Any = None,
) -> httpx.Response:
    """Выполняет ``send()`` с tenacity retry (429/5xx + сеть, Retry-After).

    Возвращает последний httpx.Response (terminal 4xx и исчерпанные повторы —
    вызывающий разбирает статус сам). Исчерпание поднимает исходное исключение
    (reraise): HTTPStatusError или TransportError.

    Callbacks для метрик клиента:
      * ``on_retryable(resp)`` — на каждом retryable-ответе (до повтора);
      * ``on_retry(retry_state)`` — перед каждой паузой (счётчик повторов).
    """

    def _before_sleep(retry_state: RetryCallState) -> None:
        retry_on_retry_after_overflow(retry_state)
        if on_retry is not None:
            on_retry(retry_state)
        _log_retry(label)(retry_state)

    retrying = build_api_retry(
        label, max_attempts=max_retries + 1, before_sleep=_before_sleep
    )

    async def _attempt() -> httpx.Response:
        resp = await send()
        if resp.status_code in RETRYABLE_STATUSES:
            if on_retryable is not None:
                on_retryable(resp)
            raise _as_status_error(resp)
        return resp

    return await retrying(_attempt)