"""Retry / partial-state для Ozon и ЯМ sync.

HTTP мокается через httpx.MockTransport (подмена httpx.AsyncClient внутри
crm_app.sync), паузы перехватываются _retry_sleep — тесты не спят по-настоящему.
"""
from __future__ import annotations

import sys
import uuid
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

OPS = Path(__file__).resolve().parent.parent
ROOT = OPS.parent
for path in (str(ROOT), str(OPS)):
    if path not in sys.path:
        sys.path.insert(0, path)

from crm_app import sync as sync_mod
from crm_app.db import Shop, User, create_db, get_engine, get_session_maker

OZON_URL = "https://api-seller.ozon.ru/v3/product/list"
YAM_URL = "https://api.partner.market.yandex.ru/v2/businesses/1/offer-mappings"

_REAL_ASYNC_CLIENT = httpx.AsyncClient


@pytest.fixture
def http(monkeypatch):
    """Очередь ответов: (status, headers) или исключение. Последний элемент повторяется."""
    h = SimpleNamespace(queue=[], calls=0, sleeps=[])

    def handle(request: httpx.Request) -> httpx.Response:
        h.calls += 1
        item = h.queue.pop(0) if len(h.queue) > 1 else h.queue[0]
        if isinstance(item, Exception):
            raise item
        status, headers = item
        return httpx.Response(status, headers=headers, json={"status": status})

    def factory(**kwargs):
        return _REAL_ASYNC_CLIENT(transport=httpx.MockTransport(handle), **kwargs)

    async def fake_sleep(seconds: float) -> None:
        h.sleeps.append(seconds)

    monkeypatch.setattr(sync_mod.httpx, "AsyncClient", factory)
    monkeypatch.setattr(sync_mod, "_retry_sleep", fake_sleep)
    monkeypatch.setattr(sync_mod, "RATE_LIMIT_OZON", 0)
    monkeypatch.setattr(sync_mod, "RATE_LIMIT_YAM", 0)
    return h


async def _ozon(**kwargs):
    return await sync_mod._ozon_request("cid", "key", "POST", OZON_URL, json={})


async def _yam(**kwargs):
    return await sync_mod._yam_request("key", "POST", YAM_URL, json={})


# ── Retry-After и backoff ───────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("value", "expected"),
    [("2", 2.0), (" 0 ", 0.0), ("-5", 0.0), (None, None), ("", None), ("soon", None)],
)
def test_parse_retry_after_seconds_and_garbage(value, expected):
    assert sync_mod.parse_retry_after(value) == expected


def test_parse_retry_after_http_date():
    now = datetime(2026, 10, 19, 7, 27, 0, tzinfo=UTC)
    assert sync_mod.parse_retry_after("Mon, 19 Oct 2026 07:28:00 GMT", now=now) == 60.0
    assert sync_mod.parse_retry_after("Mon, 19 Oct 2026 07:00:00 GMT", now=now) == 0.0


async def test_ozon_429_retry_after_seconds_waits_then_retries(http):
    http.queue = [(429, {"Retry-After": "2"}), (200, {})]

    result = await _ozon()

    assert result == {"status": 200}
    assert http.calls == 2
    assert http.sleeps == [2.0]


async def test_yam_429_retry_after_http_date_waits_then_retries(http):
    when = datetime.now(UTC) + timedelta(seconds=5)
    http.queue = [(429, {"Retry-After": format_datetime(when, usegmt=True)}), (200, {})]

    await _yam()

    assert http.calls == 2
    assert len(http.sleeps) == 1
    assert 3.0 < http.sleeps[0] <= 5.0


async def test_429_without_retry_after_uses_backoff_with_jitter(http):
    http.queue = [(429, {}), (429, {}), (429, {}), (200, {})]

    await _ozon()

    assert http.calls == 4
    assert len(http.sleeps) == 3
    # equal jitter: attempt n → [ceiling/2, ceiling], ceiling = 1, 2, 4
    for pause, (lo, hi) in zip(http.sleeps, [(0.5, 1.0), (1.0, 2.0), (2.0, 4.0)], strict=True):
        assert lo <= pause <= hi


async def test_retry_after_longer_than_cap_is_not_waited(http):
    http.queue = [(429, {"Retry-After": "3600"})]

    with pytest.raises(httpx.HTTPStatusError) as exc:
        await _ozon()

    assert exc.value.response.status_code == 429
    assert http.calls == 1
    assert http.sleeps == []


async def test_network_error_retried_then_succeeds(http):
    http.queue = [httpx.ConnectError("boom"), (200, {})]

    await _yam()

    assert http.calls == 2
    assert len(http.sleeps) == 1


# ── 5xx → exhausted, 4xx → terminal ─────────────────────────────────────────


async def test_500_exhausts_attempts_and_raises(http):
    http.queue = [(500, {})]

    with pytest.raises(httpx.HTTPStatusError) as exc:
        await _ozon()

    assert exc.value.response.status_code == 500
    assert http.calls == sync_mod.RETRY_MAX_ATTEMPTS
    assert len(http.sleeps) == sync_mod.RETRY_MAX_ATTEMPTS - 1
    assert all(pause >= sync_mod.RETRY_MIN_DELAY for pause in http.sleeps)


@pytest.mark.parametrize("status", [400, 401, 403, 404])
async def test_4xx_is_terminal_no_retry(http, status):
    http.queue = [(status, {})]

    with pytest.raises(httpx.HTTPStatusError) as exc:
        await _yam()

    assert exc.value.response.status_code == status
    assert http.calls == 1
    assert http.sleeps == []


# ── run_sync: partial-state ─────────────────────────────────────────────────


@pytest.fixture
async def sync_db(tmp_path):
    db_path = str(tmp_path / "sync_ratelimit.db")
    await create_db(db_path)
    return get_session_maker(get_engine(db_path))


async def _make_shop(session_maker, marketplace: str = "ozon") -> str:
    shop_uid = f"shop_{uuid.uuid4().hex[:12]}"
    now = datetime.now(UTC)
    async with session_maker() as session:
        user = User(
            email=f"rl-{shop_uid}@example.com", password_hash="test_hash", trust_score=50
        )
        session.add(user)
        await session.commit()
        await session.refresh(user)
        session.add(
            Shop(
                shop_uid=shop_uid,
                user_id=f"user_{user.id}",
                marketplace=marketplace,
                shop_name="RateLimit Shop",
                shop_ref=shop_uid,
                status="active",
                created_at=now,
                updated_at=now,
            )
        )
        await session.commit()
    return shop_uid


def _stub_all_stages_ok(monkeypatch):
    async def ok(db, job, shop, ws_callback):
        return {"ok": True}

    for name in sync_mod.STAGES:
        monkeypatch.setattr(f"crm_app.sync._stage_{name}", ok)


async def test_500_stage_failure_is_partial_and_keeps_last_success(sync_db, http, monkeypatch):
    shop_uid = await _make_shop(sync_db)
    _stub_all_stages_ok(monkeypatch)
    async with sync_db() as session:
        good = await sync_mod.run_sync(shop_uid, session)
    assert good.status == "active"
    async with sync_db() as session:
        last_good = (await sync_mod.get_sync_status(shop_uid, session)).to_dict()
    assert last_good["failed_stage"] is None
    assert last_good["last_success_at"] is not None

    async def products_500(db, job, shop, ws_callback):
        return await _ozon()

    monkeypatch.setattr("crm_app.sync._stage_products", products_500)
    http.queue = [(500, {})]
    async with sync_db() as session:
        with pytest.raises(RuntimeError, match="products"):
            await sync_mod.run_sync(shop_uid, session)

    async with sync_db() as session:
        state = (await sync_mod.get_sync_status(shop_uid, session)).to_dict()
    assert state["status"] == "partial"
    assert state["failed_stage"] == "products"
    assert state["completed_stages"] == ["token_check"]
    assert state["last_success_at"] == last_good["last_success_at"]
    assert http.calls == sync_mod.RETRY_MAX_ATTEMPTS


async def test_4xx_stage_failure_is_partial_without_retry(sync_db, http, monkeypatch):
    shop_uid = await _make_shop(sync_db, marketplace="yam")

    async def token_401(db, job, shop, ws_callback):
        return await _yam()

    monkeypatch.setattr("crm_app.sync._stage_token_check", token_401)
    http.queue = [(401, {})]
    async with sync_db() as session:
        with pytest.raises(RuntimeError, match="token_check"):
            await sync_mod.run_sync(shop_uid, session)

    async with sync_db() as session:
        state = (await sync_mod.get_sync_status(shop_uid, session)).to_dict()
    assert state["status"] == "partial"
    assert state["failed_stage"] == "token_check"
    assert http.calls == 1
    assert http.sleeps == []


async def test_first_run_failure_last_success_is_null_not_zero(sync_db, http, monkeypatch):
    shop_uid = await _make_shop(sync_db, marketplace="yam")

    async def token_500(db, job, shop, ws_callback):
        return await _yam()

    monkeypatch.setattr("crm_app.sync._stage_token_check", token_500)
    http.queue = [(500, {})]
    async with sync_db() as session:
        with pytest.raises(RuntimeError):
            await sync_mod.run_sync(shop_uid, session)

    async with sync_db() as session:
        state = (await sync_mod.get_sync_status(shop_uid, session)).to_dict()
    assert state["status"] == "partial"
    assert state["failed_stage"] == "token_check"
    assert state["completed_stages"] == []
    assert state["last_success_at"] is None


@pytest.mark.asyncio
async def test_yandex_catalog_sync_uses_query_pagination_and_collects_all_pages(monkeypatch):
    calls = []
    parsed_payloads = []

    async def fake_yam_request(api_key, method, url, **kwargs):
        calls.append((api_key, method, url, kwargs))
        if "pageToken" not in kwargs.get("params", {}):
            return {
                "result": {
                    "offerMappings": [{"offer": {"offerId": "offer-a"}}],
                    "paging": {"nextPageToken": "opaque-next-page"},
                }
            }
        return {"result": {"offerMappings": [{"offer": {"offerId": "offer-b"}}]}}

    async def fake_persist(_db, shop_id, cards):
        assert shop_id == 42
        return len(cards), len(cards)

    def fake_parse(payload):
        parsed_payloads.append(payload)
        return payload["result"]["offerMappings"]

    monkeypatch.setattr(sync_mod, "_yam_request", fake_yam_request)
    monkeypatch.setattr(sync_mod, "_persist_yam_catalog", fake_persist)
    monkeypatch.setattr("crm_app.portal_onboarding.resolve_marketplace_secret", lambda _mp, data: data["oauth_token"])
    monkeypatch.setattr("crm_app.xray_yam.parse_offer_mappings", fake_parse)

    job = SimpleNamespace(marketplace="yam", shop_uid="yam-shop")
    shop = SimpleNamespace(
        id=42,
        marketplace="yam",
        access_data={"oauth_token": "protected-token", "business_id": "1"},
    )
    result = await sync_mod._stage_products(None, job, shop, None)

    assert calls == [
        (
            "protected-token",
            "POST",
            YAM_URL,
            {"params": {"limit": 100}},
        ),
        (
            "protected-token",
            "POST",
            YAM_URL,
            {"params": {"limit": 100, "pageToken": "opaque-next-page"}},
        ),
    ]
    assert result["count"] == 2
    assert result["saved"] == 2
    assert [
        offer["offer"]["offerId"]
        for offer in parsed_payloads[0]["result"]["offerMappings"]
    ] == ["offer-a", "offer-b"]


@pytest.mark.parametrize(
    ("max_pages", "next_tokens", "error", "expected_calls"),
    [
        (1, ["cursor-next"], "exceeded the page safety limit", 1),
        (4, ["cursor-repeat", "cursor-repeat"], "repeated a page token", 2),
    ],
)
@pytest.mark.asyncio
async def test_yandex_catalog_sync_stops_on_page_safety_violation(
    monkeypatch, max_pages, next_tokens, error, expected_calls
):
    calls = []

    async def fake_yam_request(api_key, method, url, **kwargs):
        calls.append((method, url, kwargs))
        token = next_tokens.pop(0)
        return {
            "result": {
                "offerMappings": [],
                "paging": {"nextPageToken": token},
            }
        }

    async def unexpected_persist(*_args, **_kwargs):
        raise AssertionError("unsafe partial catalog must not be persisted")

    monkeypatch.setattr(sync_mod, "_yam_request", fake_yam_request)
    monkeypatch.setattr(sync_mod, "_persist_yam_catalog", unexpected_persist)
    monkeypatch.setattr(sync_mod, "YAM_CATALOG_MAX_PAGES", max_pages)
    monkeypatch.setattr("crm_app.portal_onboarding.resolve_marketplace_secret", lambda _mp, data: data["oauth_token"])
    monkeypatch.setattr("crm_app.xray_yam.parse_offer_mappings", lambda _payload: [])

    job = SimpleNamespace(marketplace="yam", shop_uid="yam-shop")
    shop = SimpleNamespace(
        id=42,
        marketplace="yam",
        access_data={"oauth_token": "protected-token", "business_id": "1"},
    )

    with pytest.raises(RuntimeError, match=error):
        await sync_mod._stage_products(None, job, shop, None)

    assert len(calls) == expected_calls
    assert next_tokens == []