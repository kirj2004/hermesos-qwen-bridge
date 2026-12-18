"""Тесты для защиты _tasks от race condition (asyncio.Lock)."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from crm_app import portal_onboarding


@pytest.fixture(autouse=True)
def reset_tasks():
    """Сброс _tasks перед каждым тестом."""
    portal_onboarding._tasks.clear()
    yield
    portal_onboarding._tasks.clear()


@pytest.fixture(autouse=True)
def reset_race_counter():
    """Сброс счётчика race перед каждым тестом."""
    portal_onboarding._race_detected_count = 0
    yield
    portal_onboarding._race_detected_count = 0


@pytest.mark.asyncio
async def test_race_condition_10_parallel_tasks():
    """10 параллельных запусков start_xray → все 10 сохранены."""
    user = SimpleNamespace(id=1)
    shops = {}
    for i in range(10):
        shop = MagicMock()
        shop.shop_uid = f"shop_{i}"
        shop.marketplace = "wb"
        shop.status = "connected"
        shops[f"shop_{i}"] = shop

    async def get_shop(_db, shop_id):
        return shops[shop_id]

    def decrypt_access_data(shop):
        index = shop.shop_uid.removeprefix("shop_")
        return {"api_key": f"key_{index}"}

    from crm_app.portal_onboarding import StartXRayRequest

    with (
        patch.object(portal_onboarding.shop_store, "get_shop", new=AsyncMock(side_effect=get_shop)),
        patch.object(portal_onboarding.shop_store, "decrypt_access_data", side_effect=decrypt_access_data),
        patch.object(portal_onboarding, "check_feature_access", new=AsyncMock()),
        patch.object(portal_onboarding, "_run_xray_task", new=AsyncMock()),
    ):
        results = await asyncio.gather(
            *(
                portal_onboarding.start_xray(
                    StartXRayRequest(shop_id=f"shop_{i}"), user, MagicMock()
                )
                for i in range(10)
            )
        )
        await asyncio.sleep(0)

    assert len(results) == 10
    task_ids = {r["task_id"] for r in results}
    assert len(task_ids) == 10, "Дубли task_id!"
    assert len(portal_onboarding._tasks) == 10


@pytest.mark.asyncio
async def test_lock_prevents_duplicate_task_id():
    """Lock защищает от дублей при параллельной записи одного task_id."""
    task_id = "dup-test"

    async def write_task():
        async with portal_onboarding._lock:
            portal_onboarding._tasks[task_id] = {"status": "pending"}
            await asyncio.sleep(0.01)
            portal_onboarding._tasks[task_id]["status"] = "completed"

    await asyncio.gather(*[write_task() for _ in range(5)])

    assert len(portal_onboarding._tasks) == 1
    assert portal_onboarding._tasks[task_id]["status"] == "completed"


@pytest.mark.asyncio
async def test_get_task_returns_404_for_missing():
    """_get_task поднимает HTTPException(404) для несуществующего task_id."""
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as exc:
        await portal_onboarding._get_task("nonexistent")
    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_xray_status_ws_rejects_unknown_task():
    """WebSocket xray_status_ws закрывается с кодом 4004 для неизвестного task."""
    from unittest.mock import AsyncMock

    ws = MagicMock()
    ws.close = AsyncMock()

    await portal_onboarding.xray_status_ws(ws, "unknown-task")

    ws.close.assert_called_once_with(code=4004, reason="Задача не найдена")


@pytest.mark.asyncio
async def test_race_counter_increments_on_violation(monkeypatch):
    """§14: счётчик растёт при доступе к _tasks без lock в dev-режиме."""
    monkeypatch.setenv("DEBUG", "true")
    monkeypatch.setattr(portal_onboarding, "_is_dev_mode", lambda: True)

    async with portal_onboarding._lock:
        pass

    assert portal_onboarding.get_race_counter() == 0

    portal_onboarding._race_check()
    assert portal_onboarding.get_race_counter() == 1

    portal_onboarding._race_check()
    assert portal_onboarding.get_race_counter() == 2

    async with portal_onboarding._lock:
        portal_onboarding._race_check()
    assert portal_onboarding.get_race_counter() == 2