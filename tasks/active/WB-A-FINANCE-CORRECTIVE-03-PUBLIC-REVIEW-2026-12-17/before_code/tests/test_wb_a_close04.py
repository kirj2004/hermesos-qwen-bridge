"""WB-A Finance CLOSE-04 focused contract tests.

All network is replaced at the httpx boundary. Synthetic values only; no real
credentials, no PII, no production activation.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from operations.wizards.core import wb_finance as finance
from operations.wizards.core.tariff_adapters import WildberriesTariffs
from operations.wizards.core.wb_credentials import (
    CredentialProviderError,
    StaticCredentialProvider,
)
from operations.wizards.marketplaces.wildberries.adapter import WildberriesAdapter
from operations.wizards.services import finance_overview as service


def _row(rrd_id=1, *, for_pay="80", delivery="4,20", **updates):
    row = dict(
        reportId=2, rrdId=rrd_id, dateFrom="2026-12-01", dateTo="2026-12-07",
        sellerOperName="sale", currency="RUB", forPay=for_pay,
        retailAmount="100", ppvzSalesCommission="18", acquiringFee="2",
        deliveryService=delivery, paidStorage=None, paidAcceptance=None,
        penalty=None, deduction=None, additionalPayment=None,
    )
    row.update(updates)
    return row


def _storage_row(identity="s1", date="2026-12-01", price="5,5", warehouse="synthetic-warehouse"):
    return {
        "source_row_id": identity, "currency": "RUB", "date": date,
        "warehouse": warehouse, "warehousePrice": price,
    }


def _storage_week():
    """Seven daily rows for the requested 2026-12-01..2026-12-07 period."""
    days = [f"2026-12-{day:02d}" for day in range(1, 8)]
    return [
        _storage_row(identity=f"s{index}", date=day, price="5,5" if index == 1 else "0")
        for index, day in enumerate(days, start=1)
    ]


def _storage_evidence(status=200, task_id="synthetic-task"):
    return {
        "status": status,
        "documented_terminal": True,
        "contract_ref": "sources/wb_openapi_2026-12-15/12-reports.yaml#getV1PaidStorageTasksTaskIdDownload",
        "task_id": task_id,
        "task_status": "done",
        "response_sha256": "a" * 64,
    }


def _complete_storage(rows=None, **overrides):
    rows = _storage_week() if rows is None else rows
    status = overrides.get("terminal_status", 200)
    task_id = overrides.get("task_id", "synthetic-task")
    pages = overrides.pop(
        "pages",
        [{
            "page_index": 0, "status": status, "row_count": len(rows),
            "response_sha256": "a" * 64,
        }],
    )
    terminal_evidence = overrides.pop(
        "terminal_evidence", _storage_evidence(status=status, task_id=task_id)
    )
    kwargs = dict(
        period_start="2026-12-01", period_end="2026-12-07",
        terminal_evidence=terminal_evidence,
        complete=True, terminal_status=status, task_id=task_id,
        pages=pages, row_count=len(rows),
    )
    kwargs.update(overrides)
    return finance.build_storage_traversal(rows, **kwargs)


def _trusted_empty_204_storage():
    class _Resp:
        status_code = 204
        content = b""
        headers = {"content-type": "application/json"}

    class _Client:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, url, headers=None):
            return _Resp()

    transport = finance.PaidStorageDownloadTransport(
        "SYNTHETIC-ONLY-TOKEN",
        client_factory=_Client,
        base_url="https://storage.invalid",
    )
    receipt = transport.fetch_download(
        "synthetic-task", period_start="2026-12-01", period_end="2026-12-07"
    )
    return finance.build_storage_traversal_from_receipt(
        receipt, period_start="2026-12-01", period_end="2026-12-07"
    )


def test_typed_finance_result_preserves_metadata_through_summary_and_overview():
    pages = {0: (200, [_row(1)]), 1: (200, [_row(3)]), 3: (204, None)}
    typed = finance.finance_view(
        lambda rid, cursor: pages[cursor], 2, "2026-12-01", "2026-12-07",
        evidence_refs=("synthetic-evidence",),
    )
    assert typed.traversal_complete is True
    assert typed.completeness_state == "complete"
    assert typed.row_count == 2
    assert len(typed.rows) == 2
    assert typed["rows"] == 2
    assert typed.terminal_status == 204
    assert typed.terminal_evidence["documented_terminal"] is True
    assert typed.page_count == 3
    assert typed.cursor_history == (0, 1, 3)
    assert typed.source == "postV1SalesReportsDetailedReportId"
    assert typed.period == ["2026-12-01", "2026-12-07"]

    summary = finance.consolidated_summary(typed)
    assert summary["report_id"] == 2
    assert summary["period"] == ["2026-12-01", "2026-12-07"]
    assert summary["source"] == "postV1SalesReportsDetailedReportId"
    assert summary["source_evidence_refs"] == ["synthetic-evidence"]
    assert summary["traversal_complete"] is True
    assert summary["completeness_state"] == "complete"
    assert summary["terminal_status"] == 204
    assert summary["page_count"] == 3
    assert summary["rows"] == 2
    assert summary["partial"] is False
    assert summary["settlement_confirmed"] is False
    assert summary["profit"] is None and summary["margin_pct"] is None

    overview = finance.finance_overview(typed)
    assert overview["overview"] is True
    assert overview["actual_sources"] == [
        "postV1SalesReportsDetailedReportId (identified report rows)"
    ]
    assert overview["traversal_complete"] is True
    assert overview["terminal_evidence"]["status"] == 204
    assert overview["net_profit"] is None
    assert overview["settlement_confirmed"] is False


def test_passing_typed_result_does_not_raise_attribute_error():
    typed = finance.finance_view(
        lambda rid, cursor: (204, None) if cursor == 0 else (500, None),
        2, "2026-12-01", "2026-12-07",
    )
    # Empty-but-complete report (documented initial terminal 204).
    assert typed.completeness_state == "empty_complete"
    assert typed.result_kind == "empty"
    assert typed.traversal_complete is True
    assert typed.row_count == 0
    summary = finance.consolidated_summary(typed)
    assert summary["result_kind"] == "empty"
    assert summary["rows"] == 0
    assert summary["completeness_state"] == "empty_complete"
    assert summary["traversal_complete"] is True


def test_raw_rows_are_explicitly_partial_and_never_actual_source():
    raw = finance.finance_overview([_row(1)])
    assert raw["completeness_state"] == "unverified"
    assert raw["completeness_reason"] == "raw_untyped_rows"
    assert raw["traversal_complete"] is False
    assert raw["partial"] is True
    assert raw["actual_sources"] == []
    assert raw["dependent_figures_state"] == "unavailable"
    assert raw["net_profit"] is None


def test_strict_traversal_failures_and_partial_envelopes():
    with pytest.raises(finance.FinanceTraversalError) as exc:
        finance.finance_view(lambda *_: (500, None), 2, "2026-12-01", "2026-12-07")
    assert isinstance(exc.value, ValueError)
    assert exc.value.result.completeness_state == "failed"
    assert exc.value.result.result_kind == "failed"

    def timeout(*_):
        raise TimeoutError("simulated transport timeout")

    partial = finance.finance_view(
        timeout, 2, "2026-12-01", "2026-12-07", allow_incomplete=True
    )
    assert partial.completeness_state == "unavailable"
    assert partial.completeness_reason == "fetch_error:TimeoutError"
    assert partial.traversal_complete is False
    assert partial.cursor_history == (0,)

    # 204 with an empty adapter payload is the documented terminal response.
    empty_204 = finance.finance_view(
        lambda *_: (204, []), 2, "2026-12-01", "2026-12-07"
    )
    assert empty_204.completeness_state == "empty_complete"
    assert empty_204.traversal_complete is True
    overview = finance.finance_overview(partial)
    assert overview["partial"] is True
    assert overview["completeness_state"] == "unavailable"
    assert overview["actual_sources"] == []
    assert overview["profit"] is None and overview["margin_pct"] is None


@pytest.mark.parametrize("terminal_response", [
    (200, []),
    (204, [_row(1)]),
    (200, [_row(1, currency="EUR")]),
    (200, [_row(1, reportId=9)]),
    (200, [_row(1, dateTo="2026-12-08")]),
    (200, [_row(1, rrdId=None)]),
])
def test_documented_terminal_204_is_required(terminal_response):
    with pytest.raises(finance.FinanceTraversalError):
        finance.finance_view(
            lambda *_: terminal_response, 2, "2026-12-01", "2026-12-07"
        )


def test_page_budget_exhaustion_is_partial_not_complete():
    def pages(report_id, cursor):
        return 200, [_row(cursor + 1)]

    with pytest.raises(finance.FinanceTraversalError) as exc:
        finance.finance_view(
            pages, 2, "2026-12-01", "2026-12-07", max_pages=2
        )
    result = exc.value.result
    assert result.completeness_state == "partial"
    assert result.completeness_reason == "page_budget_exhausted_without_terminal_204"
    assert result.traversal_complete is False
    assert result.row_count == 2
    assert finance.finance_overview(result)["partial"] is True


def test_storage_single_row_is_not_period_completeness():
    row = _storage_row()
    assert finance.storage_total([row]) is None
    assert finance.storage_total([row, row]) is None
    assert finance.storage_total([row], complete=True) is None
    # A bare caller boolean is not evidence.
    assert finance.storage_total([row], completeness={"complete": True}) is None
    assert finance.storage_total(
        [row], completeness={"complete": True, "period_start": "2026-12-01",
                             "period_end": "2026-12-07"}
    ) is None
    assert finance.storage_total(
        [row], completeness={
            "complete": True, "period_start": "2026-12-01",
            "period_end": "2026-12-07", "terminal_evidence": "download_200",
        }
    ) is None  # missing source/task identity


def test_storage_typed_complete_partial_empty_and_period_bounds():
    row = _storage_row()
    complete = _complete_storage([*_storage_week(), _storage_week()[0]])
    assert complete.completeness_state == "partial"
    assert "storage_api_contract_lacks_period_coverage_evidence" in (
        complete.completeness_reason or ""
    )
    assert complete.traversal_complete is False
    assert complete.period_complete is False
    assert finance.storage_total(complete) is None
    assert finance.storage_total(
        complete.rows, completeness=complete
    ) is None
    facts = finance.storage_validation(complete)
    assert facts["observed_storage_sum"] == Decimal("5.5")
    assert facts["observed_sum_complete"] is False

    partial = finance.build_storage_traversal(
        [row], period_start="2026-12-01", period_end="2026-12-07",
        terminal_evidence=None, complete=False,
    )
    assert partial.completeness_state == "partial"
    assert finance.storage_total(partial) is None

    empty = _trusted_empty_204_storage()
    assert empty.completeness_state == "empty_complete"
    assert finance.storage_total(empty) == Decimal("0")

    outside = _complete_storage([_storage_row(date="2026-12-09")])
    assert outside.completeness_state == "partial"
    assert "storage_row_outside_requested_period" in (
        outside.completeness_reason or ""
    )
    assert finance.storage_total(outside) is None

    with pytest.raises(ValueError):
        finance.build_storage_traversal(
            [row], period_start="2026-12-01", period_end="2026-12-09",
            terminal_evidence="200", complete=True,
        )

    contradictory = _complete_storage(terminal_status=204)
    assert contradictory.completeness_state == "partial"
    assert finance.storage_total(contradictory) is None


def test_storage_metadata_reaches_overview_and_is_separate_from_estimates():
    typed = finance.finance_view(
        lambda rid, cursor: (200, [_row(1)]) if cursor == 0 else (204, None),
        2, "2026-12-01", "2026-12-07",
    )
    storage = _complete_storage()
    view = finance.finance_overview(typed, storage_traversal=storage)
    assert view["storage_state"] == "partial"
    assert view["storage_actual"] is None
    assert view["storage_observed"]["amount"] == Decimal("5.5")
    assert view["storage_observed"]["is_complete_actual_total"] is False
    assert view["storage_observed"]["currency"] == "RUB"
    assert view["storage_observed"]["currency_basis"] == (
        "assumed_rub_not_from_api_currency_field"
    )
    assert view["storage_observed"]["currency_field_in_api_contract"] is False
    assert view["storage_estimate"] is None
    assert view["storage_completeness"]["period"] == ["2026-12-01", "2026-12-07"]
    assert view["storage_completeness"]["terminal_status"] == 200
    assert view["storage_completeness"]["completeness_state"] == "partial"
    assert "storage_api_contract_lacks_period_coverage_evidence" in (
        view["storage_completeness"]["completeness_reason"] or ""
    )
    assert view["traversal_complete"] is True
    assert view["net_profit"] is None

    raw_storage = finance.finance_overview(
        typed, storage_rows=[_storage_row()]
    )
    assert raw_storage["storage_actual"] is None
    assert raw_storage["storage_state"] == "unavailable"
    assert "storage_unavailable" in raw_storage["unknowns"]

    estimated = finance.finance_overview(
        typed,
        storage_estimate={
            "ok": True, "storage_cost": Decimal("25.00"), "source": "api",
            "estimated": True, "warehouse": "Central",
            "tariff_date": "2026-12-15",
        },
    )
    assert estimated["storage_actual"] is None
    assert estimated["storage_state"] == "estimated"
    assert estimated["storage_estimate"]["estimated"] is True
    assert estimated["estimated_sources"] == ["tariffs_storage"]


def test_production_service_uses_provider_and_real_typed_chain(monkeypatch):
    created = []

    class FakeTransport:
        def __init__(self, token):
            created.append(token)
            self.pages = {
                0: (200, [_row(1)]),
                1: (200, [_row(2, for_pay="20")]),
                2: (204, None),
            }

        def fetch_page(self, report_id, cursor):
            assert report_id == 2
            return self.pages[cursor]

    monkeypatch.setattr(service, "FinanceReportTransport", FakeTransport)
    provider = StaticCredentialProvider("SYNTHETIC-PROVIDER-TOKEN")
    storage = _complete_storage()
    view = service.run_finance_overview(
        2, "2026-12-01", "2026-12-07",
        credential_provider=provider,
        storage_traversal=storage,
        evidence_refs=("svc-evidence",),
    )
    assert created == ["SYNTHETIC-PROVIDER-TOKEN"]
    assert view["completeness_state"] == "complete"
    assert view["traversal_complete"] is True
    assert view["terminal_status"] == 204
    assert view["terminal_evidence"]["status"] == 204
    assert view["rows"] == 2
    assert view["report_id"] == 2
    assert view["source_evidence_refs"] == ["svc-evidence"]
    assert view["actual_by_operation"]["sale"]["forPay"] == Decimal("100")
    assert view["storage_state"] == "partial"
    assert view["storage_actual"] is None
    assert view["storage_observed"]["amount"] == Decimal("5.5")
    assert view["storage_observed"]["is_complete_actual_total"] is False
    assert view["net_profit"] is None
    assert "SYNTHETIC-PROVIDER-TOKEN" not in repr(view)


def test_production_service_fails_closed_without_provider_or_on_timeout(monkeypatch):
    monkeypatch.setenv("WB_TOKEN", "ENV-TOKEN-MUST-NOT-BE-USED")

    class MustNotConstruct:
        def __init__(self, *args, **kwargs):
            raise AssertionError("env fallback or transport called")

    monkeypatch.setattr(service, "FinanceReportTransport", MustNotConstruct)
    view = service.run_finance_overview(
        2, "2026-12-01", "2026-12-07", credential_provider=None
    )
    assert view["completeness_state"] == "unavailable"
    assert view["completeness_reason"] == "credential_provider_required"
    assert view["traversal_complete"] is False
    assert view["actual_sources"] == []

    class FailingProvider:
        def get_token(self, *, purpose="finance"):
            raise CredentialProviderError("simulated_provider_failure")

    failed = service.run_finance_overview(
        2, "2026-12-01", "2026-12-07", credential_provider=FailingProvider()
    )
    assert failed["completeness_reason"] == "credential_provider_failed:simulated_provider_failure"

    class TimeoutTransport:
        def fetch_page(self, report_id, cursor):
            raise TimeoutError("simulated")

    timed_out = service.run_finance_overview(
        2, "2026-12-01", "2026-12-07",
        credential_provider=StaticCredentialProvider("synthetic-token"),
        transport=TimeoutTransport(),
    )
    assert timed_out["completeness_state"] == "unavailable"
    assert timed_out["partial"] is True
    assert timed_out["traversal_complete"] is False
    assert timed_out["net_profit"] is None


class _Resp:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload or []
        self.headers = {"content-type": "application/json"}

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


def test_finance_transport_sends_provider_token_in_header_not_body(monkeypatch):
    captured = []

    class Client:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, headers=None, json=None):
            captured.append((url, dict(headers or {}), json))
            return _Resp(200, [_row(1)])

    transport = service.FinanceReportTransport(
        "TRANSPORT-SYNTHETIC-TOKEN", client_factory=Client,
        base_url="https://finance.invalid",
    )
    status, page, meta = transport.fetch_page(2, 0)
    assert status == 200 and len(page) == 1
    url, headers, body = captured[0]
    assert url == "https://finance.invalid/api/finance/v1/sales-reports/detailed/2"
    assert headers["Authorization"] == "TRANSPORT-SYNTHETIC-TOKEN"
    assert body == {"limit": 100000, "rrdId": 0}
    assert "TRANSPORT-SYNTHETIC-TOKEN" not in str(body)
    assert "TRANSPORT-SYNTHETIC-TOKEN" not in str(meta)


def test_adapter_path_requires_provider_and_never_falls_back_to_env(monkeypatch, tmp_path):
    monkeypatch.setenv("WB_TOKEN", "ENV-TOKEN-MUST-NOT-BE-USED")
    monkeypatch.setattr("operations.wizards.core.tariff_adapters.wildberries._CACHE_DIR", tmp_path)
    calls = []

    class Client:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, url, headers=None, params=None):
            calls.append((url, dict(headers or {}), params))
            return _Resp(200, {
                "response": {"data": {
                    "currency": "RUB", "dtTillMax": "2026-12-22",
                    "warehouseList": [{
                        "warehouseName": "Central",
                        "boxStorageBase": "0,14", "boxStorageLiter": "0,07",
                        "boxStorageCoefExpr": "115",
                    }],
                }}
            })

    monkeypatch.setattr("operations.wizards.core.tariff_adapters.wildberries.httpx.Client", Client)

    missing = WildberriesAdapter().storage_quote(
        30, 10, warehouse="Central", date="2026-12-15"
    )
    assert missing["ok"] is False
    assert missing["reason"] == "credential_provider_required"
    assert missing["storage_cost"] is None
    assert calls == []

    class Provider:
        def __init__(self):
            self.calls = 0

        def get_token(self, *, purpose="finance"):
            self.calls += 1
            return "PROVIDER-SYNTHETIC-TOKEN"

    provider = Provider()
    ok = WildberriesAdapter(credential_provider=provider).storage_quote(
        30, 10, warehouse="Central", date="2026-12-15"
    )
    assert provider.calls == 1
    assert ok["ok"] is True
    assert ok["source"] == "api"
    assert calls and calls[0][1]["Authorization"] == "PROVIDER-SYNTHETIC-TOKEN"
    assert calls[0][1]["Authorization"] != "ENV-TOKEN-MUST-NOT-BE-USED"

    class FailingProvider:
        def get_token(self, *, purpose="finance"):
            raise RuntimeError("do not leak secret detail")

    failed = WildberriesAdapter(
        credential_provider=FailingProvider()
    ).storage_quote(30, 10, warehouse="Central", date="2026-12-15")
    assert failed["ok"] is False
    assert failed["reason"] == "credential_provider_failed"
    assert "secret" not in str(failed)

    failed_direct = WildberriesTariffs(
        credential_provider=FailingProvider()
    ).calc_storage(30, 10, "FBW", warehouse="Central", date="2026-12-15")
    assert failed_direct["ok"] is False
    assert failed_direct["reason"] == "credential_provider_failed"
