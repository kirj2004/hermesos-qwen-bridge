"""Offline-only WB Finance vertical slice.

This module is deliberately importable only by the offline router.  It has no
live transport, no credential lookup outside the synthetic test provider, no
warehouse quote and no write operation.  It reuses the CORRECTIVE-03 adapters
but constructs the offline transports explicitly, so a missing/misconfigured
argument cannot fall back to the live path.

Status vocabulary is the UI contract: success, partial, empty, unavailable,
error.  UNKNOWN/PARTIAL are never coerced to zero; offline paidStorage rows
remain partial/observed-only and never become a production actual total.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date
from decimal import Decimal
from typing import Any, Callable
from urllib.parse import urlparse

from operations.wizards.core import wb_finance as finance
from operations.wizards.core.wb_credentials import StaticCredentialProvider
from operations.wizards.core.wb_finance_offline import OfflinePaidStorageLifecycleTransport
from wizards.services.finance_overview import run_finance_overview

MODE = "offline_fixture"
TRUST_STATE = "offline_fixture"
SYNTHETIC_TOKEN = "SYNTHETIC-OFFLINE-TOKEN-NOT-A-SECRET"
REPORT_ID = 123456
DEFAULT_START = "2026-12-08"
DEFAULT_END = "2026-12-14"
SELLER = "Synthetic WB Seller"

FINANCE_ONLY_SCENARIOS = {
    "finance_complete",
    "finance_partial",
    "finance_missing_field",
    "finance_empty_documented",
    "finance_transport_error",
    "finance_http_500",
}
STORAGE_SCENARIOS = {
    "storage_partial",
    "storage_empty_204",
    "storage_timeout",
}
OFFLINE_SCENARIOS = FINANCE_ONLY_SCENARIOS | STORAGE_SCENARIOS


class OfflineSliceError(ValueError):
    """Invalid offline-slice request; no exception details are returned to UI."""


def _require_date(value: str, field: str) -> str:
    if not isinstance(value, str):
        raise OfflineSliceError(f"{field}_must_be_iso_date")
    try:
        parsed = date.fromisoformat(value)
    except ValueError as exc:
        raise OfflineSliceError(f"{field}_invalid") from exc
    if parsed.isoformat() != value:
        raise OfflineSliceError(f"{field}_invalid")
    return value


def _valid_scope(start: str, end: str) -> None:
    _require_date(start, "period_start")
    _require_date(end, "period_end")
    if start > end:
        raise OfflineSliceError("period_start_after_period_end")


def _finance_row(
    rrd_id: int,
    *,
    start: str = DEFAULT_START,
    end: str = DEFAULT_END,
    amount: str = "100.00",
    missing_fields: set[str] | None = None,
) -> dict[str, Any]:
    row: dict[str, Any] = {
        "reportId": REPORT_ID,
        "dateFrom": start,
        "dateTo": end,
        "rrdId": rrd_id,
        "sellerOperName": SELLER,
        "currency": "RUB",
    }
    for field in finance.FIELDS:
        row[field] = amount
    for field in (missing_fields or set()):
        row.pop(field, None)
    return row


def _storage_row(
    warehouse_price: str = "100.00",
    *,
    start: str = DEFAULT_START,
    end: str = DEFAULT_END,
) -> dict[str, Any]:
    return {
        "date": start,
        "logWarehouseCoef": 1.0,
        "officeId": 0,
        "warehouse": "Synthetic Warehouse",
        "warehouseCoef": 1.0,
        "giId": 123456,
        "chrtId": 1234567,
        "size": "0.01",
        "barcode": "0000000000001",
        "subject": "Synthetic Subject",
        "brand": "Synthetic Brand",
        "vendorCode": "SKU-001",
        "nmId": 1234567,
        "volume": "0.01",
        "calcType": "PALET",
        "warehousePrice": warehouse_price,
        "barcodesCount": 1,
        "palletPlaceCode": 0,
        "palletCount": 1,
        "originalDate": DEFAULT_START,
        "loyaltyDiscount": 0,
        "tariffFixDate": DEFAULT_START,
        "tariffLowerDate": DEFAULT_START,
    }


class OfflineFinanceReportTransport:
    """Scripted, GET-only fixture transport for one detailed WB report.

    The transport owns no credentials and no live client.  It returns the
    documented (status, rows, meta) tuple accepted by traverse_finance_report.
    """

    trust_state = TRUST_STATE

    def __init__(
        self,
        scenario: str,
        *,
        report_id: int = REPORT_ID,
        start: str = DEFAULT_START,
        end: str = DEFAULT_END,
    ) -> None:
        self.scenario = scenario
        self.report_id = report_id
        self.start = start
        self.end = end
        self.calls: list[dict[str, Any]] = []

    def _meta(self, content: bytes | None) -> dict[str, Any]:
        return {
            "response_sha256": hashlib.sha256(content).hexdigest() if content else None,
            "content_type": "application/json" if content else None,
        }

    def fetch_page_receipt(
        self, report_id: int, cursor: int
    ) -> tuple[int, Any, dict[str, Any], finance.FinanceResponseReceipt | None]:
        """Explicit offline receipt for fixture pages (never production trust)."""
        status, page, meta = self.fetch_page(report_id, cursor)
        if status not in (200, 204):
            return status, page, meta, None
        if status == 204:
            content = b""
        else:
            content = json.dumps(
                page if isinstance(page, list) else [],
                separators=(",", ":"),
            ).encode("utf-8")
        digest = hashlib.sha256(content).hexdigest()
        meta = {**meta, "response_sha256": digest}
        receipt = finance._issue_finance_receipt(
            transport_id="offline-fixture-transport",
            report_id=report_id,
            period_start=self.start,
            period_end=self.end,
            status=status,
            body=content,
            content_type="application/json",
            trust_state=TRUST_STATE,
            issuer="offline_fixture_transport",
            register=False,
        )
        return status, page, meta, receipt

    def fetch_page(self, report_id: int, cursor: int) -> tuple[int, Any, dict[str, Any]]:
        self.calls.append(
            {"method": "GET", "report_id": report_id, "cursor": cursor}
        )
        # The service constructs this transport with the same report_id; a
        # mismatch is a programming error and is rejected before any page is
        # read by the caller's scope validation.
        if report_id != self.report_id:
            raise finance.FinanceTraversalError(
                finance.FinanceTraversal(
                    report_id=self.report_id,
                    period_start=self.start,
                    period_end=self.end,
                    completeness_state="unavailable",
                    completeness_reason="report_id_mismatch",
                )
            )

        if self.scenario == "finance_transport_error":
            if cursor == 0:
                return (
                    200,
                    [
                        _finance_row(1, start=self.start, end=self.end),
                        _finance_row(2, start=self.start, end=self.end),
                    ],
                    self._meta(b'["page1"]'),
                )
            raise TimeoutError("synthetic offline timeout")
        if self.scenario == "finance_http_500":
            if cursor == 0:
                return (
                    200,
                    [
                        _finance_row(1, start=self.start, end=self.end),
                        _finance_row(2, start=self.start, end=self.end),
                    ],
                    self._meta(b'["page1"]'),
                )
            return 500, None, self._meta(None)
        if self.scenario == "finance_empty_documented":
            return 204, None, self._meta(None)
        if self.scenario == "finance_missing_field":
            if cursor == 0:
                return (
                    200,
                    [
                        _finance_row(1, start=self.start, end=self.end),
                        _finance_row(
                            2,
                            start=self.start,
                            end=self.end,
                            missing_fields={"penalty"},
                        ),
                    ],
                    self._meta(b'["page1"]'),
                )
            if cursor == 2:
                return (
                    200,
                    [_finance_row(3, start=self.start, end=self.end)],
                    self._meta(b'["page2"]'),
                )
            return 204, None, self._meta(None)
        if self.scenario == "finance_partial":
            if cursor == 0:
                return (
                    200,
                    [
                        _finance_row(1, start=self.start, end=self.end),
                        _finance_row(2, start=self.start, end=self.end),
                    ],
                    self._meta(b'["page1"]'),
                )
            return 200, [], self._meta(b"[]")

        # Complete scenario: page 1 has rrdId 1..2, page 2 has rrdId 3, then
        # the documented terminal 204.  The cursor is the last rrdId.
        if cursor == 0:
            return (
                200,
                [
                    _finance_row(1, start=self.start, end=self.end),
                    _finance_row(2, start=self.start, end=self.end),
                ],
                self._meta(b'["page1"]'),
            )
        if cursor == 2:
            return (
                200,
                [_finance_row(3, start=self.start, end=self.end)],
                self._meta(b'["page2"]'),
            )
        return 204, None, self._meta(None)


def _storage_responder(
    scenario: str,
    start: str = DEFAULT_START,
    end: str = DEFAULT_END,
) -> Callable[[str, str, dict[str, str]], tuple[int, bytes, str | None]]:
    task_id = "offline-task-1"

    def responder(
        _url: str, method: str, _headers: dict[str, str]
    ) -> tuple[int, bytes, str | None]:
        if method != "GET":
            return 405, b"", None
        path = urlparse(_url).path
        if path == "/api/v1/paid_storage":
            return (
                200,
                json.dumps({"data": {"taskId": task_id}}).encode("utf-8"),
                "application/json",
            )
        if path == f"/api/v1/paid_storage/tasks/{task_id}/status":
            status = "pending" if scenario == "storage_timeout" else "done"
            return (
                200,
                json.dumps({"data": {"id": task_id, "status": status}}).encode("utf-8"),
                "application/json",
            )
        if path == f"/api/v1/paid_storage/tasks/{task_id}/download":
            if scenario == "storage_empty_204":
                return 204, b"", None
            return (
                200,
                json.dumps([_storage_row(start=start, end=end)]).encode("utf-8"),
                "application/json",
            )
        return 404, b"", None

    return responder


def _dec_str(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, str)):
        try:
            return format(Decimal(str(value)), "f")
        except Exception:
            return str(value)
    return None


def _jsonable(value: Any) -> Any:
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if isinstance(value, (str, int, bool)) or value is None:
        return value
    return str(value)


def _normalized_result_kind(result: dict[str, Any]) -> str:
    completeness = result.get("completeness_state")
    if completeness == "empty_complete" or result.get("result_kind") == "empty":
        return "empty"
    if completeness == "complete":
        return "complete"
    if completeness == "partial":
        return "partial"
    return result.get("result_kind") or "unavailable"


def _missing_financial_fields(actual_by_operation: dict[str, Any]) -> list[str]:
    missing: set[str] = set()
    for values in actual_by_operation.values():
        if not isinstance(values, dict):
            continue
        for field, value in values.items():
            if value is None:
                missing.add(str(field))
    return sorted(missing)


def _storage_summary(
    result: dict[str, Any], *, requested: bool
) -> dict[str, Any]:
    completeness = result.get("storage_completeness") or {}
    if not requested:
        return {
            "requested": False,
            "state": "not_requested",
            "completeness_state": "not_requested",
            "completeness_reason": "storage_not_requested",
            "actual_total": None,
            "observed_total": None,
            "is_complete_actual_total": False,
            "task_id": None,
            "document_sha256": None,
            "currency": None,
            "contract_limitation": (
                "paidStorage was not requested in this finance-only scenario."
            ),
        }
    observed = result.get("storage_observed") or {}
    observed_amount = observed.get("amount") if isinstance(observed, dict) else None
    actual = _dec_str(result.get("storage_actual"))
    state = result.get("storage_state") or "unavailable"
    return {
        "requested": True,
        "state": state,
        "completeness_state": completeness.get("completeness_state"),
        "completeness_reason": completeness.get("completeness_reason"),
        "actual_total": actual,
        "observed_total": _dec_str(observed_amount),
        "is_complete_actual_total": actual is not None and state == "actual",
        "task_id": completeness.get("task_id"),
        "document_sha256": completeness.get("document_sha256"),
        "currency": completeness.get("currency"),
        "contract_limitation": completeness.get("contract_limitation"),
    }


def _state_for(
    result: dict[str, Any], *, storage_requested: bool
) -> str:
    completeness_state = result.get("completeness_state")
    traversal_complete = result.get("traversal_complete") is True
    finance_complete = traversal_complete and completeness_state in (
        "complete",
        "empty_complete",
    )
    if finance_complete and result.get("result_kind") == "empty":
        return "empty"
    storage_state = result.get("storage_state")
    if finance_complete and (not storage_requested or storage_state == "actual"):
        return "success"
    if finance_complete or (result.get("rows") or 0) > 0:
        return "partial"
    return "unavailable"


def _reasons_for(result: dict[str, Any], *, storage_requested: bool) -> list[str]:
    reasons: list[str] = []
    completeness = result.get("completeness_state")
    if completeness not in ("complete", "empty_complete"):
        reasons.append(result.get("completeness_reason") or completeness or "finance_incomplete")
    if storage_requested:
        storage_completeness = (result.get("storage_completeness") or {}).get(
            "completeness_state"
        )
        if storage_completeness not in ("complete", "empty_complete"):
            reasons.append(
                (result.get("storage_completeness") or {}).get("completeness_reason")
                or storage_completeness
                or "storage_incomplete"
            )
    elif result.get("storage_state") not in (None, "not_requested"):
        reasons.append("storage_not_requested")
    return sorted({reason for reason in reasons if reason})


def build_wb_finance_offline_result(
    scenario: str,
    *,
    start: str = DEFAULT_START,
    end: str = DEFAULT_END,
    report_id: int = REPORT_ID,
) -> dict[str, Any]:
    """Build one offline fixture result; never a live provider."""
    if scenario not in OFFLINE_SCENARIOS:
        raise OfflineSliceError("unknown_scenario")
    _valid_scope(start, end)
    if type(report_id) is not int or report_id <= 0:
        raise OfflineSliceError("invalid_report_id")

    storage_requested = scenario in STORAGE_SCENARIOS
    report_transport = OfflineFinanceReportTransport(
        scenario, report_id=report_id, start=start, end=end
    )
    storage_transport = None
    if storage_requested:
        storage_transport = OfflinePaidStorageLifecycleTransport(
            _storage_responder(scenario)
        )

    provider = StaticCredentialProvider(SYNTHETIC_TOKEN)
    try:
        result = run_finance_overview(
            report_id,
            start,
            end,
            credential_provider=provider,
            transport=report_transport,
            paid_storage_period=(start, end) if storage_requested else None,
            paid_storage_transport=storage_transport,
            paid_storage_max_polls=10,
            allow_offline_fixture=True,
        )
    except Exception:
        return {
            "schema_version": "wb-finance-offline/1",
            "mode": MODE,
            "trust_state": TRUST_STATE,
            "scenario": scenario,
            "synthetic_data": True,
            "period": [start, end],
            "state": "error",
            "reasons": ["offline_slice_error"],
            "unknowns": ["offline_slice_error"],
            "finance": {
                "completeness_state": "unavailable",
                "completeness_reason": "offline_slice_error",
                "row_count": 0,
                "page_count": 0,
                "terminal_status": None,
                "source": None,
                "method": None,
                "endpoint": None,
                "retrieved_at": None,
                "result_kind": "unavailable",
                "traversal_complete": False,
                "actual_by_operation": {},
            },
            "storage": _storage_summary(
                {
                    "storage_state": "unavailable",
                    "storage_completeness": {},
                    "storage_actual": None,
                    "storage_observed": {},
                },
                requested=storage_requested,
            ),
            "figures": {"net_profit": None, "margin_pct": None, "totals": None},
            "limitations": [
                "OFFLINE FIXTURE — SYNTHETIC DATA, NOT PRODUCTION WILDBERIES FINANCE.",
                "The offline slice failed before producing a domain result.",
            ],
        }

    actual_by_operation = _jsonable(result.get("actual_by_operation") or {})
    missing_fields = _missing_financial_fields(actual_by_operation)
    finance_view = {
        "completeness_state": result.get("completeness_state"),
        "completeness_reason": result.get("completeness_reason"),
        "row_count": result.get("rows"),
        "page_count": result.get("page_count"),
        "terminal_status": result.get("terminal_status"),
        "source": result.get("source"),
        "method": result.get("method"),
        "endpoint": result.get("endpoint"),
        "retrieved_at": result.get("retrieved_at"),
        "result_kind": "partial" if missing_fields else _normalized_result_kind(result),
        "traversal_complete": result.get("traversal_complete"),
        "field_completeness_state": "partial" if missing_fields else "complete",
        "missing_fields": missing_fields,
        "actual_by_operation": actual_by_operation,
    }
    storage_view = _storage_summary(result, requested=storage_requested)
    unknowns = list(result.get("unknowns") or [])
    if missing_fields:
        unknowns.append("missing_financial_field")
        unknowns.extend(f"missing_field:{field}" for field in missing_fields)
    if not storage_requested:
        unknowns.append("storage_not_requested")
    unknowns.append("offline_fixture_not_production")
    state = _state_for(result, storage_requested=storage_requested)
    reasons = _reasons_for(result, storage_requested=storage_requested)
    if missing_fields:
        state = "partial"
        reasons.append("missing_financial_field")
    limitations = [
        "OFFLINE FIXTURE — SYNTHETIC DATA, NOT PRODUCTION WILDBERIES FINANCE.",
        result.get("limitations")
        or "No net profit, margin or settlement confirmation is asserted.",
    ]
    if missing_fields:
        limitations.append(
            "Missing financial field(s) "
            + ", ".join(missing_fields)
            + " are not treated as zero."
        )
    return {
        "schema_version": "wb-finance-offline/1",
        "mode": MODE,
        "trust_state": TRUST_STATE,
        "scenario": scenario,
        "synthetic_data": True,
        "period": [start, end],
        "currency": result.get("currency"),
        "state": state,
        "reasons": reasons,
        "unknowns": sorted(set(unknowns)),
        "finance": finance_view,
        "storage": storage_view,
        "figures": {
            "net_profit": None,
            "margin_pct": None,
            "totals": None,
        },
        "limitations": limitations,
        "transport_calls": [
            {"method": call["method"], "cursor": call["cursor"]}
            for call in report_transport.calls
        ],
        "storage_transport_calls": (
            len(getattr(storage_transport, "calls", []))
            if storage_transport is not None
            else 0
        ),
    }


__all__ = [
    "MODE",
    "TRUST_STATE",
    "OFFLINE_SCENARIOS",
    "OfflineSliceError",
    "build_wb_finance_offline_result",
]
