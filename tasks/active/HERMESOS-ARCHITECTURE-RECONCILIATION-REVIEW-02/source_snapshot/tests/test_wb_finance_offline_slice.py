"""Integration and negative tests for the offline-only WB Finance slice.

The slice must never reach a live Wildberries endpoint, must never turn UNKNOWN
into 0, and must never present an offline paidStorage receipt as a production
actual total.
"""

from __future__ import annotations

import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from crm_app.api.wb_finance_offline import router as offline_router
from crm_app.api.auth import get_current_user
from crm_app.services.wb_finance_offline_slice import (
    MODE,
    TRUST_STATE,
    OfflineSliceError,
    _storage_responder,
    build_wb_finance_offline_result,
)

SCOPE = ("2026-12-08", "2026-12-14")
REPORT_ID = 123456
SELLER = "Synthetic WB Seller"


def result(scenario: str, start: str = SCOPE[0], end: str = SCOPE[1]) -> dict:
    return build_wb_finance_offline_result(
        scenario, start=start, end=end, report_id=REPORT_ID
    )


def test_complete_finance_is_success_and_has_no_storage_actual() -> None:
    data = result("finance_complete")
    assert data["state"] == "success"
    assert data["mode"] == MODE
    assert data["trust_state"] == TRUST_STATE
    assert data["synthetic_data"] is True
    assert data["finance"]["completeness_state"] == "complete"
    assert data["finance"]["result_kind"] == "complete"
    assert data["finance"]["row_count"] == 3
    assert data["finance"]["page_count"] == 3
    assert data["finance"]["terminal_status"] == 204
    assert data["storage"]["requested"] is False
    assert data["storage"]["state"] == "not_requested"
    assert data["storage"]["actual_total"] is None
    assert data["figures"] == {"net_profit": None, "margin_pct": None, "totals": None}
    assert any("OFFLINE FIXTURE" in item for item in data["limitations"])


def test_complete_result_uses_configured_scope() -> None:
    data = result("finance_complete", "2026-12-01", "2026-12-03")
    assert data["period"] == ["2026-12-01", "2026-12-03"]
    assert data["finance"]["row_count"] == 3
    assert data["finance"]["completeness_state"] == "complete"
    # Rows are built from the requested scope, not from the old defaults.
    assert data["finance"]["actual_by_operation"]


def test_missing_financial_field_is_partial_not_zero() -> None:
    data = result("finance_missing_field")
    assert data["state"] == "partial"
    assert "penalty" in data["finance"]["missing_fields"]
    assert data["finance"]["field_completeness_state"] == "partial"
    assert data["finance"]["actual_by_operation"][SELLER]["penalty"] is None
    assert data["figures"]["net_profit"] is None
    assert data["figures"]["totals"] is None
    assert "missing_financial_field" in data["reasons"]
    assert any("not treated as zero" in item for item in data["limitations"])


def test_documented_204_empty_is_empty_not_zero() -> None:
    data = result("finance_empty_documented")
    assert data["state"] == "empty"
    assert data["finance"]["result_kind"] == "empty"
    assert data["finance"]["completeness_state"] == "empty_complete"
    assert data["finance"]["row_count"] == 0
    assert data["finance"]["terminal_status"] == 204
    assert data["figures"]["net_profit"] is None


def test_200_empty_intermediate_page_is_partial() -> None:
    data = result("finance_partial")
    assert data["state"] == "partial"
    assert data["finance"]["completeness_state"] == "partial"
    assert data["finance"]["completeness_reason"] == "http_200_empty_not_documented_terminal"
    assert data["finance"]["row_count"] == 2
    assert data["finance"]["traversal_complete"] is False
    assert data["figures"]["net_profit"] is None


def test_timeout_after_rows_is_partial_not_zero() -> None:
    data = result("finance_transport_error")
    assert data["state"] == "partial"
    assert data["finance"]["row_count"] == 2
    assert data["finance"]["traversal_complete"] is False
    assert data["figures"]["net_profit"] is None
    assert data["figures"]["totals"] is None


def test_http_500_after_rows_is_partial_with_terminal_status() -> None:
    data = result("finance_http_500")
    assert data["state"] == "partial"
    assert data["finance"]["terminal_status"] == 500
    assert data["finance"]["row_count"] == 2
    assert data["figures"]["net_profit"] is None


def test_storage_partial_is_observed_only_not_actual() -> None:
    data = result("storage_partial")
    assert data["state"] == "partial"
    assert data["storage"]["requested"] is True
    # The strict offline receipt validator refuses a synthetic download as a
    # production actual total.  The honest result is unavailable, never a zero
    # and never an empty_complete.
    assert data["storage"]["state"] in {"partial", "unavailable"}
    assert data["storage"]["actual_total"] is None
    assert data["storage"]["is_complete_actual_total"] is False
    assert data["storage"]["task_id"] == "offline-task-1"
    if data["storage"]["state"] == "partial":
        assert data["storage"]["completeness_state"] == "partial"
        assert data["storage"]["observed_total"] is not None
    else:
        assert data["storage"]["completeness_state"] == "unavailable"
        assert data["storage"]["observed_total"] is None
        assert data["storage"]["completeness_reason"]


def test_storage_empty_204_is_not_an_empty_actual_total() -> None:
    data = result("storage_empty_204")
    assert data["state"] in {"partial", "unavailable"}
    assert data["storage"]["actual_total"] is None
    assert data["storage"]["observed_total"] is None
    assert data["storage"]["is_complete_actual_total"] is False
    assert data["storage"]["completeness_state"] not in {"empty_complete"}
    assert data["storage"]["completeness_state"] in {"unavailable", "partial"}


def test_storage_timeout_is_not_a_server_error() -> None:
    data = result("storage_timeout")
    assert data["state"] in {"partial", "unavailable"}
    assert data["storage"]["state"] == "unavailable"
    assert data["storage"]["actual_total"] is None
    assert data["storage"]["observed_total"] is None
    assert data["figures"]["totals"] is None


@pytest.mark.parametrize(
    "scenario",
    [
        "finance_complete",
        "finance_partial",
        "finance_missing_field",
        "finance_empty_documented",
        "finance_transport_error",
        "finance_http_500",
        "storage_partial",
        "storage_empty_204",
        "storage_timeout",
    ],
)
def test_unknown_and_aggregates_never_become_zero(scenario: str) -> None:
    data = result(scenario)
    assert data["figures"]["net_profit"] is None
    assert data["figures"]["margin_pct"] is None
    assert data["figures"]["totals"] is None
    assert isinstance(data["unknowns"], list)
    assert "offline_fixture_not_production" in data["unknowns"]
    assert "OFFLINE FIXTURE" in data["limitations"][0]


def test_decimal_strings_json_serialize_without_decimal_objects() -> None:
    data = result("storage_partial")
    encoded = json.dumps(data, ensure_ascii=False)
    assert "Decimal" not in encoded
    assert data["storage"]["observed_total"] is None or isinstance(
        data["storage"]["observed_total"], str
    )
    # The serialized view must not contain bare Decimal reprs.
    assert "Decimal(" not in encoded


def test_invalid_scope_and_report_id_are_rejected() -> None:
    with pytest.raises(OfflineSliceError):
        build_wb_finance_offline_result(
            "finance_complete", start="2026-12-14", end="2026-12-08"
        )
    with pytest.raises(OfflineSliceError):
        build_wb_finance_offline_result("finance_complete", report_id=0)
    with pytest.raises(OfflineSliceError):
        build_wb_finance_offline_result("not_a_scenario")


def test_offline_transport_and_storage_responder_are_get_only() -> None:
    data = result("storage_partial")
    assert all(call["method"] == "GET" for call in data["transport_calls"])
    status, _, _ = _storage_responder("storage_partial")(
        "http://offline.test/api/v1/paid_storage", "POST", {}
    )
    assert status == 405


def test_offline_slice_uses_no_live_httpx_client(monkeypatch: pytest.MonkeyPatch) -> None:
    def forbidden(*_args, **_kwargs):
        raise AssertionError("live HTTP client constructed in offline slice")

    monkeypatch.setattr("httpx.Client", forbidden)
    data = result("finance_complete")
    assert data["state"] == "success"
    assert all(call["method"] == "GET" for call in data["transport_calls"])


def test_route_requires_offline_mode_and_valid_scope() -> None:
    app = FastAPI()
    app.include_router(offline_router, prefix="/api")
    app.dependency_overrides[get_current_user] = lambda: object()
    client = TestClient(app)

    missing = client.get(
        "/api/wb-finance/offline/overview",
        params={"scenario": "finance_complete", "period_start": SCOPE[0], "period_end": SCOPE[1]},
    )
    assert missing.status_code in (400, 422)

    wrong_mode = client.get(
        "/api/wb-finance/offline/overview",
        params={
            "mode": "production",
            "scenario": "finance_complete",
            "period_start": SCOPE[0],
            "period_end": SCOPE[1],
        },
    )
    assert wrong_mode.status_code == 400

    ok = client.get(
        "/api/wb-finance/offline/overview",
        params={
            "mode": "offline_fixture",
            "scenario": "finance_complete",
            "period_start": SCOPE[0],
            "period_end": SCOPE[1],
        },
    )
    assert ok.status_code == 200
    assert ok.json()["state"] == "success"
    assert ok.json()["trust_state"] == "offline_fixture"


def test_route_requires_current_user_dependency() -> None:
    import ast
    from pathlib import Path

    router_path = Path(__file__).resolve().parents[1] / "crm_app/api/wb_finance_offline.py"
    tree = ast.parse(router_path.read_text(encoding="utf-8"))
    function = next(
        node
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name == "wb_finance_offline_overview"
    )
    user_arg = next(
        arg
        for arg in function.args.args
        if arg.arg == "_user"
    )
    assert function.args.args[-1] is user_arg
    assert len(function.args.defaults) >= 1
    default = function.args.defaults[-1]
    assert isinstance(default, ast.Call)
    assert isinstance(default.func, ast.Name)
    assert default.func.id == "Depends"
    assert isinstance(default.args[0], ast.Name)
    assert default.args[0].id == "get_current_user"


def test_route_exposes_missing_field_as_partial_not_zero() -> None:
    app = FastAPI()
    app.include_router(offline_router, prefix="/api")
    app.dependency_overrides[get_current_user] = lambda: object()
    client = TestClient(app)

    response = client.get(
        "/api/wb-finance/offline/overview",
        params={
            "mode": "offline_fixture",
            "scenario": "finance_missing_field",
            "period_start": SCOPE[0],
            "period_end": SCOPE[1],
        },
    )
    assert response.status_code == 200
    data = response.json()
    assert data["state"] == "partial"
    assert "penalty" in data["finance"]["missing_fields"]
    assert data["finance"]["actual_by_operation"][SELLER]["penalty"] is None
    assert data["figures"]["net_profit"] is None


def test_app_source_gates_offline_route(monkeypatch: pytest.MonkeyPatch) -> None:
    """The production app must not import the offline module at import time."""
    import ast
    from pathlib import Path

    app_path = Path(__file__).resolve().parents[1] / "crm_app/app.py"
    source = app_path.read_text(encoding="utf-8")
    tree = ast.parse(source)

    def mentions_module(node: ast.AST) -> bool:
        return any(
            (isinstance(child, ast.Name) and child.id == "wb_finance_offline")
            or (
                isinstance(child, ast.Attribute)
                and child.attr == "wb_finance_offline"
            )
            or (
                isinstance(child, ast.Constant)
                and isinstance(child.value, str)
                and "wb_finance_offline" in child.value
            )
            for child in ast.walk(node)
        )

    gates = [
        node
        for node in tree.body
        if isinstance(node, ast.If)
        and "HERMESOS_WB_FINANCE_OFFLINE" in ast.dump(node.test)
    ]
    assert len(gates) == 1
    gate = gates[0]
    assert not any(
        mentions_module(node) for node in tree.body if node is not gate
    )
    imports = [
        node
        for node in gate.body
        if isinstance(node, ast.ImportFrom)
        and node.level == 1
        and node.module == "api.wb_finance_offline"
    ]
    assert len(imports) == 1
    assert "wb_finance_offline_router" in source
