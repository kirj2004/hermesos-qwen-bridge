"""Асинхронный HTTP-клиент Яндекс.Маркет Partner API v2.

Особенности:
  * Auth: заголовок `Api-Key: <api_key>` (не OAuth, не Bearer)
  * Retry: 429/5xx → 3 попытки с exponential backoff + jitter
  * Cache: 200-only, TTL 1h
  * Rate limit: token bucket 5 req/sec
  * Timeout: 30s
  * НЕ логирует токен

Использование:
    async with YamHttpClient(api_key="...") as client:
        data = await client.get("/v2/campaigns")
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

YAM_API_METRICS: dict[str, int] = {
    "calls": 0,
    "retries": 0,
    "cache_hits": 0,
    "errors_429": 0,
    "errors_401": 0,
    "errors_403": 0,
    "errors_404": 0,
    "errors_5xx": 0,
}


def reset_yam_api_metrics() -> None:
    """Сброс метрик (для тестов и smoke)."""
    for k in YAM_API_METRICS:
        YAM_API_METRICS[k] = 0


def _record(key: str) -> None:
    YAM_API_METRICS[key] = YAM_API_METRICS.get(key, 0) + 1


# ── Token bucket rate limiter ────────────────────────────────────────────────


class TokenBucket:
    """Асинхронный token bucket rate limiter."""

    def __init__(self, rate: float):
        if rate <= 0:
            raise ValueError(f"rate must be > 0, got {rate}")
        self.rate = rate
        # Bucket capacity ≥ 1: при rate < 1.0 капитализация tokens на rate
        # никогда не даёт 1.0 → acquire() висит вечно (ЯМ-клиент, тот же
        # баг, что и в OzonHttpClient).
        self.max = max(1.0, rate)
        self.tokens = self.max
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


class YamHttpClient:
    """Асинхронный Яндекс.Маркет Partner API v2 клиент.

    Авторизация через заголовок `Api-Key: <api_key>`.
    """

    def __init__(
        self,
        api_key: str,
        api_url: str | None = None,
        rate_limit: float = 5,
        max_concurrent: int = 3,
        cache_ttl: int = 3600,
        timeout: float = 30.0,
    ):
        if not api_key:
            raise ValueError("api_key must not be empty")
        self.api_key = api_key
        self.api_url = (
            api_url
            or os.getenv("YAM_API_BASE_URL")
            or os.getenv("YANDEX_MARKET_API_URL", "https://api.partner.market.yandex.ru")
        )
        self.rate_limiter = TokenBucket(rate_limit)
        self.semaphore = asyncio.Semaphore(max_concurrent)
        self.cache_ttl = cache_ttl
        self.timeout = timeout
        self._cache: dict[str, tuple[float, Any]] = {}
        self._client: httpx.AsyncClient | None = None

    def _auth_header(self) -> str:
        """Формирует Api-Key заголовок для Яндекс.Маркета."""
        return self.api_key

    async def __aenter__(self) -> YamHttpClient:
        self._client = httpx.AsyncClient(
            timeout=self.timeout,
            headers={"Api-Key": self._auth_header()},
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
                headers={"Api-Key": self._auth_header()},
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
        base = 1.0 * (2 ** attempt)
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
        url = path if path.startswith("http") else f"{self.api_url}{path}"
        cache_key = self._cache_key(method, path, params, body)

        if use_cache and method.upper() == "GET":
            cached = self._cache_get(cache_key)
            if cached is not None:
                return cached

        async with self.semaphore:
            await self.rate_limiter.acquire()
            client = self._get_client()

            async def _send() -> httpx.Response:
                _record("calls")
                if method.upper() == "GET":
                    return await client.get(url, params=params)
                return await client.post(url, params=params, json=body)

            def _on_retryable(resp: httpx.Response) -> None:
                # Считаем КАЖДЫЙ retryable-ответ (включая промежуточные при retry).
                _record("errors_429" if resp.status_code == 429 else "errors_5xx")

            def _on_retry(_retry_state: Any) -> None:
                _record("retries")

            try:
                resp = await _send_with_retry(
                    _send,
                    3,
                    f"ЯМ {method} {url}",
                    on_retryable=_on_retryable,
                    on_retry=_on_retry,
                )
            except httpx.HTTPStatusError:
                # Retryable-статусы уже учтены в _on_retryable; здесь — исчерпание.
                return None
            except (httpx.TimeoutException, httpx.NetworkError):
                return None
            except Exception:
                return None

            if resp.status_code == 429:
                _record("errors_429")
                return None

            if 500 <= resp.status_code < 600:
                _record("errors_5xx")
                return None

            if resp.status_code == 401:
                _record("errors_401")
                return None

            if resp.status_code == 403:
                _record("errors_403")
                return None

            if resp.status_code == 404:
                _record("errors_404")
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
        params: dict | None = None,
    ) -> dict | None:
        """POST-запрос с retry (без кэша по умолчанию)."""
        return await self._request("POST", path, params=params, body=body, use_cache=cache)


# ── §14: token_refresh_hint ─────────────────────────────────────────────────


def token_refresh_hint() -> str:
    """Подсказка при истечении/недействительности Api-Key (401 Unauthorized).

    Returns:
        Строка с инструкцией по обновлению ключа.
    """
    return (
        "Api-Key Яндекс.Маркета недействителен или истёк (401). "
        "Обновите ключ в личном кабинете: "
        "https://yandex.ru/dev/docpage/oauth/reference/ "
        "или через команду: yam-auth refresh"
    )


# ── Smoke helper ────────────────────────────────────────────────────────────


async def smoke_yam_api(
    api_key: str,
    business_id: str,
    campaign_id: str,
) -> dict[str, Any]:
    """Smoke: проверка доступности Яндекс.Маркета Partner API.

    Returns:
        {ok, calls, retries, cache_hits, elapsed, error}
    """
    reset_yam_api_metrics()
    start = time.monotonic()

    async with YamHttpClient(api_key=api_key) as client:
        # Простой запрос: список кампаний
        data = await client.get("/v2/campaigns")

    elapsed = time.monotonic() - start
    ok = data is not None

    return {
        "ok": ok,
        "calls": YAM_API_METRICS.get("calls", 0),
        "retries": YAM_API_METRICS.get("retries", 0),
        "cache_hits": YAM_API_METRICS.get("cache_hits", 0),
        "elapsed": round(elapsed, 2),
        "error": None if ok else "API unavailable",
    }