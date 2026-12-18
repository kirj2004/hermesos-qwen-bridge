"""Offline-only router for the WB Finance vertical slice.

The route is not included by default in ``crm_app.app``.  The production app
must not import this module; the local prototype enables it with
``HERMESOS_WB_FINANCE_OFFLINE=1`` and keeps the mode string in the request.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from crm_app.api.auth import get_current_user
from crm_app.services.wb_finance_offline_slice import (
    MODE,
    OFFLINE_SCENARIOS,
    OfflineSliceError,
    build_wb_finance_offline_result,
)

router = APIRouter(prefix="/wb-finance/offline", tags=["wb-finance-offline"])


class OfflineQuery(BaseModel):
    mode: str = Field(..., description="Must be offline_fixture; production is not available.")
    scenario: str = Field(..., description="Named offline fixture scenario.")
    period_start: str = Field(..., description="ISO date YYYY-MM-DD.")
    period_end: str = Field(..., description="ISO date YYYY-MM-DD.")
    report_id: int = Field(default=123456, gt=0)


def offline_query_params(
    mode: str = Query(..., description="Must be offline_fixture; production is not available."),
    scenario: str = Query(..., description="Named offline fixture scenario."),
    period_start: str = Query(..., description="ISO date YYYY-MM-DD."),
    period_end: str = Query(..., description="ISO date YYYY-MM-DD."),
    report_id: int = Query(default=123456, gt=0),
) -> OfflineQuery:
    return OfflineQuery(
        mode=mode,
        scenario=scenario,
        period_start=period_start,
        period_end=period_end,
        report_id=report_id,
    )


@router.get("/overview")
async def wb_finance_offline_overview(
    query: OfflineQuery = Depends(offline_query_params),
    _user: Any = Depends(get_current_user),
) -> dict[str, Any]:
    # The prototype returns synthetic fixtures and deliberately no user or
    # tenant identifiers.  Production WB data must be tenant-scoped before this
    # opt-in route can be enabled outside the local prototype.
    if query.mode != MODE:
        raise HTTPException(status_code=400, detail="mode_must_be_offline_fixture")
    if query.scenario not in OFFLINE_SCENARIOS:
        raise HTTPException(status_code=400, detail="unknown_scenario")
    try:
        return build_wb_finance_offline_result(
            query.scenario,
            start=query.period_start,
            end=query.period_end,
            report_id=query.report_id,
        )
    except OfflineSliceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
