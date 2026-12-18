"""Асинхронный HTTP-клиент Ozon Seller API с retry, rate limit и кэшем.

Авторизация: заголовки Client-Id + Api-Key (не Bearer).
Retry: 3×(429/5xx) с jitter ±20%.
Rate limit: 30 req/min (лимит Ozon), token bucket.
Cache: только 200 OK, TTL 1h (3600s).
Timeout: 30s.
Деньги: Decimal.

Маскировка: креды никогда не логируются.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import random
import time
from typing import Any

import httpx

from crm_app.services.rate_limiter import _send_with_retry

# ── Метрики ─────────────────────────────────────────────────────────────────

OZON_API_METRICS: dict[str, int] = {
    "calls": 0,
    "retries": 0,
    "cache_hits": 0,
    "errors_429": 0,
    "errors_401": 0,
    "errors_403": 0,
    "errors_5xx": 0,
    "errors_network": 0,
}


def reset_ozon_api_metrics() -> None:
    """Сброс метрик (для тестов и smoke)."""
    for k in OZON_API_METRICS:
        OZON_API_METRICS[k] = 0


def _record(key: str) -> None:
    OZON_API_METRICS[key] = OZON_API_METRICS.get(key, 0) + 1


# ── Token bucket rate limiter ────────────────────────────────────────────────


class TokenBucket:
    """Асинхронный token bucket rate limiter."""

    def __init__(self, rate: float):
        if rate <= 0:
            raise ValueError(f"rate must be > 0, got {rate}")
        self.rate = rate
        self.tokens = rate
        self.max = rate
        self._last = time.monotonic()
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        while True:
            async with self._lock:
                now = time.monotonic()
                elapsed = now - self._last
                self.tokens = min(self.max, self.tokens + elapsed * self.rate)
                self._last = now
                if self.tokens >= 1.0:
                    self.tokens -= 1.0
                    return
                wait = (1.0 - self.tokens) / self.rate
            await asyncio.sleep(wait)


# ── HTTP Client ─────────────────────────────────────────────────────────────


class OzonHttpClient:
    """Асинхронный Ozon Seller API клиент с retry, rate limit и кэшем.

    Auth: заголовки Client-Id + Api-Key.
    Rate limit: 30 req/min (настраивается).
    Cache: только 200 OK, TTL 1h.
    Timeout: 30s.
    """

    def __init__(
        self,
        client_id: str,
        api_key: str,
        base_url: str | None = None,
        rate_limit: float = 0.5,
        cache_ttl: int = 3600,
        timeout: float = 30.0,
        max_retries: int = 3,
    ):
        if not client_id:
            raise ValueError("client_id must not be empty")
        if not api_key:
            raise ValueError("api_key must not be empty")
        self._client_id = client_id
        self._api_key = api_key
        self._base_url = (
            base_url or os.getenv("OZON_API_BASE_URL", "https://api-seller.ozon.ru")
        ).rstrip("/")
        self.rate_limiter = TokenBucket(rate_limit)
        self.cache_ttl = cache_ttl
        self.timeout = timeout
        self.max_retries = max_retries
        self._cache: dict[str, tuple[float, Any]] = {}
        self._client: httpx.AsyncClient | None = None

    async def __aenter__(self) -> OzonHttpClient:
        self._client = httpx.AsyncClient(
            timeout=self.timeout,
            headers={
                "Client-Id": self._client_id,
                "Api-Key": self._api_key,
                "Content-Type": "application/json",
            },
        )
        return self

    async def __aexit__(self, *args: Any) -> None:
        if self._client:
            await self._client.aclose()
            self._client = None

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=self.timeout,
                headers={
                    "Client-Id": self._client_id,
                    "Api-Key": self._api_key,
                    "Content-Type": "application/json",
                },
            )
        return self._client

    def _cache_key(self, method: str, path: str, params: dict | None, body: Any = None) -> str:
        parts = [method.upper(), path]
        if params:
            parts.append(json.dumps(params, sort_keys=True, default=str))
        if body is not None:
            parts.append(json.dumps(body, sort_keys=True, default=str))
        raw = "|".join(parts)
        return hashlib.sha256(raw.encode()).hexdigest()

    def _cache_get(self, key: str) -> Any | None:
        if key not in self._cache:
            return None
        ts, value = self._cache[key]
        if time.time() - ts > self.cache_ttl:
            del self._cache[key]
            return None
        _record("cache_hits")
        return value

    def _cache_put(self, key: str, value: Any) -> None:
        self._cache[key] = (time.time(), value)

    def _backoff_delay(self, attempt: int) -> float:
        """Exponential backoff: 1s, 2s, 4s... + jitter ±20%."""
        base = 1.0 * (2**attempt)
        jitter = base * random.uniform(-0.2, 0.2)
        return base + jitter

    async def _request(
        self,
        method: str,
        path: str,
        params: dict | None = None,
        body: Any = None,
        use_cache: bool = True,
    ) -> dict | None:
        """Выполняет запрос с rate limit, retry и кэшем.

        Returns:
            dict при 2xx, None при ошибках (после всех retry).
        """
        url = path if path.startswith("http") else f"{self._base_url}{path}"
        cache_key = self._cache_key(method, path, params, body)

        if use_cache and method.upper() == "GET":
            cached = self._cache_get(cache_key)
            if cached is not None:
                return cached

        await self.rate_limiter.acquire()
        client = self._get_client()

        async def _send() -> httpx.Response:
            _record("calls")
            if method.upper() == "GET":
                return await client.get(url, params=params)
            return await client.post(url, json=body)

        def _on_retryable(resp: httpx.Response) -> None:
            # Считаем КАЖДЫЙ retryable-ответ (включая промежуточные при retry).
            _record("errors_429" if resp.status_code == 429 else "errors_5xx")

        def _on_retry(_retry_state: Any) -> None:
            _record("retries")

        try:
            resp = await _send_with_retry(
                _send,
                self.max_retries,
                f"Ozon {method} {url}",
                on_retryable=_on_retryable,
                on_retry=_on_retry,
            )
        except httpx.HTTPStatusError:
            # Retryable-статусы уже учтены в _on_retryable на каждой попытке.
            return None
        except httpx.TransportError:
            _record("errors_network")
            return None
        except Exception:
            return None

        if resp.status_code == 429:
            _record("errors_429")
            return None

        if resp.status_code == 401:
            _record("errors_401")
            return None

        if resp.status_code == 403:
            _record("errors_403")
            return None

        if 500 <= resp.status_code < 600:
            _record("errors_5xx")
            return None

        if resp.status_code >= 400:
            return None

        # Кэшируем ТОЛЬКО 200 OK
        if use_cache and method.upper() == "GET" and resp.status_code == 200:
            data = resp.json()
            self._cache_put(cache_key, data)
            return data

        return resp.json()

    async def get(
        self,
        path: str,
        params: dict | None = None,
        cache: bool = True,
    ) -> dict | None:
        """GET-запрос с retry и кэшем."""
        return await self._request("GET", path, params=params, use_cache=cache)

    async def post(
        self,
        path: str,
        body: dict | None = None,
        cache: bool = False,
    ) -> dict | None:
        """POST-запрос с retry (без кэша по умолчанию)."""
        return await self._request("POST", path, body=body, use_cache=cache)

    # ── Cache stats (§14) ──────────────────────────────────────────────────

    def cache_stats(self) -> dict[str, Any]:
        """Статистика кэша: размер, hit rate.

        Returns:
            {size, hits, hit_rate}
        """
        total_calls = OZON_API_METRICS.get("calls", 0)
        hits = OZON_API_METRICS.get("cache_hits", 0)
        # hit_rate = hits / (calls + hits) — т.к. при hit не делается call
        total_requests = total_calls + hits
        hit_rate = hits / total_requests if total_requests > 0 else 0.0

        return {
            "size": len(self._cache),
            "hits": hits,
            "hit_rate": round(hit_rate, 4),
        }

    # ── Health report (§14) ─────────────────────────────────────────────────

    def health_report(self) -> dict[str, Any]:
        """Отчёт о здоровье Ozon API.

        Returns:
            {calls, retries, errors_429, errors_5xx, errors_401, errors_403,
             errors_network, cache_hits, cache_size, hit_rate}
        """
        return {
            "calls": OZON_API_METRICS.get("calls", 0),
            "retries": OZON_API_METRICS.get("retries", 0),
            "errors_429": OZON_API_METRICS.get("errors_429", 0),
            "errors_401": OZON_API_METRICS.get("errors_401", 0),
            "errors_403": OZON_API_METRICS.get("errors_403", 0),
            "errors_5xx": OZON_API_METRICS.get("errors_5xx", 0),
            "errors_network": OZON_API_METRICS.get("errors_network", 0),
            "cache_hits": OZON_API_METRICS.get("cache_hits", 0),
            "cache_size": len(self._cache),
            "hit_rate": self.cache_stats()["hit_rate"],
        }


# ── Smoke helper ────────────────────────────────────────────────────────────


async def smoke_fetch_cards(
    client_id: str,
    api_key: str,
    base_url: str | None = None,
    limit: int = 5,
) -> dict[str, Any]:
    """Smoke: получить limit карточек через /v3/product/list.

    Returns:
        {cards, calls, retries, cache_hits, hit_rate, elapsed, error}.
        cards=None когда результат неизвестен (ошибка API или в ответе нет
        поля items) — 0 означает только реально пустой список.
    """
    reset_ozon_api_metrics()
    start = time.monotonic()

    async with OzonHttpClient(client_id, api_key, base_url) as client:
        data = await client.post(
            "/v3/product/list",
            body={"filter": {"visibility": "ALL"}, "limit": min(max(int(limit), 1), 1000), "last_id": ""},
        )

    elapsed = time.monotonic() - start

    if data is None:
        return {
            # None = результат неизвестен (ошибка API), не «0 карточек».
            "cards": None,
            "calls": OZON_API_METRICS.get("calls", 0),
            "retries": OZON_API_METRICS.get("retries", 0),
            "cache_hits": OZON_API_METRICS.get("cache_hits", 0),
            "hit_rate": 0.0,
            "elapsed": round(elapsed, 2),
            "error": "API returned None (auth error or network issue)",
        }

    # items=[] — валидный ноль; отсутствие поля в обеих формах ответа — None.
    items = data["items"] if "items" in data else data.get("result", {}).get("items")
    return {
        "cards": len(items) if items is not None else None,
        "calls": OZON_API_METRICS.get("calls", 0),
        "retries": OZON_API_METRICS.get("retries", 0),
        "cache_hits": OZON_API_METRICS.get("cache_hits", 0),
        "hit_rate": OZON_API_METRICS.get("cache_hits", 0) / max(1, OZON_API_METRICS.get("calls", 0)),
        "elapsed": round(elapsed, 2),
        "error": None,
    }