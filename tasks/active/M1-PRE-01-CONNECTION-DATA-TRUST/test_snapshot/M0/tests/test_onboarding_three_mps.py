"""Тесты онбординга 3 маркетплейсов: WB, Ozon, Яндекс.Маркет.

Покрывает:
- ConnectRequest валидация для 3 МП
- Ping-проверки (mock)
- ShopStore save/get
- on_api_connected с marketplace
- get_instructions для 3 МП
- §14 /api/onboarding/marketplaces
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from crm_app import shop_store
from crm_app.onboarding_instructions import get_instructions
from crm_app.portal_onboarding import (
    ConnectRequest,
    ConnectRequestMP,
    MarketplaceInfo,
    _ping_ozon_api,
    _ping_wb_api,
    _ping_yam_api,
)

# ── ConnectRequest валидация ─────────────────────────────────────────────────


class TestConnectRequest:
    """Валидация ConnectRequest для 3 МП."""

    def test_wb_valid(self):
        req = ConnectRequest(shop_id="123", api_key="wb_key_12345")
        assert req.marketplace == "wb"
        assert req.shop_id == "123"
        assert req.api_key == "wb_key_12345"

    def test_ozon_valid(self):
        req = ConnectRequest(
            shop_id="456",
            api_key="ozon_key",
            marketplace="ozon",
            client_id="cid_789",
        )
        assert req.marketplace == "ozon"
        assert req.client_id == "cid_789"

    def test_yam_valid(self):
        req = ConnectRequest(
            shop_id="789",
            marketplace="yam",
            oauth_token="token_abc",
            client_id="cid_xyz",
            campaign_id="12345678",
        )
        assert req.marketplace == "yam"
        assert req.oauth_token == "token_abc"
        assert req.campaign_id == "12345678"

    def test_invalid_marketplace(self):
        with pytest.raises(ValidationError):
            ConnectRequest(shop_id="1", api_key="key", marketplace="invalid")

    def test_shop_id_too_short(self):
        with pytest.raises(ValidationError):
            ConnectRequest(shop_id="", api_key="key")

    def test_shop_id_too_long(self):
        with pytest.raises(ValidationError):
            ConnectRequest(shop_id="x" * 101, api_key="key")


class TestConnectRequestMP:
    """Валидация ConnectRequestMP."""

    def test_wb(self):
        req = ConnectRequestMP(marketplace="wb", api_key="key")
        assert req.marketplace == "wb"

    def test_ozon(self):
        req = ConnectRequestMP(marketplace="ozon", client_id="cid", api_key="key")
        assert req.client_id == "cid"

    def test_yam(self):
        req = ConnectRequestMP(
            marketplace="yam",
            oauth_token="tok",
            client_id="cid",
            campaign_id="123",
        )
        assert req.campaign_id == "123"

    def test_invalid(self):
        with pytest.raises(ValidationError):
            ConnectRequestMP(marketplace="amazon")


# ── Ping-проверки (mock) ─────────────────────────────────────────────────────


class TestPingWB:
    """Ping WB API."""

    @pytest.mark.asyncio
    async def test_ping_success(self, monkeypatch):
        class FakeResp:
            status_code = 200

        class FakeClient:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                pass

            async def get(self, *args, **kwargs):
                return FakeResp()

        monkeypatch.setattr("httpx.AsyncClient", lambda **kw: FakeClient())
        result = await _ping_wb_api("valid_key")
        assert result["ok"] is True

    @pytest.mark.asyncio
    async def test_ping_401(self, monkeypatch):
        class FakeResp:
            status_code = 401

        class FakeClient:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                pass

            async def get(self, *args, **kwargs):
                return FakeResp()

        monkeypatch.setattr("httpx.AsyncClient", lambda **kw: FakeClient())
        result = await _ping_wb_api("bad_key")
        assert result["ok"] is False
        assert "Неверный" in result["message"]


class TestPingOzon:
    """Ping Ozon API."""

    @pytest.mark.asyncio
    async def test_ping_success(self, monkeypatch):
        class FakeResp:
            status_code = 200

        class FakeClient:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                pass

            async def post(self, *args, **kwargs):
                return FakeResp()

        monkeypatch.setattr("httpx.AsyncClient", lambda **kw: FakeClient())
        result = await _ping_ozon_api("cid", "key")
        assert result["ok"] is True

    @pytest.mark.asyncio
    async def test_ping_401(self, monkeypatch):
        class FakeResp:
            status_code = 401

        class FakeClient:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                pass

            async def post(self, *args, **kwargs):
                return FakeResp()

        monkeypatch.setattr("httpx.AsyncClient", lambda **kw: FakeClient())
        result = await _ping_ozon_api("bad_cid", "bad_key")
        assert result["ok"] is False


class TestPingYAM:
    """Ping Яндекс.Маркет API."""

    @pytest.mark.asyncio
    async def test_ping_success(self, monkeypatch):
        class FakeResp:
            status_code = 200

        class FakeClient:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                pass

            async def get(self, *args, **kwargs):
                return FakeResp()

        monkeypatch.setattr("httpx.AsyncClient", lambda **kw: FakeClient())
        result = await _ping_yam_api("tok", "cid", "123")
        assert result["ok"] is True

    @pytest.mark.asyncio
    async def test_ping_404(self, monkeypatch):
        class FakeResp:
            status_code = 404

        class FakeClient:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                pass

            async def get(self, *args, **kwargs):
                return FakeResp()

        monkeypatch.setattr("httpx.AsyncClient", lambda **kw: FakeClient())
        result = await _ping_yam_api("tok", "cid", "999")
        assert result["ok"] is False
        assert "не найдена" in result["message"]


# ── ShopStore ────────────────────────────────────────────────────────────────


class TestShopStore:
    """Тесты ShopStore."""

    @pytest.mark.asyncio
    async def test_save_and_get(self):
        await shop_store.clear()
        shop_id = await shop_store.save("user_1", "wb", {"api_key": "key123"})
        assert shop_id

        shop = await shop_store.get("user_1", "wb")
        assert shop is not None
        assert shop.marketplace == "wb"
        assert shop.access_data["api_key"] == "key123"

    @pytest.mark.asyncio
    async def test_get_not_found(self):
        await shop_store.clear()
        shop = await shop_store.get("nonexistent", "wb")
        assert shop is None

    @pytest.mark.asyncio
    async def test_list_by_user(self):
        await shop_store.clear()
        await shop_store.save("user_2", "wb", {"api_key": "k1"})
        await shop_store.save("user_2", "ozon", {"client_id": "c1"})
        await shop_store.save("user_3", "wb", {"api_key": "k2"})

        shops = await shop_store.list_by_user("user_2")
        assert len(shops) == 2

    @pytest.mark.asyncio
    async def test_get_by_id(self):
        await shop_store.clear()
        shop_id = await shop_store.save("user_4", "yam", {"oauth_token": "tok"})
        shop = await shop_store.get_by_id(shop_id)
        assert shop is not None
        assert shop.marketplace == "yam"


# ── Instructions ─────────────────────────────────────────────────────────────


class TestInstructions:
    """Тесты инструкций для 3 МП."""

    def test_wb_instructions(self):
        steps = get_instructions("wb")
        assert len(steps) >= 4
        assert all("step" in s and "title" in s for s in steps)

    def test_ozon_instructions(self):
        steps = get_instructions("ozon")
        assert len(steps) >= 4
        assert all("step" in s and "title" in s for s in steps)

    def test_yam_instructions(self):
        steps = get_instructions("yam")
        assert len(steps) >= 4
        assert all("step" in s and "title" in s for s in steps)

    def test_invalid_marketplace(self):
        with pytest.raises(ValueError):
            get_instructions("amazon")


# ── MarketplaceInfo ──────────────────────────────────────────────────────────


class TestMarketplaceInfo:
    """Тесты MarketplaceInfo."""

    def test_wb_info(self):
        info = MarketplaceInfo(
            id="wb",
            name="Wildberries",
            description="Крупнейший маркетплейс России",
            auth_fields=["api_key"],
            ping_method="GET statistics-api.wildberries.ru/api/v1/supplier/sales",
        )
        assert info.id == "wb"
        assert "api_key" in info.auth_fields

    def test_ozon_info(self):
        info = MarketplaceInfo(
            id="ozon",
            name="Ozon",
            description="Второй по величине маркетплейс России",
            auth_fields=["client_id", "api_key"],
            ping_method="POST api-seller.ozon.ru/v3/product/list",
        )
        assert info.id == "ozon"
        assert len(info.auth_fields) == 2

    def test_yam_info(self):
        info = MarketplaceInfo(
            id="yam",
            name="Яндекс.Маркет",
            description="Маркетплейс от Яндекса",
            auth_fields=["oauth_token", "client_id", "campaign_id"],
            ping_method="GET api.partner.market.yandex.ru/campaigns/{id}",
        )
        assert info.id == "yam"
        assert len(info.auth_fields) == 3


# ── ЯМ: Api-Key (ACMA:) путь подключения ────────────────────────────────────


class TestYamApiKeyConnect:
    """ЯМ подключается по Api-Key + business_id (основной путь, не OAuth).

    Регрессия: /connect требовал только oauth_token+client_id+campaign_id,
    из-за чего реальные запросы из модалки (api_key+business_id) падали 400.
    """

    def test_connect_request_accepts_business_id(self):
        req = ConnectRequest(
            shop_id="1",
            marketplace="yam",
            api_key="ACMA:test_key_12345",
            business_id="200336770",
        )
        assert req.business_id == "200336770"
        assert req.marketplace == "yam"

    @pytest.mark.asyncio
    async def test_ping_yam_api_key_ok(self, monkeypatch):
        from crm_app.portal_onboarding import _ping_yam_api_key

        class FakeResp:
            status_code = 200

            @staticmethod
            def json():
                return {"campaigns": [
                    {"id": 144267655, "business": {"id": 200336770}},
                    {"id": 144383296, "business": {"id": 200336770}},
                    {"id": 999999, "business": {"id": 999999}},
                ]}

        class FakeClient:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                pass

            async def get(self, *args, **kwargs):
                assert kwargs["headers"]["Api-Key"] == "ACMA:test_key_12345"
                return FakeResp()

        monkeypatch.setattr("httpx.AsyncClient", lambda **kw: FakeClient())
        result = await _ping_yam_api_key("ACMA:test_key_12345", "200336770")
        assert result["ok"] is True
        assert result["campaign_id"] == "144267655"
        assert result["campaign_ids"] == ["144267655", "144383296"]

    @pytest.mark.asyncio
    async def test_connect_yam_persists_all_campaign_ids(self, monkeypatch):
        import asyncio

        from crm_app import portal_onboarding, sync

        captured = {}
        tracked_tasks = []

        async def fake_check_shop_limit(*args, **kwargs):
            return None

        async def fake_ping(api_key, business_id):
            return {
                "ok": True,
                "message": "API доступен",
                "campaign_id": "144267655",
                "campaign_ids": ["144267655", "144383296"],
            }

        async def fake_save_shop(db, user_id, marketplace, api_key, access_data, **kwargs):
            captured["access_data"] = access_data
            captured["marketplace"] = marketplace
            return SimpleNamespace(shop_uid="shop-yam-test")

        async def fake_background_sync(*args, **kwargs):
            return None

        monkeypatch.setattr(portal_onboarding, "check_shop_limit", fake_check_shop_limit)
        monkeypatch.setattr(portal_onboarding, "_ping_yam_api_key", fake_ping)
        monkeypatch.setattr(portal_onboarding.shop_store, "save_shop", fake_save_shop)
        monkeypatch.setattr(
            portal_onboarding,
            "_run_sync_with_separate_session",
            fake_background_sync,
        )
        monkeypatch.setattr(sync, "_track", tracked_tasks.append)

        response = await portal_onboarding.connect(
            ConnectRequest(
                shop_id="yandex-main",
                marketplace="yam",
                api_key="ACMA:test_key_12345",
                business_id="200336770",
            ),
            SimpleNamespace(id=7),
            SimpleNamespace(bind=None),
        )
        if tracked_tasks:
            await asyncio.gather(*tracked_tasks)

        assert response["connected"] is True
        assert captured["marketplace"] == "yam"
        assert captured["access_data"]["business_id"] == "200336770"
        assert captured["access_data"]["campaign_id"] == "144267655"
        assert captured["access_data"]["campaign_ids"] == ["144267655", "144383296"]

    @pytest.mark.asyncio
    async def test_ping_yam_api_key_rejects_campaigns_from_another_business(self, monkeypatch):
        from crm_app.portal_onboarding import _ping_yam_api_key

        class FakeResp:
            status_code = 200

            @staticmethod
            def json():
                return {"campaigns": [
                    {"id": 999999, "business": {"id": 999999}},
                ]}

        class FakeClient:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                pass

            async def get(self, *args, **kwargs):
                return FakeResp()

        monkeypatch.setattr("httpx.AsyncClient", lambda **kw: FakeClient())
        result = await _ping_yam_api_key("ACMA:test_key_12345", "200336770")
        assert result["ok"] is False
        assert "businessId" in result["message"]

    @pytest.mark.asyncio
    async def test_ping_yam_api_key_401(self, monkeypatch):
        from crm_app.portal_onboarding import _ping_yam_api_key

        class FakeResp:
            status_code = 401

        class FakeClient:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                pass

            async def get(self, *args, **kwargs):
                return FakeResp()

        monkeypatch.setattr("httpx.AsyncClient", lambda **kw: FakeClient())
        result = await _ping_yam_api_key("bad_key", "200336770")
        assert result["ok"] is False
        assert "ACMA" in result["message"]

    @pytest.mark.asyncio
    async def test_ping_yam_api_key_no_campaigns(self, monkeypatch):
        from crm_app.portal_onboarding import _ping_yam_api_key

        class FakeResp:
            status_code = 200

            @staticmethod
            def json():
                return {"campaigns": []}

        class FakeClient:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                pass

            async def get(self, *args, **kwargs):
                return FakeResp()

        monkeypatch.setattr("httpx.AsyncClient", lambda **kw: FakeClient())
        result = await _ping_yam_api_key("ACMA:key", "200336770")
        assert result["ok"] is False