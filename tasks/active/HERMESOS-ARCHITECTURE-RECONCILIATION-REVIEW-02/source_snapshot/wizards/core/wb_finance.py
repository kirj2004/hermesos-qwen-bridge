"""Bounded WB Finance statement and typed traversal envelopes.

Decimal values are never reconstructed from floats.  Finance and storage
traversals are typed envelopes: completeness is an explicit property of a
validated traversal, never inferred from HTTP 2xx, non-empty rows, a report ID
or a raw row list.  A partial/unknown traversal cannot silently become a
complete figure.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import secrets
import time
import zipfile
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import PurePosixPath
from typing import Any, Callable
from urllib.parse import urlencode, urlsplit

import httpx

FIELDS = ("retailAmount", "forPay", "ppvzSalesCommission", "acquiringFee",
          "deliveryService", "paidStorage", "paidAcceptance", "penalty", "deduction",
          "additionalPayment")

FINANCE_METHOD = "postV1SalesReportsDetailedReportId"
FINANCE_ENDPOINT = "/api/finance/v1/sales-reports/detailed/{reportId}"
FINANCE_FAMILY = "finance-api"
STORAGE_METHOD = "getV1PaidStorageTasksTaskIdDownload"
STORAGE_ENDPOINT = "/api/v1/paid_storage/tasks/{taskId}/download"
STORAGE_FAMILY = "seller-analytics-api"
STORAGE_CONTRACT_REF = (
    "sources/wb_openapi_2026-12-15/12-reports.yaml"
    "#getV1PaidStorageTasksTaskIdDownload"
)
FINANCE_CONTRACT_REF = (
    "sources/wb_openapi_2026-12-15/13-finances.yaml"
    "#postV1SalesReportsDetailedReportId"
)
STORAGE_API_BASE = "https://seller-analytics-api.wildberries.ru"
STORAGE_CREATE_ENDPOINT = "/api/v1/paid_storage"
STORAGE_STATUS_ENDPOINT = "/api/v1/paid_storage/tasks/{taskId}/status"
STORAGE_CREATE_CONTRACT_REF = (
    "sources/wb_openapi_2026-12-15/12-reports.yaml#getV1PaidStorage"
)
STORAGE_STATUS_CONTRACT_REF = (
    "sources/wb_openapi_2026-12-15/12-reports.yaml"
    "#getV1PaidStorageTasksTaskIdStatus"
)
PRODUCTION_TRUST_STATE = "production_http"
OFFLINE_FIXTURE_TRUST_STATE = "offline_fixture"
UINT64_MAX = (1 << 64) - 1
PAID_STORAGE_API_REQUIRED_FIELDS = (
    "date", "logWarehouseCoef", "officeId", "warehouse", "warehouseCoef",
    "giId", "chrtId", "size", "barcode", "subject", "brand", "vendorCode",
    "nmId", "volume", "calcType", "warehousePrice", "barcodesCount",
    "palletPlaceCode", "palletCount", "originalDate", "loyaltyDiscount",
    "tariffFixDate", "tariffLowerDate",
)
PAID_STORAGE_NORMALIZATION_BASIS = "paid_storage_api_v1"
PAID_STORAGE_IDENTITY_BASIS = "not_available_no_documented_stable_row_id"
PAID_STORAGE_IDENTITY_LIMITATION = (
    "Pinned ResponsePaidStorage schema documents no stable unique row "
    "identifier; source_row_id is null and is never synthesized from "
    "barcode, nmId, giId, chrtId, dates or other fields."
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class _EnvelopeMapping:
    """Mapping compatibility for callers that used dict-shaped results."""

    def as_dict(self) -> dict[str, Any]:  # pragma: no cover - overridden
        raise NotImplementedError

    def __getitem__(self, key: str) -> Any:
        return self.as_dict()[key]

    def get(self, key: str, default: Any = None) -> Any:
        return self.as_dict().get(key, default)

    def keys(self):
        return self.as_dict().keys()

    def items(self):
        return self.as_dict().items()

    def values(self):
        return self.as_dict().values()

    def __iter__(self):
        return iter(self.as_dict())

    def __len__(self) -> int:
        return len(self.as_dict())

    def __contains__(self, key: object) -> bool:
        return key in self.as_dict()


class FinanceTraversalError(ValueError):
    """Strict finance_view failure carrying the typed partial/failed result."""

    def __init__(self, result: "FinanceTraversal") -> None:
        self.result = result
        reason = result.completeness_reason or result.completeness_state
        super().__init__(f"Unconfirmed WB traversal: {reason}")


@dataclass
class FinanceTraversal(_EnvelopeMapping):
    """Typed result of one bounded detailed-report traversal.

    ``rows`` is the attributable record list; legacy mapping key ``"rows"``
    remains the row count so existing bounded callers do not change meaning.
    """

    report_id: int
    period_start: str
    period_end: str
    rows: tuple[dict[str, Any], ...] = ()
    pages: tuple[dict[str, Any], ...] = ()
    cursor_history: tuple[int, ...] = ()
    terminal_status: int | None = None
    terminal_evidence: dict[str, Any] | None = None
    completeness_state: str = "unavailable"
    completeness_reason: str | None = None
    currency: str | None = None
    source: str = FINANCE_METHOD
    api_family: str = FINANCE_FAMILY
    method: str = FINANCE_METHOD
    endpoint: str = FINANCE_ENDPOINT
    retrieved_at: str = field(default_factory=_utc_now)
    evidence_refs: tuple[str, ...] = ()
    result_kind: str = "unavailable"
    row_count: int = 0
    traversal_complete: bool = False
    settlement_confirmed: bool = False
    net_profit: None = None
    limitation: str = "Source subtotals only, no payment reconciliation"
    by_operation: dict[str, dict[str, Decimal | None]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.rows = tuple(self.rows)
        self.pages = tuple(self.pages)
        self.cursor_history = tuple(self.cursor_history)
        self.evidence_refs = tuple(self.evidence_refs)
        if self.row_count == 0:
            self.row_count = len(self.rows)

    @property
    def period(self) -> list[str]:
        return [self.period_start, self.period_end]

    @property
    def method_identity(self) -> str:
        return self.method

    @property
    def page_count(self) -> int:
        return len(self.pages)

    def as_dict(self) -> dict[str, Any]:
        return {
            "report_id": self.report_id,
            "period": self.period,
            "period_start": self.period_start,
            "period_end": self.period_end,
            "rows": self.row_count,
            "row_count": self.row_count,
            "row_records": list(self.rows),
            "pages": list(self.pages),
            "page_count": self.page_count,
            "cursor_history": list(self.cursor_history),
            "terminal_status": self.terminal_status,
            "terminal_evidence": self.terminal_evidence,
            "completeness_state": self.completeness_state,
            "completeness_reason": self.completeness_reason,
            "traversal_complete": self.traversal_complete,
            "result_kind": self.result_kind,
            "currency": self.currency,
            "source": self.source,
            "api_family": self.api_family,
            "method": self.method,
            "endpoint": self.endpoint,
            "retrieved_at": self.retrieved_at,
            "evidence_refs": list(self.evidence_refs),
            "by_operation": self.by_operation,
            "settlement_confirmed": self.settlement_confirmed,
            "net_profit": self.net_profit,
            "limitation": self.limitation,
        }


@dataclass
class StorageTraversal(_EnvelopeMapping):
    """Typed paid-storage result, separate from tariff-derived estimates."""

    period_start: str
    period_end: str
    rows: tuple[dict[str, Any], ...] = ()
    pages: tuple[dict[str, Any], ...] = ()
    cursor_history: tuple[int, ...] = ()
    pagination_model: str = "single_report_task_no_cursor"
    terminal_status: int | None = None
    terminal_evidence: Any = None
    currency: str | None = "RUB"
    api_currency_fact: str | None = None
    currency_basis: str = "assumed_rub_not_from_api_currency_field"
    currency_field_in_api_contract: bool = False
    source: str = STORAGE_METHOD
    api_family: str = STORAGE_FAMILY
    method: str = STORAGE_METHOD
    endpoint: str = STORAGE_ENDPOINT
    warehouse_identity: str | None = None
    task_id: str | None = None
    document_sha256: str | None = None
    retrieved_at: str = field(default_factory=_utc_now)
    evidence_refs: tuple[str, ...] = ()
    completeness_state: str = "unavailable"
    completeness_reason: str | None = None
    result_kind: str = "unavailable"
    traversal_complete: bool = False
    row_count: int = 0

    def __post_init__(self) -> None:
        self.rows = tuple(self.rows)
        self.pages = tuple(self.pages)
        self.cursor_history = tuple(self.cursor_history)
        self.evidence_refs = tuple(self.evidence_refs)
        if self.row_count == 0:
            self.row_count = len(self.rows)

    @property
    def period(self) -> list[str]:
        return [self.period_start, self.period_end]

    @property
    def period_complete(self) -> bool:
        return self.completeness_state in ("complete", "empty_complete") and bool(
            self.traversal_complete
        )

    @property
    def method_identity(self) -> str:
        return self.method

    def as_dict(self) -> dict[str, Any]:
        return {
            "period": self.period,
            "period_start": self.period_start,
            "period_end": self.period_end,
            "rows": list(self.rows),
            "row_count": self.row_count,
            "pages": list(self.pages),
            "cursor_history": list(self.cursor_history),
            "pagination_model": self.pagination_model,
            "terminal_status": self.terminal_status,
            "terminal_evidence": _terminal_evidence_view(self.terminal_evidence),
            "currency": self.currency,
            "api_currency_fact": self.api_currency_fact,
            "currency_basis": self.currency_basis,
            "currency_field_in_api_contract": self.currency_field_in_api_contract,
            "source": self.source,
            "api_family": self.api_family,
            "method": self.method,
            "endpoint": self.endpoint,
            "warehouse_identity": self.warehouse_identity,
            "task_id": self.task_id,
            "document_sha256": self.document_sha256,
            "retrieved_at": self.retrieved_at,
            "evidence_refs": list(self.evidence_refs),
            "completeness_state": self.completeness_state,
            "completeness_reason": self.completeness_reason,
            "result_kind": self.result_kind,
            "traversal_complete": self.traversal_complete,
            "period_complete": self.period_complete,
        }


def money(value):
    if value is None:
        return None
    if type(value) not in (int, str, Decimal) or not re.fullmatch(
            r"-?[0-9]{1,14}(?:[.,][0-9]{1,6})?", str(value)):
        raise ValueError("Invalid WB amount")
    return Decimal(str(value).replace(",", "."))


def amounts(row):
    if row.get("currency") != "RUB":
        raise ValueError("Unconfirmed WB currency")
    return {key: money(row.get(key)) for key in FIELDS}


def statement(rows, *, complete=False):
    """Single report, single seller. Do not net overlapping WB measures.

    WB contract: rrdId is the row cursor inside one reportId. Identity is
    (reportId, rrdId); an identical duplicate is idempotent, a differing row
    with the same identity is a conflict. A report without a trusted seller
    binding is not proof of the seller.
    """
    seen = {}
    groups = {}
    for row in rows:
        report = row.get("reportId")
        if type(report) is not int or report <= 0:
            raise ValueError("Missing report")
        if seen and report != next(iter(seen.values()))["reportId"]:
            raise ValueError("Mixed reports")
        period = day(row.get("dateFrom")), day(row.get("dateTo"))
        if period[0] > period[1] or (seen and period != first_period):
            raise ValueError("Invalid or mixed period")
        first_period = period
        key = row.get("rrdId")
        kind = row.get("sellerOperName")
        if type(key) is not int or key <= 0 or not isinstance(kind, str) or not kind.strip():
            raise ValueError("Missing statement identity")
        values = amounts(row)
        if key in seen:
            if seen[key] != row:
                raise ValueError("Conflicting statement row")
            continue
        seen[key] = row
        target = groups.setdefault(kind, dict.fromkeys(FIELDS, Decimal(0)))
        for name, value in values.items():
            previous = target[name]
            target[name] = None if previous is None or value is None else previous + value
    return {"by_operation": groups, "rows": len(seen), "currency": "RUB" if seen else None,
            "traversal_complete": complete is True, "settlement_confirmed": False}


def day(text):
    if not isinstance(text, str):
        raise ValueError("Invalid WB calendar day")
    try:
        parsed = date.fromisoformat(text)
    except ValueError as exc:
        raise ValueError("Invalid WB calendar day") from exc
    if parsed.isoformat() != text:
        raise ValueError("Invalid WB calendar day")
    return text


_STORAGE_TERMINAL_STATUSES = (200, 204)
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

# KIR-70-CORRECTIVE-01: the pinned paidStorage download contract documents no
# per-day coverage field, no cursor/pagination model and no currency field.
# Seven calendar dates, non-empty rows, HTTP 200, task status done or one
# warehouse cannot prove that every storage charge for the period was returned.
# Do not invent a completeness signal the API does not document; observed rows
# remain a bounded partial observation until a documented coverage proof exists.
STORAGE_CURRENCY_BASIS = "assumed_rub_not_from_api_currency_field"
STORAGE_CONTRACT_LIMITATION = (
    "Pinned getV1PaidStorageTasksTaskIdDownload contract documents no per-day "
    "coverage field, no cursor/pagination evidence and no currency field; "
    "presence of rows/dates, one HTTP 200, task status done or one warehouse "
    "does not prove full-period storage completeness."
)


def storage_contract_capabilities() -> dict[str, Any]:
    """Pinned API capability facts relevant to storage completeness/currency."""
    return {
        "method": STORAGE_METHOD,
        "endpoint": STORAGE_ENDPOINT,
        "contract_ref": (
            "sources/wb_openapi_2026-12-15/12-reports.yaml"
            "#getV1PaidStorageTasksTaskIdDownload"
        ),
        "documented_period_coverage_evidence": False,
        "documented_cursor_or_pagination_evidence": False,
        "documented_currency_field": False,
        "documented_success_status": 200,
        "documented_no_data_terminal_status": 204,
        "documented_task_status_done_means_report_ready_only": True,
    }


class PaidStorageTransportError(RuntimeError):
    """Fail-closed paidStorage transport/lifecycle error (no token leakage)."""


@dataclass(frozen=True)
class StorageResponseReceipt:
    """Process-registered production HTTP receipt for one paidStorage response.

    Only :class:`PaidStorageDownloadTransport` issues registered receipts, and
    only after an observed create -> status done -> download lifecycle carried
    over its pinned production HTTP boundary.  A hand-built receipt/dataclass,
    caller mapping, test fixture or copied SHA string is not trusted terminal
    provenance.  Test/offline fixtures have a distinct trust state and cannot
    produce production provenance or a confirmed empty result.
    """

    receipt_id: str
    issuer: str
    method: str
    endpoint: str
    task_id: str
    request_context: dict[str, Any]
    status: int
    body_sha256: str
    body_length: int
    content_type: str | None
    contract_ref: str
    received_at: str
    body: bytes = field(repr=False)
    trust_state: str = "unverified"
    lifecycle_id: str | None = None
    create_response_sha256: str | None = None
    status_response_sha256: str | None = None

    def to_evidence_dict(self) -> dict[str, Any]:
        return {
            "receipt_id": self.receipt_id,
            "issuer": self.issuer,
            "trust_state": self.trust_state,
            "lifecycle_id": self.lifecycle_id,
            "status": self.status,
            "documented_terminal": (
                self.trust_state == PRODUCTION_TRUST_STATE
                and self.method == STORAGE_METHOD
                and self.endpoint == STORAGE_ENDPOINT
                and self.status in _STORAGE_TERMINAL_STATUSES
            ),
            "contract_ref": self.contract_ref,
            "task_id": self.task_id,
            "response_sha256": self.body_sha256,
            "body_length": self.body_length,
            "content_type": self.content_type,
            "request_context": dict(self.request_context),
            "create_response_sha256": self.create_response_sha256,
            "status_response_sha256": self.status_response_sha256,
            "received_at": self.received_at,
            "transport_provenance": (
                "registered_http_response_receipt"
                if self.trust_state == PRODUCTION_TRUST_STATE
                else "non_production_fixture_not_trusted"
            ),
        }


@dataclass(frozen=True)
class FinanceResponseReceipt:
    """Process-registered production HTTP receipt for one detailed report.

    Only :class:`~wizards.services.finance_overview.FinanceReportTransport`
    issues a receipt, and only after an observed HTTP response at the pinned
    detailed-report endpoint.  A hand-built receipt, caller mapping, test
    fixture or copied SHA string is not trusted terminal provenance.  The
    204 no-data terminal must be empty; a receipt for a 200 page is diagnostic
    only and cannot by itself make a traversal complete.
    """

    receipt_id: str
    issuer: str
    method: str
    endpoint: str
    report_id: int
    period_start: str
    period_end: str
    request_context: dict[str, Any]
    status: int
    body_sha256: str
    body_length: int
    content_type: str | None
    contract_ref: str
    received_at: str
    body: bytes = field(repr=False)
    trust_state: str = "unverified"
    transport_id: str | None = None
    page_count: int | None = None

    def to_evidence_dict(self) -> dict[str, Any]:
        return {
            "receipt_id": self.receipt_id,
            "issuer": self.issuer,
            "trust_state": self.trust_state,
            "status": self.status,
            "documented_terminal": (
                self.trust_state == PRODUCTION_TRUST_STATE
                and self.method == FINANCE_METHOD
                and self.endpoint == FINANCE_ENDPOINT
                and self.status == 204
            ),
            "contract_ref": self.contract_ref,
            "report_id": self.report_id,
            "response_sha256": self.body_sha256,
            "body_length": self.body_length,
            "content_type": self.content_type,
            "request_context": dict(self.request_context),
            "received_at": self.received_at,
            "transport_id": self.transport_id,
            "page_count": self.page_count,
            "transport_provenance": (
                "registered_http_response_receipt"
                if self.trust_state == PRODUCTION_TRUST_STATE
                else "non_production_fixture_not_trusted"
            ),
        }


@dataclass(frozen=True)
class PaidStorageLifecycle:
    """Public handle for one create -> status -> download lifecycle.

    The registry, not this handle, is authoritative; constructing a handle
    manually cannot authorize a download or mint a trusted receipt.
    """

    lifecycle_id: str
    task_id: str
    period_start: str
    period_end: str
    create_request_path: str
    create_response_sha256: str
    create_status: int
    created_at: str
    trust_state: str = PRODUCTION_TRUST_STATE


@dataclass(frozen=True)
class PaidStorageTaskStatus:
    lifecycle_id: str
    task_id: str
    status: str
    status_response_sha256: str
    observed_at: str
    trust_state: str = PRODUCTION_TRUST_STATE


@dataclass(frozen=True)
class _IssuedReceiptRecord:
    receipt_id: str
    issuer: str
    method: str
    endpoint: str
    task_id: str
    request_context: dict[str, Any]
    status: int
    body_sha256: str
    body_length: int
    content_type: str | None
    contract_ref: str
    received_at: str
    trust_state: str
    lifecycle_id: str | None
    create_response_sha256: str | None
    status_response_sha256: str | None
    transport_id: str


@dataclass(frozen=True)
class _IssuedFinanceReceiptRecord:
    receipt_id: str
    issuer: str
    method: str
    endpoint: str
    report_id: int
    period_start: str
    period_end: str
    request_context: dict[str, Any]
    status: int
    body_sha256: str
    body_length: int
    content_type: str | None
    contract_ref: str
    received_at: str
    trust_state: str
    transport_id: str
    page_count: int | None


@dataclass(frozen=True)
class _LifecycleRecord:
    lifecycle_id: str
    transport_id: str
    trust_state: str
    task_id: str
    period_start: str
    period_end: str
    create_request_path: str
    create_response_sha256: str
    create_status: int
    created_at: str
    status_current: str | None = None
    status_task_id: str | None = None
    status_response_sha256: str | None = None
    status_observed_at: str | None = None
    download_receipt_ids: tuple[str, ...] = ()


# Production-only registries.  Offline test fixtures use a separate explicit
# trust state and never enter these registries or produce provenance.
_TRUSTED_RECEIPTS: dict[str, _IssuedReceiptRecord] = {}
_PRODUCTION_LIFECYCLES: dict[str, _LifecycleRecord] = {}
_FINANCE_RECEIPTS: dict[str, _IssuedFinanceReceiptRecord] = {}
_RECEIPT_REGISTRY_LIMIT = 1024
_LIFECYCLE_REGISTRY_LIMIT = 1024
_FINANCE_RECEIPT_REGISTRY_LIMIT = 1024
_STORAGE_STATUSES = ("new", "processing", "done", "purged", "canceled")


def _terminal_evidence_view(value: Any) -> Any:
    if isinstance(value, StorageResponseReceipt):
        return value.to_evidence_dict()
    to_dict = getattr(value, "to_evidence_dict", None)
    if callable(to_dict):
        try:
            result = to_dict()
        except Exception:
            return {"trust_state": getattr(value, "trust_state", "unverified")}
        return result
    return value


def _safe_storage_task_id(value: Any, error: str = "invalid_storage_task_id") -> str:
    if not isinstance(value, str):
        raise PaidStorageTransportError(error)
    clean = value.strip()
    if not clean or any(marker in clean for marker in ("/", "?", "#")):
        raise PaidStorageTransportError(error)
    return clean


def _lifecycle_public(record: _LifecycleRecord) -> PaidStorageLifecycle:
    return PaidStorageLifecycle(
        lifecycle_id=record.lifecycle_id,
        task_id=record.task_id,
        period_start=record.period_start,
        period_end=record.period_end,
        create_request_path=record.create_request_path,
        create_response_sha256=record.create_response_sha256,
        create_status=record.create_status,
        created_at=record.created_at,
        trust_state=record.trust_state,
    )


class PaidStorageDownloadTransport:
    """Production trusted HTTP/lifecycle boundary for paidStorage.

    Construction exposes only the in-memory token and timeout.  There is no
    caller-controlled client_factory, base_url, HTTP client, URL or receipt
    issuer: the production HTTP client is created internally for the pinned
    Wildberries host, redirects are not followed, and GET endpoints are fixed
    to the pinned create/status/download paths.  Receipts are registered only
    after an observed create -> status done -> download lifecycle and actual
    response bytes.  No token is stored in a receipt, request context or
    evidence view.
    """

    trust_state = PRODUCTION_TRUST_STATE

    def __init__(self, token: str, *, timeout: float = 60.0) -> None:
        if not isinstance(token, str) or not token.strip():
            raise ValueError("empty_paid_storage_token")
        try:
            timeout_value = float(timeout)
        except (TypeError, ValueError) as exc:
            raise ValueError("invalid_paid_storage_timeout") from exc
        if timeout_value <= 0:
            raise ValueError("invalid_paid_storage_timeout")
        self._token = token.strip()
        self._timeout = timeout_value
        self._transport_id = secrets.token_hex(16)

    def _http_get(self, path: str) -> tuple[int, bytes, str | None]:
        """One production GET to the pinned host; never accepts a caller URL."""
        if not isinstance(path, str) or not (
            path.startswith(STORAGE_CREATE_ENDPOINT + "?")
            or (
                path.startswith("/api/v1/paid_storage/tasks/")
                and (path.endswith("/status") or path.endswith("/download"))
            )
        ):
            raise PaidStorageTransportError("paid_storage_endpoint_not_pinned")
        url = STORAGE_API_BASE + path
        headers = {
            "Authorization": self._token,
            "x-readonly-method": "true",
        }
        # httpx.Client is created by controlled production code; redirects are
        # disabled so a 3xx cannot redirect the trusted response to another host.
        with httpx.Client(timeout=self._timeout, follow_redirects=False) as client:
            response = client.get(url, headers=headers)
        status = int(response.status_code)
        content = getattr(response, "content", b"")
        if content is None:
            content = b""
        if not isinstance(content, (bytes, bytearray)):
            raise PaidStorageTransportError("paid_storage_response_content_not_bytes")
        raw_headers = getattr(response, "headers", {}) or {}
        content_type = None
        if hasattr(raw_headers, "get"):
            content_type = raw_headers.get("content-type") or raw_headers.get("Content-Type")
        if 300 <= status < 400:
            raise PaidStorageTransportError(f"paid_storage_redirect_refused:{status}")
        response_url = getattr(response, "url", None)
        if response_url is not None:
            expected = urlsplit(STORAGE_API_BASE)
            actual = urlsplit(str(response_url))
            if actual.scheme != expected.scheme or actual.netloc != expected.netloc:
                raise PaidStorageTransportError("paid_storage_response_url_mismatch")
        return status, bytes(content), content_type

    def _lookup_lifecycle(self, lifecycle_or_id: Any) -> _LifecycleRecord:
        lifecycle_id = (
            lifecycle_or_id.lifecycle_id
            if isinstance(lifecycle_or_id, PaidStorageLifecycle)
            else lifecycle_or_id
        )
        if not isinstance(lifecycle_id, str) or not lifecycle_id:
            raise PaidStorageTransportError("paid_storage_lifecycle_unverified")
        record = _PRODUCTION_LIFECYCLES.get(lifecycle_id)
        if (
            record is None
            or record.transport_id != self._transport_id
            or record.trust_state != PRODUCTION_TRUST_STATE
        ):
            raise PaidStorageTransportError("paid_storage_lifecycle_unverified")
        return record

    def create_task(self, period_start: str, period_end: str) -> PaidStorageLifecycle:
        """GET /api/v1/paid_storage for the exact period; bind taskId to it."""
        if not _valid_storage_period(period_start, period_end):
            raise ValueError("Invalid storage period")
        path = STORAGE_CREATE_ENDPOINT + "?" + urlencode({
            "dateFrom": period_start,
            "dateTo": period_end,
        })
        status, content, _content_type = self._http_get(path)
        if status != 200:
            raise PaidStorageTransportError(f"paid_storage_create_failed:{status}")
        try:
            payload = json.loads(content.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise PaidStorageTransportError("paid_storage_create_invalid_json") from exc
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, dict):
            raise PaidStorageTransportError("paid_storage_create_invalid_payload")
        task_id = _safe_storage_task_id(
            data.get("taskId"), "paid_storage_create_missing_task_id"
        )
        lifecycle_id = secrets.token_hex(16)
        created_at = _utc_now()
        record = _LifecycleRecord(
            lifecycle_id=lifecycle_id,
            transport_id=self._transport_id,
            trust_state=PRODUCTION_TRUST_STATE,
            task_id=task_id,
            period_start=period_start,
            period_end=period_end,
            create_request_path=path,
            create_response_sha256=hashlib.sha256(content).hexdigest(),
            create_status=status,
            created_at=created_at,
        )
        if len(_PRODUCTION_LIFECYCLES) >= _LIFECYCLE_REGISTRY_LIMIT:
            _PRODUCTION_LIFECYCLES.pop(next(iter(_PRODUCTION_LIFECYCLES)))
        _PRODUCTION_LIFECYCLES[lifecycle_id] = record
        return _lifecycle_public(record)

    def get_task_status(self, lifecycle_or_id: Any) -> PaidStorageTaskStatus:
        """GET status for the registered task ID; same task ID must be returned."""
        record = self._lookup_lifecycle(lifecycle_or_id)
        path = STORAGE_STATUS_ENDPOINT.format(taskId=record.task_id)
        status, content, _content_type = self._http_get(path)
        if status != 200:
            raise PaidStorageTransportError(f"paid_storage_status_failed:{status}")
        try:
            payload = json.loads(content.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise PaidStorageTransportError("paid_storage_status_invalid_json") from exc
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, dict):
            raise PaidStorageTransportError("paid_storage_status_invalid_payload")
        if data.get("id") != record.task_id:
            raise PaidStorageTransportError("paid_storage_status_task_mismatch")
        task_status = data.get("status")
        if task_status not in _STORAGE_STATUSES:
            raise PaidStorageTransportError("paid_storage_status_unsupported")
        observed_at = _utc_now()
        digest = hashlib.sha256(content).hexdigest()
        updated = replace(
            record,
            status_current=task_status,
            status_task_id=record.task_id,
            status_response_sha256=digest,
            status_observed_at=observed_at,
        )
        _PRODUCTION_LIFECYCLES[record.lifecycle_id] = updated
        return PaidStorageTaskStatus(
            lifecycle_id=record.lifecycle_id,
            task_id=record.task_id,
            status=task_status,
            status_response_sha256=digest,
            observed_at=observed_at,
            trust_state=PRODUCTION_TRUST_STATE,
        )

    def wait_for_task_done(
        self,
        lifecycle_or_id: Any,
        *,
        max_polls: int = 10,
        poll_interval: float = 0.0,
    ) -> PaidStorageTaskStatus:
        """Bound status polling until the same task is observed done."""
        if type(max_polls) is not int or max_polls < 1:
            raise ValueError("invalid_paid_storage_max_polls")
        last: PaidStorageTaskStatus | None = None
        for attempt in range(max_polls):
            last = self.get_task_status(lifecycle_or_id)
            if last.status == "done":
                return last
            if last.status in ("purged", "canceled"):
                raise PaidStorageTransportError(
                    f"paid_storage_task_not_done:{last.status}"
                )
            if poll_interval and attempt < max_polls - 1:
                time.sleep(max(0.0, float(poll_interval)))
        raise PaidStorageTransportError(
            "paid_storage_task_not_done:"
            + (last.status if last is not None else "unknown")
        )

    def resolve_lifecycle(
        self,
        task_id: str,
        period_start: str,
        period_end: str,
    ) -> PaidStorageLifecycle:
        """Resolve only a lifecycle created by this trusted transport instance."""
        clean_task_id = _safe_storage_task_id(task_id)
        if not _valid_storage_period(period_start, period_end):
            raise ValueError("Invalid storage period")
        matches = [
            record for record in _PRODUCTION_LIFECYCLES.values()
            if record.transport_id == self._transport_id
            and record.task_id == clean_task_id
            and record.period_start == period_start
            and record.period_end == period_end
        ]
        if not matches:
            raise PaidStorageTransportError("paid_storage_lifecycle_not_verified")
        return _lifecycle_public(matches[-1])

    def download_task(self, lifecycle_or_id: Any) -> StorageResponseReceipt:
        """Download for the registered lifecycle task after observed done."""
        record = self._lookup_lifecycle(lifecycle_or_id)
        if (
            record.status_current != "done"
            or record.status_task_id != record.task_id
            or not record.status_response_sha256
        ):
            raise PaidStorageTransportError("paid_storage_lifecycle_not_done")
        path = STORAGE_ENDPOINT.format(taskId=record.task_id)
        status, raw_body, content_type = self._http_get(path)
        if status not in _STORAGE_TERMINAL_STATUSES:
            raise PaidStorageTransportError(f"paid_storage_download_failed:{status}")
        if status == 204 and raw_body:
            raise PaidStorageTransportError("paid_storage_204_body_not_empty")
        receipt_id = secrets.token_hex(16)
        received_at = _utc_now()
        digest = hashlib.sha256(raw_body).hexdigest()
        request_context = {
            "http_method": "GET",
            "endpoint": STORAGE_ENDPOINT,
            "path": path,
            "task_id": record.task_id,
            "period_start": record.period_start,
            "period_end": record.period_end,
            "contract_ref": STORAGE_CONTRACT_REF,
            "lifecycle_id": record.lifecycle_id,
            "create_request_path": record.create_request_path,
            "create_response_sha256": record.create_response_sha256,
            "status_response_sha256": record.status_response_sha256,
        }
        issued = _IssuedReceiptRecord(
            receipt_id=receipt_id,
            issuer="production_http_transport",
            method=STORAGE_METHOD,
            endpoint=STORAGE_ENDPOINT,
            task_id=record.task_id,
            request_context=dict(request_context),
            status=status,
            body_sha256=digest,
            body_length=len(raw_body),
            content_type=content_type,
            contract_ref=STORAGE_CONTRACT_REF,
            received_at=received_at,
            trust_state=PRODUCTION_TRUST_STATE,
            lifecycle_id=record.lifecycle_id,
            create_response_sha256=record.create_response_sha256,
            status_response_sha256=record.status_response_sha256,
            transport_id=self._transport_id,
        )
        if len(_TRUSTED_RECEIPTS) >= _RECEIPT_REGISTRY_LIMIT:
            _TRUSTED_RECEIPTS.pop(next(iter(_TRUSTED_RECEIPTS)))
        _TRUSTED_RECEIPTS[receipt_id] = issued
        _PRODUCTION_LIFECYCLES[record.lifecycle_id] = replace(
            record,
            download_receipt_ids=record.download_receipt_ids + (receipt_id,),
        )
        return StorageResponseReceipt(
            receipt_id=receipt_id,
            issuer=issued.issuer,
            method=issued.method,
            endpoint=issued.endpoint,
            task_id=issued.task_id,
            request_context=dict(issued.request_context),
            status=issued.status,
            body_sha256=issued.body_sha256,
            body_length=issued.body_length,
            content_type=issued.content_type,
            contract_ref=issued.contract_ref,
            received_at=issued.received_at,
            body=raw_body,
            trust_state=issued.trust_state,
            lifecycle_id=issued.lifecycle_id,
            create_response_sha256=issued.create_response_sha256,
            status_response_sha256=issued.status_response_sha256,
        )

    def fetch_download(
        self,
        task_id: str,
        *,
        period_start: str | None = None,
        period_end: str | None = None,
    ) -> StorageResponseReceipt:
        """Reject direct caller-supplied download; lifecycle is mandatory.

        A caller-supplied task ID/period is not trusted provenance.  Production
        callers must use create_task -> wait_for_task_done -> download_task.
        """
        raise PaidStorageTransportError(
            "paid_storage_lifecycle_required:direct_download_is_not_allowed"
        )


def _storage_api_number(value: Any, field_name: str) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, Decimal)):
        raise ValueError(f"storage_api_field_not_number:{field_name}")


def _storage_api_integer(value: Any, field_name: str) -> None:
    if isinstance(value, bool) or type(value) is not int:
        raise ValueError(f"storage_api_field_not_integer:{field_name}")


def _storage_api_uint64(value: Any, field_name: str) -> None:
    """Pinned OpenAPI integer/format uint64: exact int in [0, 2**64-1].

    bool is a Python int subclass and float/string values must not be coerced.
    """
    if isinstance(value, bool) or type(value) is not int:
        raise ValueError(f"storage_api_field_not_integer:{field_name}")
    if value < 0 or value > UINT64_MAX:
        raise ValueError(f"storage_api_field_out_of_uint64_range:{field_name}")


def _storage_api_string(value: Any, field_name: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"storage_api_field_not_string:{field_name}")
    return value


def normalize_paid_storage_row(raw: dict[str, Any]) -> dict[str, Any]:
    """Explicitly normalize one pinned ResponsePaidStorage row.

    Required API fields are validated against the pinned 23-field contract.
    The API provides no currency field and no stable unique row identifier:
    both canonical fields are null and carry explicit provenance metadata; no
    synthetic currency or ID is fabricated.
    """
    if not isinstance(raw, dict):
        raise ValueError("storage_api_row_not_object")
    missing = [name for name in PAID_STORAGE_API_REQUIRED_FIELDS if name not in raw]
    if missing:
        raise ValueError(
            "storage_api_row_missing_required_fields:" + ",".join(missing)
        )
    date_text = _storage_api_string(raw["date"], "date")
    day(date_text)
    warehouse = _storage_api_string(raw["warehouse"], "warehouse")
    if not warehouse.strip():
        raise ValueError("storage_api_field_empty:warehouse")
    for name in (
        "logWarehouseCoef", "warehouseCoef", "warehousePrice", "volume",
        "palletCount", "loyaltyDiscount",
    ):
        _storage_api_number(raw[name], name)
    for name in (
        "officeId", "giId", "nmId", "barcodesCount",
        "palletPlaceCode",
    ):
        _storage_api_integer(raw[name], name)
    _storage_api_uint64(raw["chrtId"], "chrtId")
    for name in (
        "size", "barcode", "subject", "brand", "vendorCode", "calcType",
        "originalDate", "tariffFixDate", "tariffLowerDate",
    ):
        _storage_api_string(raw[name], name)
    price = money(raw["warehousePrice"])
    if price is None:
        raise ValueError("storage_api_field_missing:warehousePrice")
    return {
        "date": date_text,
        "warehouse": warehouse,
        "warehousePrice": str(price),
        "source_row_id": None,
        "currency": None,
        "identity_basis": PAID_STORAGE_IDENTITY_BASIS,
        "currency_basis": STORAGE_CURRENCY_BASIS,
        "currency_field_in_api_contract": False,
        "normalization_basis": PAID_STORAGE_NORMALIZATION_BASIS,
        "api_contract_ref": (
            "sources/wb_openapi_2026-12-15/12-reports.yaml#ResponsePaidStorage"
        ),
        "api_field_provenance": {
            "date": "date",
            "warehouse": "warehouse",
            "warehousePrice": "warehousePrice",
            "source_row_id": None,
            "currency": None,
        },
    }


def normalize_paid_storage_payload(body: bytes) -> list[dict[str, Any]]:
    """Decode API response bytes (Decimal-preserving JSON) and normalize rows."""
    if not isinstance(body, (bytes, bytearray)):
        raise ValueError("storage_api_payload_not_bytes")
    try:
        payload = json.loads(bytes(body).decode("utf-8"), parse_float=Decimal)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("storage_api_payload_invalid_json") from exc
    if not isinstance(payload, list):
        raise ValueError("storage_api_payload_not_array")
    return [normalize_paid_storage_row(row) for row in payload]


# Explicit public alias used by callers/tests.
normalize_paid_storage_response = normalize_paid_storage_payload


def paid_storage_required_api_fields() -> tuple[str, ...]:
    """Exact 23 required fields of pinned ResponsePaidStorage."""
    return PAID_STORAGE_API_REQUIRED_FIELDS


def paid_storage_normalization_map() -> list[dict[str, Any]]:
    """Machine-readable canonical-field provenance map for paidStorage."""
    return [
        {
            "canonical_field": "date",
            "api_source_field": "date",
            "api_schema_type": "string",
            "rule": "Require ISO calendar day; validate with day(); keep exact YYYY-MM-DD",
            "provenance_class": "api_fact",
        },
        {
            "canonical_field": "warehouse",
            "api_source_field": "warehouse",
            "api_schema_type": "string",
            "rule": "Require non-empty string; preserve exact API value",
            "provenance_class": "api_fact",
        },
        {
            "canonical_field": "warehousePrice",
            "api_source_field": "warehousePrice",
            "api_schema_type": "number",
            "rule": "Decode JSON floats as Decimal; reject float input; canonicalize via money() to decimal string",
            "provenance_class": "api_fact",
        },
        {
            "canonical_field": "source_row_id",
            "api_source_field": "<absent from ResponsePaidStorage>",
            "api_schema_type": "not_present",
            "rule": "Set null; identity_basis=not_available_no_documented_stable_row_id; never synthesize from other fields",
            "provenance_class": "absent_api_fact",
        },
        {
            "canonical_field": "currency",
            "api_source_field": "<absent from ResponsePaidStorage>",
            "api_schema_type": "not_present",
            "rule": "Set null; api_currency_fact=null; traversal currency is external assumption RUB (assumed_rub_not_from_api_currency_field); currency_field_in_api_contract=false",
            "provenance_class": "external_assumption_only",
        },
    ]


def _canonical_storage_row(row: dict[str, Any]) -> str:
    return json.dumps(row, sort_keys=True, default=str, separators=(",", ":"))


def _storage_rows_equal(left: Any, right: Any) -> bool:
    left_rows = list(left) if isinstance(left, (list, tuple)) else []
    right_rows = list(right) if isinstance(right, (list, tuple)) else []
    if len(left_rows) != len(right_rows):
        return False
    return all(
        isinstance(a, dict) and isinstance(b, dict)
        and _canonical_storage_row(a) == _canonical_storage_row(b)
        for a, b in zip(left_rows, right_rows)
    )


def _verify_storage_receipt(
    receipt: Any,
    traversal: StorageTraversal,
    *,
    check_rows: bool = True,
) -> tuple[bool, list[str], list[dict[str, Any]]]:
    """Verify transport receipt against registry, actual bytes and request."""
    reasons: list[str] = []
    expected_rows: list[dict[str, Any]] = []
    if type(receipt) is not StorageResponseReceipt:
        return False, ["untrusted_terminal_evidence"], []
    record = _TRUSTED_RECEIPTS.get(receipt.receipt_id)
    if record is None:
        return False, ["untrusted_terminal_evidence"], []
    for attr in (
        "issuer", "method", "endpoint", "task_id", "status", "body_sha256",
        "body_length", "content_type", "contract_ref", "received_at",
        "trust_state", "lifecycle_id", "create_response_sha256",
        "status_response_sha256",
    ):
        if getattr(receipt, attr, None) != getattr(record, attr):
            reasons.append("terminal_receipt_registry_mismatch")
    if receipt.trust_state != PRODUCTION_TRUST_STATE:
        reasons.append("terminal_receipt_not_production_trust")
    if record.issuer != "production_http_transport" or record.trust_state != PRODUCTION_TRUST_STATE:
        reasons.append("terminal_receipt_not_production_trust")
    if receipt.request_context != record.request_context:
        reasons.append("terminal_receipt_registry_mismatch")
    body = receipt.body
    if not isinstance(body, (bytes, bytearray)):
        reasons.append("terminal_receipt_body_invalid")
        body = b""
    else:
        body = bytes(body)
        actual_sha = hashlib.sha256(body).hexdigest()
        if (
            actual_sha != record.body_sha256
            or receipt.body_sha256 != record.body_sha256
            or len(body) != record.body_length
        ):
            reasons.append("terminal_receipt_sha_mismatch")
    if receipt.method != STORAGE_METHOD or receipt.endpoint != STORAGE_ENDPOINT:
        reasons.append("unsupported_storage_method_terminal_contract")
    if receipt.contract_ref != STORAGE_CONTRACT_REF:
        reasons.append("missing_contract_terminal_reference")
    if not isinstance(traversal.task_id, str) or not traversal.task_id.strip():
        reasons.append("missing_storage_task_id")
    if not isinstance(receipt.task_id, str) or receipt.task_id != traversal.task_id:
        reasons.append("terminal_evidence_task_mismatch")
    if receipt.status != traversal.terminal_status:
        reasons.append("terminal_evidence_status_mismatch")
    if receipt.status not in _STORAGE_TERMINAL_STATUSES:
        reasons.append("unsupported_storage_terminal_status")
    context = receipt.request_context
    if not isinstance(context, dict):
        reasons.append("invalid_terminal_request_context")
    else:
        expected_path = (
            STORAGE_ENDPOINT.format(taskId=receipt.task_id)
            if isinstance(receipt.task_id, str) and receipt.task_id
            else None
        )
        if context.get("http_method") != "GET":
            reasons.append("terminal_request_context_mismatch")
        if context.get("endpoint") != STORAGE_ENDPOINT:
            reasons.append("terminal_request_context_mismatch")
        if context.get("path") != expected_path:
            reasons.append("terminal_request_context_mismatch")
        if context.get("task_id") != receipt.task_id:
            reasons.append("terminal_request_context_mismatch")
        if (
            context.get("period_start") != traversal.period_start
            or context.get("period_end") != traversal.period_end
        ):
            reasons.append("terminal_request_context_mismatch")
        if context.get("contract_ref") != STORAGE_CONTRACT_REF:
            reasons.append("terminal_request_context_mismatch")
        if (
            context.get("lifecycle_id") != receipt.lifecycle_id
            or context.get("create_response_sha256") != receipt.create_response_sha256
            or context.get("status_response_sha256") != receipt.status_response_sha256
        ):
            reasons.append("terminal_request_context_mismatch")
    # Lifecycle binding: a receipt is trusted provenance only when it belongs
    # to a create request issued by this trusted transport, its task ID is the
    # created task, its period comes from that create request, and status done
    # was observed for that same task before the download response.
    lifecycle = (
        _PRODUCTION_LIFECYCLES.get(receipt.lifecycle_id)
        if isinstance(receipt.lifecycle_id, str)
        else None
    )
    if (
        lifecycle is None
        or lifecycle.trust_state != PRODUCTION_TRUST_STATE
    ):
        reasons.append("terminal_lifecycle_unverified")
    else:
        if lifecycle.transport_id != record.transport_id:
            reasons.append("terminal_lifecycle_transport_mismatch")
        if lifecycle.task_id != receipt.task_id:
            reasons.append("terminal_lifecycle_task_mismatch")
        if (
            lifecycle.period_start != traversal.period_start
            or lifecycle.period_end != traversal.period_end
            or (
                isinstance(context, dict)
                and (
                    context.get("period_start") != lifecycle.period_start
                    or context.get("period_end") != lifecycle.period_end
                )
            )
        ):
            reasons.append("terminal_lifecycle_period_mismatch")
        if (
            lifecycle.create_response_sha256 != receipt.create_response_sha256
            or not isinstance(context, dict)
            or context.get("create_request_path") != lifecycle.create_request_path
        ):
            reasons.append("terminal_lifecycle_create_mismatch")
        if (
            lifecycle.status_current != "done"
            or lifecycle.status_task_id != receipt.task_id
            or lifecycle.status_response_sha256 != receipt.status_response_sha256
            or not isinstance(context, dict)
            or context.get("status_response_sha256") != lifecycle.status_response_sha256
        ):
            reasons.append("terminal_lifecycle_status_not_done")
        if (
            record.lifecycle_id != lifecycle.lifecycle_id
            or record.transport_id != lifecycle.transport_id
        ):
            reasons.append("terminal_lifecycle_registry_mismatch")
    if receipt.status == 204:
        if body:
            reasons.append("terminal_204_body_not_empty")
        expected_rows = []
    elif receipt.status == 200:
        try:
            expected_rows = normalize_paid_storage_payload(body)
        except ValueError as exc:
            reasons.append(
                "terminal_response_body_invalid:"
                + str(exc).replace(" ", "_")[:120]
            )
            expected_rows = []
    if check_rows and not reasons and not _storage_rows_equal(traversal.rows, expected_rows):
        reasons.append("terminal_response_rows_mismatch")
    return not reasons, list(dict.fromkeys(reasons)), expected_rows


def _issue_finance_receipt(
    *,
    transport_id: str,
    report_id: int,
    period_start: str,
    period_end: str,
    status: int,
    body: bytes,
    content_type: str | None,
    page_count: int | None = None,
    trust_state: str = PRODUCTION_TRUST_STATE,
    issuer: str = "production_http_transport",
    register: bool = True,
) -> FinanceResponseReceipt:
    """Issue a process-registered detailed-report receipt.

    Only the production/offline transport boundary calls this.  A 204 must be
    empty; a 200 body is bound by SHA-256 and length.  The receipt is not a
    completeness proof by itself: the traversal still has to reach the terminal
    204 and match its page history.
    """
    if type(report_id) is not int or report_id <= 0:
        raise ValueError("invalid_finance_report_id")
    if status not in (200, 204):
        raise ValueError("finance_receipt_status_not_200_204")
    if status == 204 and body:
        raise ValueError("finance_receipt_204_body_not_empty")
    if not isinstance(body, (bytes, bytearray)):
        raise ValueError("finance_receipt_body_invalid")
    body_bytes = bytes(body)
    digest = hashlib.sha256(body_bytes).hexdigest()
    receipt_id = secrets.token_hex(16)
    received_at = _utc_now()
    request_context = {
        "http_method": "POST",
        "endpoint": FINANCE_ENDPOINT,
        "report_id": report_id,
        "period_start": period_start,
        "period_end": period_end,
        "contract_ref": FINANCE_CONTRACT_REF,
        "transport_id": transport_id,
    }
    issued = _IssuedFinanceReceiptRecord(
        receipt_id=receipt_id,
        issuer=issuer,
        method=FINANCE_METHOD,
        endpoint=FINANCE_ENDPOINT,
        report_id=report_id,
        period_start=period_start,
        period_end=period_end,
        request_context=dict(request_context),
        status=status,
        body_sha256=digest,
        body_length=len(body_bytes),
        content_type=content_type,
        contract_ref=FINANCE_CONTRACT_REF,
        received_at=received_at,
        trust_state=trust_state,
        transport_id=transport_id,
        page_count=page_count,
    )
    if register:
        if len(_FINANCE_RECEIPTS) >= _FINANCE_RECEIPT_REGISTRY_LIMIT:
            _FINANCE_RECEIPTS.pop(next(iter(_FINANCE_RECEIPTS)))
        _FINANCE_RECEIPTS[receipt_id] = issued
    return FinanceResponseReceipt(
        receipt_id=receipt_id,
        issuer=issued.issuer,
        method=issued.method,
        endpoint=issued.endpoint,
        report_id=issued.report_id,
        period_start=issued.period_start,
        period_end=issued.period_end,
        request_context=dict(issued.request_context),
        status=issued.status,
        body_sha256=issued.body_sha256,
        body_length=issued.body_length,
        content_type=issued.content_type,
        contract_ref=issued.contract_ref,
        received_at=issued.received_at,
        body=body_bytes,
        trust_state=issued.trust_state,
        transport_id=issued.transport_id,
        page_count=issued.page_count,
    )


def _verify_finance_receipt(
    receipt: Any,
    traversal: FinanceTraversal,
    *,
    allow_offline: bool = False,
) -> tuple[bool, list[str]]:
    """Verify a detailed-report terminal receipt against registry/request/bytes."""
    reasons: list[str] = []
    if type(receipt) is not FinanceResponseReceipt:
        return False, ["untrusted_terminal_evidence"]

    if allow_offline:
        if receipt.trust_state != OFFLINE_FIXTURE_TRUST_STATE:
            reasons.append("finance_receipt_not_offline_trust")
    else:
        record = _FINANCE_RECEIPTS.get(receipt.receipt_id)
        if record is None:
            reasons.append("untrusted_terminal_evidence")
        else:
            for attr in (
                "issuer", "method", "endpoint", "report_id", "period_start",
                "period_end", "request_context", "status", "body_sha256",
                "body_length", "content_type", "contract_ref", "received_at",
                "trust_state", "transport_id", "page_count",
            ):
                if getattr(receipt, attr, None) != getattr(record, attr, None):
                    reasons.append("finance_terminal_receipt_registry_mismatch")
        if receipt.trust_state != PRODUCTION_TRUST_STATE:
            reasons.append("finance_terminal_receipt_not_production_trust")
        if (
            record is not None
            and (
                record.issuer != "production_http_transport"
                or record.trust_state != PRODUCTION_TRUST_STATE
            )
        ):
            reasons.append("finance_terminal_receipt_not_production_trust")

    if receipt.status != 204:
        reasons.append("finance_terminal_not_204")
    if receipt.method != FINANCE_METHOD or receipt.endpoint != FINANCE_ENDPOINT:
        reasons.append("unsupported_finance_method_terminal_contract")
    if receipt.contract_ref != FINANCE_CONTRACT_REF:
        reasons.append("missing_finance_contract_reference")
    if type(receipt.report_id) is not int or receipt.report_id != traversal.report_id:
        reasons.append("finance_terminal_report_mismatch")
    if receipt.period_start != traversal.period_start or receipt.period_end != traversal.period_end:
        reasons.append("finance_terminal_period_mismatch")
    if not isinstance(receipt.body, (bytes, bytearray)):
        reasons.append("finance_terminal_body_invalid")
        body = b""
    else:
        body = bytes(receipt.body)
        if body:
            reasons.append("finance_terminal_204_body_not_empty")
        digest = hashlib.sha256(body).hexdigest()
        if digest != receipt.body_sha256:
            reasons.append("finance_terminal_sha_mismatch")
        record = None if allow_offline else _FINANCE_RECEIPTS.get(receipt.receipt_id)
        if record is not None and receipt.body_sha256 != record.body_sha256:
            reasons.append("finance_terminal_registry_sha_mismatch")
        if receipt.body_length != len(body):
            reasons.append("finance_terminal_body_length_mismatch")
    if traversal.terminal_status != 204:
        reasons.append("finance_terminal_status_mismatch")
    if (
        traversal.method != FINANCE_METHOD
        or traversal.endpoint != FINANCE_ENDPOINT
        or traversal.source != FINANCE_METHOD
    ):
        reasons.append("unsupported_finance_traversal_contract")

    context = receipt.request_context
    if not isinstance(context, dict):
        reasons.append("invalid_finance_request_context")
    else:
        if context.get("http_method") != "POST":
            reasons.append("finance_request_context_mismatch")
        if context.get("endpoint") != FINANCE_ENDPOINT:
            reasons.append("finance_request_context_mismatch")
        if context.get("report_id") != receipt.report_id:
            reasons.append("finance_request_context_mismatch")
        if (
            context.get("period_start") != receipt.period_start
            or context.get("period_end") != receipt.period_end
        ):
            reasons.append("finance_request_context_mismatch")
        if context.get("contract_ref") != FINANCE_CONTRACT_REF:
            reasons.append("finance_request_context_mismatch")
        if context.get("transport_id") != receipt.transport_id:
            reasons.append("finance_request_context_mismatch")

    pages = list(traversal.pages)
    if not pages:
        reasons.append("missing_finance_page_history")
    else:
        last = pages[-1]
        if not isinstance(last, dict):
            reasons.append("invalid_finance_page_history")
        else:
            if last.get("status") != 204:
                reasons.append("finance_page_terminal_status_mismatch")
            if last.get("transport_receipt_id") != receipt.receipt_id:
                reasons.append("finance_page_receipt_mismatch")
            if last.get("response_sha256") != receipt.body_sha256:
                reasons.append("finance_page_response_sha_mismatch")
        page_rows = [
            page.get("row_count") for page in pages if isinstance(page, dict)
        ]
        if any(type(value) is not int or value < 0 for value in page_rows):
            reasons.append("invalid_finance_page_row_count")
        elif sum(page_rows) != len(traversal.rows):
            reasons.append("finance_page_row_count_mismatch")
        if not allow_offline:
            for page in pages:
                if not isinstance(page, dict):
                    continue
                page_receipt_id = page.get("transport_receipt_id")
                if not page_receipt_id:
                    reasons.append("missing_finance_page_receipt")
                    continue
                page_record = _FINANCE_RECEIPTS.get(page_receipt_id)
                if page_record is None:
                    reasons.append("page_receipt_not_registered")
                    continue
                if (
                    page_record.report_id != traversal.report_id
                    or page_record.period_start != traversal.period_start
                    or page_record.period_end != traversal.period_end
                    or page_record.method != FINANCE_METHOD
                    or page_record.endpoint != FINANCE_ENDPOINT
                    or page_record.status != page.get("status")
                    or page_record.body_sha256 != page.get("response_sha256")
                    or page_record.transport_id != receipt.transport_id
                ):
                    reasons.append("finance_page_receipt_binding_mismatch")
    return not reasons, list(dict.fromkeys(reasons))


def _validate_storage_rows(rows):
    """Validate row identity, date, warehouse, currency and conflicts.

    Two canonical row shapes are accepted:
    * legacy canonical rows with explicit source_row_id and RUB currency;
    * explicitly normalized pinned API rows (normalization_basis=paid_storage_api_v1)
      whose source_row_id/currency are null because the API contract lacks both.

    A raw API-shaped row passed directly is rejected; it must cross the explicit
    normalization boundary first.  For normalized API rows no stable identity is
    fabricated, so rows are not deduplicated by an invented ID and the caller
    receives a partial observation only.
    """
    rows = list(rows)
    seen = {}
    validated = []
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Unconfirmed storage scope")
        if row.get("normalization_basis") == PAID_STORAGE_NORMALIZATION_BASIS:
            if row.get("source_row_id") is not None:
                raise ValueError("storage_api_normalization_fabricated_identity")
            if row.get("currency") is not None:
                raise ValueError("storage_api_normalization_fabricated_currency")
            if row.get("currency_field_in_api_contract") is not False:
                raise ValueError("storage_api_normalization_currency_contract_mismatch")
            if row.get("identity_basis") != PAID_STORAGE_IDENTITY_BASIS:
                raise ValueError("storage_api_normalization_identity_basis_mismatch")
            provenance = row.get("api_field_provenance")
            if not isinstance(provenance, dict):
                raise ValueError("storage_api_normalization_missing_provenance")
            expected_provenance = {
                "date": "date",
                "warehouse": "warehouse",
                "warehousePrice": "warehousePrice",
                "source_row_id": None,
                "currency": None,
            }
            if provenance != expected_provenance:
                raise ValueError("storage_api_normalization_provenance_mismatch")
            contract_ref = row.get("api_contract_ref")
            if (
                not isinstance(contract_ref, str)
                or "ResponsePaidStorage" not in contract_ref
            ):
                raise ValueError("storage_api_normalization_contract_ref_mismatch")
            if not isinstance(row.get("date"), str) or not row.get("date"):
                raise ValueError("Unconfirmed storage scope")
            day(row["date"])
            warehouse = row.get("warehouse")
            if not isinstance(warehouse, str) or not warehouse.strip():
                raise ValueError("Missing storage warehouse")
            price = money(row.get("warehousePrice"))
            if price is None:
                raise ValueError("Missing storage price")
            validated.append(row)
            continue
        if row.get("currency") != "RUB":
            raise ValueError("Unconfirmed storage scope")
        if not isinstance(row.get("date"), str) or not row.get("date"):
            raise ValueError("Unconfirmed storage scope")
        day(row["date"])
        warehouse = row.get("warehouse")
        if not isinstance(warehouse, str) or not warehouse.strip():
            raise ValueError("Missing storage warehouse")
        identity = row.get("source_row_id")
        if not isinstance(identity, str) or not identity.strip():
            raise ValueError("Missing storage source identity")
        if identity in seen:
            if seen[identity] != row:
                raise ValueError("Conflicting storage row")
            continue
        seen[identity] = row
        validated.append(row)
    prices = [money(row.get("warehousePrice")) for row in validated]
    return validated, prices


def _period_span_days(start: str, end: str) -> int:
    first = date.fromisoformat(day(start))
    last = date.fromisoformat(day(end))
    if first > last:
        raise ValueError("Invalid storage period")
    return (last - first).days + 1


def _valid_storage_period(start: str, end: str) -> bool:
    try:
        span = _period_span_days(start, end)
    except ValueError:
        return False
    return 1 <= span <= 8


def _storage_period_days(start: str, end: str) -> set[str]:
    first = date.fromisoformat(day(start))
    return {
        (first + timedelta(days=offset)).isoformat()
        for offset in range(_period_span_days(start, end))
    }


def _legacy_storage_page_history_reasons(
    traversal: StorageTraversal,
    reasons: list[str],
) -> None:
    """Diagnostic checks for untrusted legacy page/evidence metadata.

    These checks preserve descriptive fail-closed diagnostics for old
    caller-supplied mappings, but they never establish transport provenance.
    """
    evidence = traversal.terminal_evidence
    pages = list(traversal.pages)
    if not pages:
        reasons.append("missing_page_history")
    else:
        previous_cursor = None
        last_sha = None
        for index, page in enumerate(pages):
            if not isinstance(page, dict):
                reasons.append("invalid_page_history")
                break
            if page.get("page_index") != index:
                reasons.append("invalid_page_index")
            if page.get("status") not in _STORAGE_TERMINAL_STATUSES:
                reasons.append("invalid_page_status")
            if index < len(pages) - 1 and page.get("status") == 204:
                reasons.append("premature_terminal_204")
            count = page.get("row_count")
            if type(count) is not int or count < 0:
                reasons.append("invalid_page_row_count")
            page_sha = page.get("response_sha256")
            if not isinstance(page_sha, str) or not _SHA256_RE.fullmatch(page_sha):
                reasons.append("missing_page_response_reference")
            cursor_before = page.get("cursor_before")
            cursor_after = page.get("cursor_after")
            if cursor_before is not None or cursor_after is not None:
                if (
                    type(cursor_before) is not int
                    or type(cursor_after) is not int
                    or cursor_after <= cursor_before
                ):
                    reasons.append("non_advancing_storage_cursor")
                if previous_cursor is not None and isinstance(cursor_before, int) and cursor_before < previous_cursor:
                    reasons.append("non_advancing_storage_cursor")
                previous_cursor = cursor_after if isinstance(cursor_after, int) else previous_cursor
            last_sha = page_sha
        page_rows = [page.get("row_count") for page in pages if isinstance(page, dict)]
        if any(type(value) is not int for value in page_rows) or sum(page_rows) != len(traversal.rows):
            reasons.append("page_row_count_mismatch")
        if pages and isinstance(pages[-1], dict) and pages[-1].get("status") != traversal.terminal_status:
            reasons.append("page_terminal_status_mismatch")
        if isinstance(evidence, dict) and evidence.get("response_sha256") != last_sha:
            reasons.append("terminal_evidence_response_mismatch")


def _receipt_page_history_reasons(
    traversal: StorageTraversal,
    receipt: StorageResponseReceipt,
    expected_rows: list[dict[str, Any]] | None,
    reasons: list[str],
) -> None:
    pages = list(traversal.pages)
    if not pages:
        reasons.append("missing_page_history")
        return
    if len(pages) != 1:
        reasons.append("unexpected_storage_page_history")
    for index, page in enumerate(pages):
        if not isinstance(page, dict):
            reasons.append("invalid_page_history")
            continue
        if page.get("page_index") != index:
            reasons.append("invalid_page_index")
        if page.get("status") not in _STORAGE_TERMINAL_STATUSES:
            reasons.append("invalid_page_status")
        if index < len(pages) - 1 and page.get("status") == 204:
            reasons.append("premature_terminal_204")
        if page.get("status") != receipt.status:
            reasons.append("page_terminal_status_mismatch")
        if page.get("response_sha256") != receipt.body_sha256:
            reasons.append("terminal_evidence_response_mismatch")
        if page.get("transport_receipt_id") != receipt.receipt_id:
            reasons.append("page_history_not_transport_verified")
        if expected_rows is not None and page.get("row_count") != len(expected_rows):
            reasons.append("page_row_count_mismatch")
        count = page.get("row_count")
        if type(count) is not int or count < 0:
            reasons.append("invalid_page_row_count")
    page_rows = [page.get("row_count") for page in pages if isinstance(page, dict)]
    if any(type(value) is not int for value in page_rows) or sum(page_rows) != len(traversal.rows):
        reasons.append("page_row_count_mismatch")


def _storage_terminal_facts(
    traversal: StorageTraversal,
) -> tuple[bool, list[str], bool]:
    """Check endpoint contract, trusted transport provenance and history.

    Terminal proof requires a process-registered
    :class:`StorageResponseReceipt` whose SHA-256 matches actual response bytes
    and whose request context, method, path, task identity and contract match
    the traversal.  Arbitrary mappings/dataclasses remain diagnostic inputs
    only and can never establish ``empty_complete``.
    """
    reasons: list[str] = []
    if not isinstance(traversal, StorageTraversal):
        return False, ["not_a_typed_storage_traversal"], False
    if (
        traversal.method != STORAGE_METHOD
        or traversal.endpoint != STORAGE_ENDPOINT
        or traversal.api_family != STORAGE_FAMILY
    ):
        reasons.append("unsupported_storage_method_terminal_contract")
    if traversal.source != STORAGE_METHOD:
        reasons.append("unconfirmed_storage_source")
    if traversal.currency not in (None, "RUB"):
        reasons.append("unconfirmed_storage_currency")
    if not isinstance(traversal.task_id, str) or not traversal.task_id.strip():
        reasons.append("missing_storage_task_id")
    if traversal.terminal_status not in _STORAGE_TERMINAL_STATUSES:
        reasons.append("unsupported_storage_terminal_status")
    if traversal.terminal_status == 204 and traversal.rows:
        reasons.append("http_204_with_storage_rows")

    evidence = traversal.terminal_evidence
    terminal_provenance_verified = False
    if isinstance(evidence, StorageResponseReceipt):
        ok, receipt_reasons, expected_rows = _verify_storage_receipt(evidence, traversal)
        reasons.extend(receipt_reasons)
        terminal_provenance_verified = bool(ok and not receipt_reasons)
        _receipt_page_history_reasons(
            traversal,
            evidence,
            expected_rows if terminal_provenance_verified else None,
            reasons,
        )
    else:
        # Legacy mapping diagnostics remain descriptive only.  No mapping,
        # hand-built object or caller-supplied SHA can prove HTTP provenance.
        if not isinstance(evidence, dict):
            reasons.append("invalid_terminal_evidence")
        else:
            if evidence.get("status") != traversal.terminal_status:
                reasons.append("terminal_evidence_status_mismatch")
            if evidence.get("documented_terminal") is not True:
                reasons.append("terminal_not_documented")
            ref = evidence.get("contract_ref")
            if (
                not isinstance(ref, str)
                or "12-reports.yaml" not in ref
                or ("paid_storage" not in ref and "PaidStorage" not in ref)
            ):
                reasons.append("missing_contract_terminal_reference")
            if evidence.get("task_status") != "done":
                reasons.append("storage_task_not_done")
            evidence_task = evidence.get("task_id")
            if not isinstance(evidence_task, str) or not evidence_task or evidence_task != traversal.task_id:
                reasons.append("terminal_evidence_task_mismatch")
            evidence_sha = evidence.get("response_sha256")
            if not isinstance(evidence_sha, str) or not _SHA256_RE.fullmatch(evidence_sha):
                reasons.append("missing_terminal_response_reference")
        _legacy_storage_page_history_reasons(traversal, reasons)
        if not traversal.rows:
            reasons.append("untrusted_terminal_evidence")

    cursor_history = traversal.cursor_history
    if cursor_history:
        if (
            any(type(value) is not int for value in cursor_history)
            or any(
                cursor_history[index] <= cursor_history[index - 1]
                for index in range(1, len(cursor_history))
            )
        ):
            reasons.append("non_advancing_storage_cursor")
    return not reasons, list(dict.fromkeys(reasons)), terminal_provenance_verified


def _derive_storage_completeness(
    traversal: StorageTraversal,
) -> tuple[str, str | None, list[dict[str, Any]], list[Decimal | None], bool]:
    """Derive completeness from validated facts, never from caller claims.

    KIR-70-CORRECTIVE-01: the pinned paidStorage download contract documents no
    per-day coverage field, no cursor/pagination proof and no currency field.
    Calendar-day row presence, non-zero rows, one HTTP 200, task status ``done``
    or one warehouse do NOT prove that the report contains every charge for the
    period.  Non-empty validated rows therefore remain ``partial`` until the
    API contract itself provides a documented period-coverage proof; the
    observed row sum is kept separately and is never a complete actual total.

    KIR-70-CORRECTIVE-02: a documented HTTP 204 no-data terminal may be
    ``empty_complete`` only when terminal evidence is a process-registered
    :class:`StorageResponseReceipt` issued by the trusted HTTP transport for
    the actual response bytes, matching method/path/task/period/contract and a
    valid receipt-backed page history.  Everything else fails closed to
    ``partial``/``unavailable``.
    """
    if not isinstance(traversal, StorageTraversal):
        return "unavailable", "not_a_typed_storage_traversal", [], [], False
    try:
        period_days = _storage_period_days(traversal.period_start, traversal.period_end)
    except ValueError:
        return "unavailable", "invalid_storage_period", [], [], False
    _, reasons, terminal_provenance_verified = _storage_terminal_facts(traversal)
    try:
        validated_rows, prices = _validate_storage_rows(traversal.rows)
    except ValueError as exc:
        state = "partial" if traversal.rows else "unavailable"
        return state, str(exc).lower().replace(" ", "_"), [], [], False
    if traversal.row_count != len(traversal.rows):
        reasons.append("row_count_mismatch")
    outside = [
        row for row in validated_rows
        if not (traversal.period_start <= row["date"] <= traversal.period_end)
    ]
    if outside:
        reasons.append("storage_row_outside_requested_period")
    capabilities = storage_contract_capabilities()
    coverage_proof_documented = bool(
        capabilities["documented_period_coverage_evidence"]
    )
    observed_dates = {row["date"] for row in validated_rows}
    normalized_rows = [
        row for row in validated_rows
        if row.get("normalization_basis") == PAID_STORAGE_NORMALIZATION_BASIS
    ]
    if normalized_rows:
        reasons.append("storage_api_contract_lacks_stable_row_identity")
        reasons.append("storage_currency_is_external_assumption_not_api_fact")
    if traversal.rows:
        if traversal.terminal_status == 204:
            reasons.append("http_204_with_storage_rows")
        if not outside:
            missing = sorted(period_days - observed_dates)
            if missing:
                # Diagnostic only: a missing calendar day cannot prove absence
                # of charges, and a present day cannot prove complete coverage.
                reasons.append(f"missing_storage_dates:{len(missing)}")
        if not coverage_proof_documented:
            reasons.append("storage_api_contract_lacks_period_coverage_evidence")
        if reasons:
            return (
                "partial",
                ",".join(dict.fromkeys(reasons)),
                validated_rows,
                prices,
                terminal_provenance_verified,
            )
        return (
            "complete",
            None,
            validated_rows,
            prices,
            terminal_provenance_verified,
        )

    if traversal.terminal_status == 204:
        if reasons:
            return (
                "unavailable",
                ",".join(dict.fromkeys(reasons)),
                validated_rows,
                prices,
                terminal_provenance_verified,
            )
        return (
            "empty_complete",
            None,
            validated_rows,
            prices,
            terminal_provenance_verified,
        )
    reasons.append("empty_without_documented_no_data_terminal")
    return (
        "unavailable",
        ",".join(dict.fromkeys(reasons)),
        validated_rows,
        prices,
        terminal_provenance_verified,
    )


def storage_validation(traversal: StorageTraversal) -> dict[str, Any]:
    """Return the derived storage completeness facts without trusting flags."""
    (
        state,
        reason,
        validated_rows,
        prices,
        terminal_provenance_verified,
    ) = _derive_storage_completeness(traversal)
    total = None
    observed_sum = None
    if prices and all(price is not None for price in prices):
        observed_sum = sum((price for price in prices if price is not None), Decimal(0))
    if state in ("complete", "empty_complete"):
        total = Decimal("0") if not prices else observed_sum
    # Preserve the explicit service-layer fail-closed reason when the derived
    # state is already unavailable; this never changes completeness or total.
    if (
        state == "unavailable"
        and isinstance(traversal.completeness_reason, str)
        and traversal.completeness_reason.startswith("paid_storage_fetch_failed:")
    ):
        reason = traversal.completeness_reason
    capabilities = storage_contract_capabilities()
    kind = (
        "empty" if state == "empty_complete"
        else "actual" if state == "complete"
        else "partial" if validated_rows
        else "unavailable"
    )
    normalized_rows = [
        row for row in validated_rows
        if row.get("normalization_basis") == PAID_STORAGE_NORMALIZATION_BASIS
    ]
    if normalized_rows:
        api_currency_fact = None
        row_identity_basis = PAID_STORAGE_IDENTITY_BASIS
        row_identity_available: bool | None = False
        normalization_basis = PAID_STORAGE_NORMALIZATION_BASIS
    elif validated_rows:
        api_currency_fact = "RUB"
        row_identity_basis = "documented_source_row_id"
        row_identity_available = True
        normalization_basis = "legacy_canonical_rows"
    else:
        api_currency_fact = None
        row_identity_basis = "not_applicable_no_rows"
        row_identity_available = None
        normalization_basis = "none"
    terminal_sha = (
        traversal.terminal_evidence.body_sha256
        if (
            terminal_provenance_verified
            and isinstance(traversal.terminal_evidence, StorageResponseReceipt)
            and traversal.terminal_evidence.trust_state == PRODUCTION_TRUST_STATE
        )
        else None
    )
    return {
        "completeness_state": state,
        "completeness_reason": reason,
        "row_count": len(validated_rows),
        "prices": prices,
        "storage_total": total,
        "observed_storage_sum": observed_sum,
        "observed_sum_complete": state in ("complete", "empty_complete"),
        "result_kind": kind,
        "traversal_complete": state in ("complete", "empty_complete"),
        "terminal_transport_provenance_verified": terminal_provenance_verified,
        "terminal_response_sha256": terminal_sha,
        "currency": getattr(traversal, "currency", None),
        "api_currency_fact": api_currency_fact,
        "currency_basis": getattr(traversal, "currency_basis", STORAGE_CURRENCY_BASIS),
        "currency_field_in_api_contract": False,
        "row_identity_basis": row_identity_basis,
        "row_identity_available": row_identity_available,
        "normalization_basis": normalization_basis,
        "contract_period_coverage_evidence_documented": bool(
            capabilities["documented_period_coverage_evidence"]
        ),
        "contract_limitation": (
            STORAGE_CONTRACT_LIMITATION
            if state in ("partial", "unavailable")
            else None
        ),
    }


def build_storage_traversal(
    rows,
    *,
    period_start: str,
    period_end: str,
    terminal_evidence: Any,
    complete: bool | None = None,
    terminal_status: int | None = None,
    currency: str = "RUB",
    source: str = STORAGE_METHOD,
    api_family: str = STORAGE_FAMILY,
    method: str = STORAGE_METHOD,
    endpoint: str = STORAGE_ENDPOINT,
    warehouse_identity: str | None = None,
    task_id: str | None = None,
    document_sha256: str | None = None,
    pages: list[dict[str, Any]] | tuple[dict[str, Any], ...] = (),
    cursor_history: tuple[int, ...] | list[int] = (),
    pagination_model: str = "single_report_task_no_cursor",
    retrieved_at: str | None = None,
    evidence_refs: tuple[str, ...] = (),
    row_count: int | None = None,
) -> StorageTraversal:
    """Build a typed storage traversal; completeness is derived, not asserted.

    ``complete`` is retained for call-site compatibility.  ``True`` is ignored
    as proof; ``False`` explicitly forces a partial/unavailable classification.
    Facts checked are: pinned method contract, requested period, task lifecycle,
    structured terminal response reference, page/cursor history, row
    identity/date/warehouse/currency validity.  Non-empty paidStorage rows are
    classified ``partial`` because the pinned contract exposes no period-coverage
    proof; observed sums are never promoted to a complete actual total.
    """
    if not _valid_storage_period(period_start, period_end):
        raise ValueError("Invalid storage period")
    rows_tuple = tuple(rows)
    # Malformed rows, conflicting identities and invalid dates/currency/warehouse
    # remain hard errors for callers rather than silently becoming "complete".
    _validate_storage_rows(rows_tuple)
    count = len(rows_tuple) if row_count is None else row_count
    traversal = StorageTraversal(
        period_start=period_start,
        period_end=period_end,
        rows=rows_tuple,
        pages=tuple(pages),
        cursor_history=tuple(cursor_history),
        pagination_model=pagination_model,
        terminal_status=terminal_status,
        terminal_evidence=terminal_evidence,
        currency=currency,
        source=source,
        api_family=api_family,
        method=method,
        endpoint=endpoint,
        warehouse_identity=warehouse_identity,
        task_id=task_id,
        document_sha256=document_sha256,
        retrieved_at=retrieved_at or _utc_now(),
        evidence_refs=tuple(evidence_refs),
        completeness_state="unavailable",
        completeness_reason="pending_validation",
        result_kind="unavailable",
        traversal_complete=False,
        row_count=count,
    )
    state, reason, _, _, _ = _derive_storage_completeness(traversal)
    if complete is False and state in ("complete", "empty_complete"):
        state = "partial" if rows_tuple else "unavailable"
        reason = "caller_marked_incomplete"
    kind = (
        "empty" if state == "empty_complete"
        else "actual" if state == "complete"
        else "partial" if state == "partial"
        else "unavailable"
    )
    traversal.completeness_state = state
    traversal.completeness_reason = reason
    traversal.result_kind = kind
    traversal.traversal_complete = state in ("complete", "empty_complete")
    traversal.row_count = count
    return traversal


def build_storage_traversal_from_receipt(
    receipt: Any,
    *,
    period_start: str,
    period_end: str,
    evidence_refs: tuple[str, ...] = (),
) -> StorageTraversal:
    """Production boundary: actual transport receipt -> normalized traversal.

    Only a registered :class:`StorageResponseReceipt` issued by
    :class:`PaidStorageDownloadTransport` yields response rows/pages.  The
    response bytes are parsed and explicitly normalized; raw API rows never
    bypass normalization.  A forged/mismatched receipt fails closed to an
    ``unavailable`` or ``partial`` typed traversal.
    """
    if not _valid_storage_period(period_start, period_end):
        raise ValueError("Invalid storage period")
    # Explicit offline/test fixture trust state: may exercise normalization and
    # downstream partial observations, but is NEVER production provenance and
    # can never produce empty_complete or storage_total=0 for a synthetic 204.
    if getattr(receipt, "trust_state", None) == OFFLINE_FIXTURE_TRUST_STATE:
        status = getattr(receipt, "status", None)
        body = getattr(receipt, "body", None)
        task_id = getattr(receipt, "task_id", None)
        fixture_period_ok = (
            getattr(receipt, "period_start", period_start) == period_start
            and getattr(receipt, "period_end", period_end) == period_end
        )
        if (
            status in _STORAGE_TERMINAL_STATUSES
            and isinstance(body, (bytes, bytearray))
            and isinstance(task_id, str)
            and task_id.strip()
            and fixture_period_ok
            and not (status == 204 and body)
        ):
            raw_body = bytes(body)
            try:
                rows = (
                    []
                    if status == 204
                    else normalize_paid_storage_payload(raw_body)
                )
            except ValueError:
                rows = None
            if rows is not None:
                digest = hashlib.sha256(raw_body).hexdigest()
                pages = [{
                    "page_index": 0,
                    "status": status,
                    "row_count": len(rows),
                    "response_sha256": digest,
                    "transport_receipt_id": getattr(receipt, "receipt_id", None),
                }]
                return build_storage_traversal(
                    rows,
                    period_start=period_start,
                    period_end=period_end,
                    terminal_evidence=receipt,
                    complete=None,
                    terminal_status=status,
                    task_id=task_id.strip(),
                    document_sha256=digest,
                    pages=pages,
                    retrieved_at=getattr(receipt, "received_at", None) or _utc_now(),
                    evidence_refs=evidence_refs,
                )
        return build_storage_traversal(
            [],
            period_start=period_start,
            period_end=period_end,
            terminal_evidence=receipt,
            complete=None,
            terminal_status=(
                status if status in _STORAGE_TERMINAL_STATUSES else None
            ),
            task_id=task_id if isinstance(task_id, str) else None,
            pages=(),
            evidence_refs=evidence_refs,
        )
    probe = StorageTraversal(
        period_start=period_start,
        period_end=period_end,
        terminal_status=(
            getattr(receipt, "status", None)
            if isinstance(getattr(receipt, "status", None), int)
            else None
        ),
        task_id=(
            getattr(receipt, "task_id", None)
            if isinstance(getattr(receipt, "task_id", None), str)
            else None
        ),
        terminal_evidence=receipt,
        currency="RUB",
        api_currency_fact=None,
        currency_basis=STORAGE_CURRENCY_BASIS,
        currency_field_in_api_contract=False,
    )
    ok, _reasons, expected_rows = _verify_storage_receipt(
        receipt, probe, check_rows=False
    )
    if ok and isinstance(receipt, StorageResponseReceipt):
        rows = expected_rows
        pages = [{
            "page_index": 0,
            "status": receipt.status,
            "row_count": len(rows),
            "response_sha256": receipt.body_sha256,
            "transport_receipt_id": receipt.receipt_id,
        }]
        return build_storage_traversal(
            rows,
            period_start=period_start,
            period_end=period_end,
            terminal_evidence=receipt,
            complete=None,
            terminal_status=receipt.status,
            task_id=receipt.task_id,
            document_sha256=receipt.body_sha256,
            pages=pages,
            retrieved_at=receipt.received_at,
            evidence_refs=evidence_refs,
        )
    return build_storage_traversal(
        [],
        period_start=period_start,
        period_end=period_end,
        terminal_evidence=receipt,
        complete=None,
        terminal_status=probe.terminal_status,
        task_id=probe.task_id,
        pages=(),
        evidence_refs=evidence_refs,
    )


def unavailable_storage_traversal(
    reason: str,
    *,
    period_start: str,
    period_end: str,
    evidence_refs: tuple[str, ...] = (),
) -> StorageTraversal:
    """Typed fail-closed storage result when transport/period fails."""
    return StorageTraversal(
        period_start=period_start,
        period_end=period_end,
        rows=(),
        pages=(),
        cursor_history=(),
        terminal_status=None,
        terminal_evidence=None,
        currency="RUB",
        api_currency_fact=None,
        currency_basis=STORAGE_CURRENCY_BASIS,
        currency_field_in_api_contract=False,
        source=STORAGE_METHOD,
        api_family=STORAGE_FAMILY,
        method=STORAGE_METHOD,
        endpoint=STORAGE_ENDPOINT,
        task_id=None,
        document_sha256=None,
        evidence_refs=tuple(evidence_refs),
        completeness_state="unavailable",
        completeness_reason=reason,
        result_kind="unavailable",
        traversal_complete=False,
        row_count=0,
    )


def storage_view(rows, **kwargs) -> StorageTraversal:
    """Compatibility alias: build a typed paid-storage traversal."""
    return build_storage_traversal(rows, **kwargs)


# Short alias used by some service callers.
storage_traversal = build_storage_traversal


def storage_total(rows=None, *, completeness=None, traversal=None, complete=None):
    """Sum storage rows only with a validated typed storage traversal.

    Raw rows (including a single observed row), caller-supplied ``complete=True``,
    truthy terminal strings and arbitrary dict metadata never establish
    completeness.  Only :class:`StorageTraversal` validated against its own
    facts can produce a total; otherwise ``None`` is returned.  Exact duplicate
    rows are idempotent and conflicting identities/currency/date/warehouse raise
    ``ValueError``.
    """
    if traversal is not None and not isinstance(traversal, StorageTraversal):
        # Arbitrary dict/boolean metadata is never completeness proof.
        return None
    if isinstance(rows, StorageTraversal):
        if traversal is not None and traversal is not rows:
            raise ValueError("Conflicting storage traversals")
        traversal = rows
        rows = traversal.rows
    elif traversal is not None:
        if rows is None:
            rows = traversal.rows
        elif not isinstance(rows, StorageTraversal):
            # rows was supplied alongside a typed traversal; compare below.
            pass
    if traversal is None and isinstance(completeness, StorageTraversal):
        traversal = completeness
        if rows is None:
            rows = traversal.rows
    raw_rows = list(rows) if rows is not None else []
    _validate_storage_rows(raw_rows)
    if traversal is None:
        return None
    if list(traversal.rows) != raw_rows:
        raise ValueError("Storage traversal rows mismatch")
    state, _reason, _derived_rows, derived_prices, _ = _derive_storage_completeness(traversal)
    if state not in ("complete", "empty_complete"):
        return None
    if not derived_prices:
        return Decimal("0")
    if any(price is None for price in derived_prices):
        return None
    return sum((price for price in derived_prices if price is not None), Decimal(0))


def _storage_observed_view(traversal: StorageTraversal) -> dict[str, Any] | None:
    """Bounded observed storage facts, never a proven complete actual total."""
    if not isinstance(traversal, StorageTraversal):
        return None
    facts = storage_validation(traversal)
    state = facts["completeness_state"]
    if state in ("complete", "empty_complete"):
        amount_status = "complete_actual_total"
    elif state == "partial":
        amount_status = "partial_observed_not_complete_actual_total"
    else:
        amount_status = "unavailable_not_actual_total"
    return {
        "amount": facts["observed_storage_sum"],
        "amount_status": amount_status,
        "is_complete_actual_total": state in ("complete", "empty_complete"),
        "terminal_transport_provenance_verified": facts[
            "terminal_transport_provenance_verified"
        ],
        "api_currency_fact": facts["api_currency_fact"],
        "row_identity_available": facts["row_identity_available"],
        "row_identity_basis": facts["row_identity_basis"],
        "normalization_basis": facts["normalization_basis"],
        "currency": traversal.currency,
        "currency_basis": traversal.currency_basis,
        "currency_field_in_api_contract": traversal.currency_field_in_api_contract,
        "period": traversal.period,
        "period_start": traversal.period_start,
        "period_end": traversal.period_end,
        "row_count": facts["row_count"],
        "completeness_state": state,
        "completeness_reason": facts["completeness_reason"],
        "source": traversal.source,
        "method": traversal.method,
        "endpoint": traversal.endpoint,
        "task_id": traversal.task_id,
        "document_sha256": traversal.document_sha256,
        "pages": list(traversal.pages),
        "cursor_history": list(traversal.cursor_history),
        "retrieved_at": traversal.retrieved_at,
        "evidence_refs": list(traversal.evidence_refs),
        "contract_limitation": facts["contract_limitation"],
    }


def inspect_documents(payload):
    """In-memory ZIP inventory. No names or document bodies in the result."""
    remaining = 16 * 1024 * 1024
    counts = {}

    def visit(blob, level):
        nonlocal remaining
        if level > 2 or len(blob) > 16 * 1024 * 1024:
            raise ValueError("Archive limit")
        with zipfile.ZipFile(io.BytesIO(blob)) as archive:
            members = archive.infolist()
            if not 1 <= len(members) <= 64 or len(set(archive.namelist())) != len(members):
                raise ValueError("Invalid document list")
            for item in members:
                path = PurePosixPath(item.filename)
                ext = path.suffix.lower()
                if (path.is_absolute() or ".." in path.parts or ":" in item.filename
                        or "\\" in item.filename or item.flag_bits & 1
                        or item.file_size > remaining or ext not in (".pdf", ".sig", ".zip")):
                    raise ValueError("Unsupported archive member")
                remaining -= item.file_size
                body = archive.read(item)
                if not body or (ext == ".pdf" and not body.startswith(b"%PDF-")):
                    raise ValueError("Invalid document")
                counts[ext] = counts.get(ext, 0) + 1
                if ext == ".zip":
                    visit(body, level + 1)
    visit(payload, 0)
    return counts


def _unpack_page_response(raw):
    """Accept legacy (status, rows), extended (status, rows, meta) or dict."""
    if isinstance(raw, dict) and "status" in raw:
        return raw.get("status"), raw.get("rows", raw.get("page")), raw.get("meta") or {}
    if isinstance(raw, (tuple, list)) and len(raw) >= 2:
        meta = raw[2] if len(raw) > 2 and isinstance(raw[2], dict) else {}
        return raw[0], raw[1], meta
    raise ValueError("Invalid traversal response")
def traverse_finance_report(
    fetch_page,
    report_id,
    start,
    end,
    *,
    max_pages=100,
    evidence_refs=(),
):
    """Return a typed FinanceTraversal for every outcome (never silent).

    The official ``postV1SalesReportsDetailedReportId`` contract says to
    repeat requests from ``rrdId=0`` until HTTP 204.  A 200 empty list,
    cursor conflict, non-200 response, timeout or exhausted page budget is
    therefore not complete.
    """
    if type(report_id) is not int or report_id <= 0 or day(start) > day(end):
        raise ValueError("Invalid scope")
    if type(max_pages) is not int or max_pages <= 0:
        raise ValueError("Invalid page budget")
    cursor = 0
    rows = []
    seen_rows = {}
    page_history = []
    cursor_history = [0]
    retrieved_at = _utc_now()

    def build_result(
        *,
        state: str,
        reason: str | None,
        kind: str,
        complete: bool,
        terminal_status: int | None = None,
        terminal_evidence: dict[str, Any] | None = None,
        currency: str | None = None,
    ) -> FinanceTraversal:
        report_data = None
        try:
            report_data = statement(rows, complete=complete)
        except ValueError:
            report_data = None
        return FinanceTraversal(
            report_id=report_id,
            period_start=start,
            period_end=end,
            rows=tuple(rows),
            pages=tuple(page_history),
            cursor_history=tuple(cursor_history),
            terminal_status=terminal_status,
            terminal_evidence=terminal_evidence,
            completeness_state=state,
            completeness_reason=reason,
            currency=currency if currency is not None else (
                report_data["currency"] if report_data is not None else None
            ),
            source=FINANCE_METHOD,
            api_family=FINANCE_FAMILY,
            method=FINANCE_METHOD,
            endpoint=FINANCE_ENDPOINT,
            retrieved_at=retrieved_at,
            evidence_refs=tuple(evidence_refs),
            result_kind=kind,
            row_count=len(rows),
            traversal_complete=complete,
            by_operation=(report_data["by_operation"] if report_data is not None else {}),
        )

    try:
        for page_index in range(max_pages):
            status, page, meta = _unpack_page_response(fetch_page(report_id, cursor))
            cursor_before = cursor
            if status == 204 and not page:
                evidence = {
                    "status": 204,
                    "documented_terminal": True,
                    "contract_ref": "13-finances.yaml#FinancialReportsDetailedReportIdReq.rrdId: repeat until 204",
                    "reason": "http_204_no_data",
                    "cursor_before": cursor_before,
                    "page_index": page_index,
                    "response_sha256": meta.get("response_sha256"),
                }
                page_history.append({
                    "page_index": page_index,
                    "cursor_before": cursor_before,
                    "cursor_after": cursor_before,
                    "status": 204,
                    "row_count": 0,
                    "response_sha256": meta.get("response_sha256"),
                    "retrieved_at": _utc_now(),
                })
                try:
                    statement(rows, complete=True)
                except ValueError as exc:
                    return build_result(
                        state="failed",
                        reason=f"row_validation_failed:{type(exc).__name__}",
                        kind="failed",
                        complete=False,
                        terminal_status=204,
                        terminal_evidence=evidence,
                    )
                state = "empty_complete" if not rows else "complete"
                return build_result(
                    state=state,
                    reason=None,
                    kind="empty" if not rows else "actual",
                    complete=True,
                    terminal_status=204,
                    terminal_evidence=evidence,
                )
            if status == 204 or status != 200 or not isinstance(page, list):
                reason = (
                    "http_204_with_payload" if status == 204
                    else "http_200_empty_not_documented_terminal" if status == 200
                    else f"http_status_{status}"
                )
                return build_result(
                    state="failed",
                    reason=reason,
                    kind="failed",
                    complete=False,
                    terminal_status=status if isinstance(status, int) else None,
                )
            if not page:
                # 200 with an empty list is not the documented terminal 204.
                return build_result(
                    state="partial",
                    reason="http_200_empty_not_documented_terminal",
                    kind="partial",
                    complete=False,
                    terminal_status=200,
                )
            before = cursor
            for row in page:
                if not isinstance(row, dict) or (
                    row.get("reportId"), row.get("dateFrom"), row.get("dateTo")
                ) != (report_id, start, end):
                    raise ValueError("Foreign report")
                key = row.get("rrdId")
                if type(key) is not int or key <= 0:
                    raise ValueError("Non-advancing WB row")
                if key in seen_rows:
                    if seen_rows[key] != row:
                        raise ValueError("Conflicting WB duplicate row")
                    continue
                if key < cursor:
                    raise ValueError("Non-advancing WB row")
                seen_rows[key] = row
                cursor = key
                rows.append(row)
            page_history.append({
                "page_index": page_index,
                "cursor_before": cursor_before,
                "cursor_after": cursor,
                "status": 200,
                "row_count": len(page),
                "response_sha256": meta.get("response_sha256"),
                "retrieved_at": _utc_now(),
            })
            if cursor == before:
                raise ValueError("Non-advancing WB page")
            cursor_history.append(cursor)
        return build_result(
            state="partial",
            reason="page_budget_exhausted_without_terminal_204",
            kind="partial",
            complete=False,
            terminal_status=200,
        )
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        return build_result(
            state="failed",
            reason=f"traversal_contract_error:{type(exc).__name__}",
            kind="failed",
            complete=False,
            terminal_status=200 if page_history else None,
        )
    except Exception as exc:  # fetch timeout/connection failure: preserve partial rows
        return build_result(
            state="unavailable",
            reason=f"fetch_error:{type(exc).__name__}",
            kind="unavailable",
            complete=False,
        )


def traverse_finance_report_receipted(
    fetch_page_receipt,
    report_id,
    start,
    end,
    *,
    max_pages=100,
    evidence_refs=(),
    allow_offline=False,
):
    """Traverse a detailed report through a receipt-issuing transport.

    Unlike :func:`traverse_finance_report`, every page must carry a
    :class:`FinanceResponseReceipt`; the terminal 204 receipt must be registered
    in the production registry (or explicitly offline when ``allow_offline``)
    and must match the traversal page history, report, period and SHA-256.  A
    missing/forged receipt fails closed and never returns ``complete``.
    """
    if type(report_id) is not int or report_id <= 0 or day(start) > day(end):
        raise ValueError("Invalid scope")
    if type(max_pages) is not int or max_pages <= 0:
        raise ValueError("Invalid page budget")
    cursor = 0
    rows = []
    seen_rows = {}
    page_history = []
    cursor_history = [0]
    retrieved_at = _utc_now()

    def build_result(
        *,
        state: str,
        reason: str | None,
        kind: str,
        complete: bool,
        terminal_status: int | None = None,
        terminal_evidence: Any = None,
        currency: str | None = None,
    ) -> FinanceTraversal:
        report_data = None
        try:
            report_data = statement(rows, complete=complete)
        except ValueError:
            report_data = None
        return FinanceTraversal(
            report_id=report_id,
            period_start=start,
            period_end=end,
            rows=tuple(rows),
            pages=tuple(page_history),
            cursor_history=tuple(cursor_history),
            terminal_status=terminal_status,
            terminal_evidence=terminal_evidence,
            completeness_state=state,
            completeness_reason=reason,
            currency=currency if currency is not None else (
                report_data["currency"] if report_data is not None else None
            ),
            source=FINANCE_METHOD,
            api_family=FINANCE_FAMILY,
            method=FINANCE_METHOD,
            endpoint=FINANCE_ENDPOINT,
            retrieved_at=retrieved_at,
            evidence_refs=tuple(evidence_refs),
            result_kind=kind,
            row_count=len(rows),
            traversal_complete=complete,
            by_operation=(report_data["by_operation"] if report_data is not None else {}),
        )

    try:
        for page_index in range(max_pages):
            raw = fetch_page_receipt(report_id, cursor)
            if isinstance(raw, dict) and "status" in raw:
                status = raw.get("status")
                page = raw.get("rows", raw.get("page"))
                meta = raw.get("meta") or {}
                receipt = raw.get("receipt")
            elif isinstance(raw, (tuple, list)) and len(raw) >= 4:
                status, page, meta, receipt = raw[0], raw[1], raw[2] or {}, raw[3]
            else:
                return build_result(
                    state="failed",
                    reason="untrusted_transport_response",
                    kind="failed",
                    complete=False,
                )
            cursor_before = cursor
            if status == 204 and not page:
                if not isinstance(receipt, FinanceResponseReceipt):
                    return build_result(
                        state="failed",
                        reason="untrusted_terminal_evidence",
                        kind="failed",
                        complete=False,
                        terminal_status=204,
                        terminal_evidence=receipt,
                    )
                page_history.append({
                    "page_index": page_index,
                    "cursor_before": cursor_before,
                    "cursor_after": cursor_before,
                    "status": 204,
                    "row_count": 0,
                    "response_sha256": receipt.body_sha256,
                    "transport_receipt_id": receipt.receipt_id,
                    "retrieved_at": _utc_now(),
                })
                result = build_result(
                    state="empty_complete" if not rows else "complete",
                    reason=None,
                    kind="empty" if not rows else "actual",
                    complete=True,
                    terminal_status=204,
                    terminal_evidence=receipt,
                )
                ok, receipt_reasons = _verify_finance_receipt(
                    receipt, result, allow_offline=allow_offline
                )
                if not ok:
                    return build_result(
                        state="partial" if rows else "unavailable",
                        reason="untrusted_terminal_evidence:" + ",".join(receipt_reasons),
                        kind="partial" if rows else "unavailable",
                        complete=False,
                        terminal_status=204,
                        terminal_evidence=receipt,
                    )
                return result
            if status == 204 or status != 200 or not isinstance(page, list):
                reason = (
                    "http_204_with_payload" if status == 204
                    else "http_200_empty_not_documented_terminal" if status == 200
                    else f"http_status_{status}"
                )
                return build_result(
                    state="failed",
                    reason=reason,
                    kind="failed",
                    complete=False,
                    terminal_status=status if isinstance(status, int) else None,
                )
            if not page:
                return build_result(
                    state="partial",
                    reason="http_200_empty_not_documented_terminal",
                    kind="partial",
                    complete=False,
                    terminal_status=200,
                )
            if not isinstance(receipt, FinanceResponseReceipt) or receipt.status != 200:
                return build_result(
                    state="failed",
                    reason="untransported_page_receipt",
                    kind="failed",
                    complete=False,
                    terminal_status=200,
                )
            if receipt.body_sha256 != meta.get("response_sha256"):
                return build_result(
                    state="failed",
                    reason="page_receipt_sha_mismatch",
                    kind="failed",
                    complete=False,
                    terminal_status=200,
                )
            before = cursor
            for row in page:
                if not isinstance(row, dict) or (
                    row.get("reportId"), row.get("dateFrom"), row.get("dateTo")
                ) != (report_id, start, end):
                    raise ValueError("Foreign report")
                key = row.get("rrdId")
                if type(key) is not int or key <= 0:
                    raise ValueError("Non-advancing WB row")
                if key in seen_rows:
                    if seen_rows[key] != row:
                        raise ValueError("Conflicting WB duplicate row")
                    continue
                if key < cursor:
                    raise ValueError("Non-advancing WB row")
                seen_rows[key] = row
                cursor = key
                rows.append(row)
            page_history.append({
                "page_index": page_index,
                "cursor_before": cursor_before,
                "cursor_after": cursor,
                "status": 200,
                "row_count": len(page),
                "response_sha256": receipt.body_sha256,
                "transport_receipt_id": receipt.receipt_id,
                "retrieved_at": _utc_now(),
            })
            if cursor == before:
                raise ValueError("Non-advancing WB page")
            cursor_history.append(cursor)
        return build_result(
            state="partial",
            reason="page_budget_exhausted_without_terminal_204",
            kind="partial",
            complete=False,
            terminal_status=200,
        )
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        return build_result(
            state="failed",
            reason=f"traversal_contract_error:{type(exc).__name__}",
            kind="failed",
            complete=False,
            terminal_status=200 if page_history else None,
        )
    except Exception as exc:  # fetch timeout/connection failure: preserve partial rows
        return build_result(
            state="unavailable",
            reason=f"fetch_error:{type(exc).__name__}",
            kind="unavailable",
            complete=False,
        )


def finance_view(fetch_page, report_id, start, end, *, max_pages=100,
                 evidence_refs=(), allow_incomplete=False):
    """Seller-bound detailed-report reader. Caller provides authorized scoped transport.

    Strict by default: only a traversal terminated by documented HTTP 204
    returns a result.  ``allow_incomplete=True`` returns the typed partial or
    failed envelope for callers that need to inspect/checkpoint it.
    """
    result = traverse_finance_report(
        fetch_page, report_id, start, end, max_pages=max_pages,
        evidence_refs=evidence_refs,
    )
    if result.completeness_state not in ("complete", "empty_complete"):
        if allow_incomplete:
            return result
        raise FinanceTraversalError(result)
    return result


def finance_view_receipted(
    fetch_page_receipt,
    report_id,
    start,
    end,
    *,
    max_pages=100,
    evidence_refs=(),
    allow_incomplete=False,
    allow_offline=False,
):
    """Strict receipt-backed finance view used by the production service."""
    result = traverse_finance_report_receipted(
        fetch_page_receipt,
        report_id,
        start,
        end,
        max_pages=max_pages,
        evidence_refs=evidence_refs,
        allow_offline=allow_offline,
    )
    if result.completeness_state not in ("complete", "empty_complete"):
        if allow_incomplete:
            return result
        raise FinanceTraversalError(result)
    return result


def _verify_finance_traversal(
    traversal: FinanceTraversal,
    *,
    allow_offline_fixture: bool = False,
) -> tuple[bool, list[str]]:
    """Require receipt-backed terminal evidence for a complete finance view."""
    if not isinstance(traversal, FinanceTraversal):
        return False, ["not_a_typed_finance_traversal"]
    evidence = traversal.terminal_evidence
    if isinstance(evidence, FinanceResponseReceipt):
        return _verify_finance_receipt(
            evidence, traversal, allow_offline=allow_offline_fixture
        )
    if allow_offline_fixture and traversal.completeness_state in (
        "complete",
        "empty_complete",
    ):
        # Explicit offline fixture mode is allowed to use the lower-level
        # traversal builder.  Production mode never reaches this branch.
        return True, []
    return False, ["untrusted_terminal_evidence"]


def consolidated_summary(
    rows=None,
    *,
    traversal: FinanceTraversal | None = None,
    logistics_quote=None,
    storage_rows=None,
    storage_estimate=None,
    storage_traversal: StorageTraversal | None = None,
    storage_completeness=None,
    allow_offline_fixture: bool = False,
):
    """One bounded view separating actual report values from estimates.

    A typed FinanceTraversal is required to preserve traversal metadata and
    completeness.  Raw row arrays remain aggregatable for legacy display but
    are explicitly classified as unverified/partial, never complete.
    """
    if traversal is not None and rows is not None:
        raise ValueError("Provide either rows or traversal, not both")
    if traversal is None and isinstance(rows, FinanceTraversal):
        traversal = rows
        rows = None
    if traversal is not None:
        if not isinstance(traversal, FinanceTraversal):
            raise TypeError("traversal must be a FinanceTraversal")
        finance_trusted, finance_trust_reasons = _verify_finance_traversal(
            traversal, allow_offline_fixture=allow_offline_fixture
        )
        if not finance_trusted and (
            traversal.traversal_complete
            or traversal.completeness_state in ("complete", "empty_complete")
        ):
            traversal = replace(
                traversal,
                completeness_state="partial" if traversal.rows else "unavailable",
                completeness_reason="untrusted_terminal_evidence",
                result_kind="partial" if traversal.rows else "unavailable",
                traversal_complete=False,
            )
        report = statement(traversal.rows, complete=traversal.traversal_complete)
        complete = traversal.traversal_complete and traversal.completeness_state in (
            "complete", "empty_complete"
        )
        completeness_state = traversal.completeness_state
        completeness_reason = traversal.completeness_reason
        if not finance_trusted and (
            traversal.traversal_complete
            or completeness_state in ("complete", "empty_complete")
        ):
            completeness_reason = "untrusted_terminal_evidence"
        meta = {
            "report_id": traversal.report_id,
            "period": traversal.period,
            "period_start": traversal.period_start,
            "period_end": traversal.period_end,
            "source": traversal.source,
            "api_family": traversal.api_family,
            "method": traversal.method,
            "endpoint": traversal.endpoint,
            "pages": list(traversal.pages),
            "page_count": traversal.page_count,
            "cursor_history": list(traversal.cursor_history),
            "terminal_status": traversal.terminal_status,
            "terminal_evidence": (
                traversal.terminal_evidence.to_evidence_dict()
                if isinstance(traversal.terminal_evidence, FinanceResponseReceipt)
                else traversal.terminal_evidence
            ),
            "retrieved_at": traversal.retrieved_at,
            "source_evidence_refs": list(traversal.evidence_refs),
            "result_kind": traversal.result_kind,
        }
        currency = report["currency"] if report["currency"] is not None else traversal.currency
    else:
        raw_rows = list(rows or [])
        report = statement(raw_rows, complete=False)
        complete = False
        completeness_state = "unverified"
        completeness_reason = "raw_untyped_rows"
        meta = {
            "report_id": None,
            "period": None,
            "period_start": None,
            "period_end": None,
            "source": None,
            "api_family": None,
            "method": None,
            "endpoint": None,
            "pages": [],
            "page_count": 0,
            "cursor_history": [],
            "terminal_status": None,
            "terminal_evidence": None,
            "retrieved_at": None,
            "source_evidence_refs": [],
            "result_kind": "partial",
        }
        currency = report["currency"]

    quote_view = None
    logistics_state = None
    if logistics_quote is not None:
        quote_view = {
            "logistics_cost": logistics_quote.get("logistics_cost"),
            "source": logistics_quote.get("source"),
            "estimated": logistics_quote.get("estimated", True),
            "reason": logistics_quote.get("reason"),
            "warehouse": logistics_quote.get("warehouse"),
            "tariff_date": logistics_quote.get("tariff_date"),
            "limitations": logistics_quote.get("limitations"),
        }
        logistics_state = (
            "estimated"
            if quote_view["logistics_cost"] is not None
            else "unavailable"
        )
    unknowns = []
    if currency is None:
        unknowns.append("report_currency")
    if not complete:
        unknowns.append("finance_traversal_incomplete")

    storage_actual = None
    storage_state = "unavailable"
    storage_observed = None
    storage_meta = {
        "source": None,
        "period": None,
        "terminal_status": None,
        "terminal_evidence": None,
        "rows": 0,
        "completeness_state": "unavailable",
        "completeness_reason": "no_storage_input",
    }
    estimate_view = None
    if storage_traversal is not None and storage_rows is not None:
        raise ValueError("Provide either storage_rows or storage_traversal, not both")
    if storage_traversal is None and isinstance(storage_rows, StorageTraversal):
        storage_traversal = storage_rows
        storage_rows = None
    if storage_traversal is not None:
        storage_facts = storage_validation(storage_traversal)
        storage_meta = {
            "source": storage_traversal.source,
            "period": storage_traversal.period,
            "terminal_status": storage_traversal.terminal_status,
            "terminal_evidence": _terminal_evidence_view(
                storage_traversal.terminal_evidence
            ),
            "terminal_transport_provenance_verified": storage_facts[
                "terminal_transport_provenance_verified"
            ],
            "terminal_response_sha256": storage_facts["terminal_response_sha256"],
            "rows": storage_facts["row_count"],
            "completeness_state": storage_facts["completeness_state"],
            "completeness_reason": storage_facts["completeness_reason"],
            "result_kind": storage_facts["result_kind"],
            "task_id": storage_traversal.task_id,
            "document_sha256": storage_traversal.document_sha256,
            "pages": list(storage_traversal.pages),
            "cursor_history": list(storage_traversal.cursor_history),
            "pagination_model": storage_traversal.pagination_model,
            "currency": storage_traversal.currency,
            "api_currency_fact": storage_facts["api_currency_fact"],
            "currency_basis": storage_traversal.currency_basis,
            "currency_field_in_api_contract": storage_traversal.currency_field_in_api_contract,
            "row_identity_basis": storage_facts["row_identity_basis"],
            "row_identity_available": storage_facts["row_identity_available"],
            "normalization_basis": storage_facts["normalization_basis"],
            "contract_period_coverage_evidence_documented": storage_facts[
                "contract_period_coverage_evidence_documented"
            ],
            "contract_limitation": storage_facts["contract_limitation"],
            "observed_storage_sum": storage_facts["observed_storage_sum"],
            "observed_sum_complete": storage_facts["observed_sum_complete"],
        }
        storage_observed = _storage_observed_view(storage_traversal)
        storage_actual = storage_total(traversal=storage_traversal)
        if storage_actual is not None and storage_facts["completeness_state"] in (
            "complete", "empty_complete"
        ):
            storage_state = "actual"
            if storage_facts["completeness_state"] == "empty_complete":
                storage_meta["result_kind"] = "empty"
        elif storage_facts["completeness_state"] == "partial":
            storage_state = "partial"
            storage_actual = None
            unknowns.append("storage_partial_not_complete")
        else:
            storage_state = "unavailable"
            storage_actual = None
            unknowns.append("storage_unavailable")
    elif storage_rows is not None:
        raw_list = list(storage_rows)
        storage_actual = storage_total(storage_rows, completeness=storage_completeness)
        storage_meta = {
            "source": "getV1PaidStorageTasksTaskIdDownload",
            "period": None,
            "terminal_status": None,
            "terminal_evidence": None,
            "rows": len(raw_list),
            "completeness_state": "unavailable",
            "completeness_reason": "validated_typed_storage_traversal_required",
            "result_kind": "unavailable",
            "currency_basis": STORAGE_CURRENCY_BASIS,
            "currency_field_in_api_contract": False,
            "contract_period_coverage_evidence_documented": False,
            "contract_limitation": STORAGE_CONTRACT_LIMITATION,
        }
        if isinstance(storage_completeness, StorageTraversal):
            storage_facts = storage_validation(storage_completeness)
            storage_meta.update({
                "period": storage_completeness.period,
                "terminal_status": storage_completeness.terminal_status,
                "terminal_evidence": storage_completeness.terminal_evidence,
                "rows": storage_facts["row_count"],
                "completeness_state": storage_facts["completeness_state"],
                "completeness_reason": storage_facts["completeness_reason"],
                "result_kind": storage_facts["result_kind"],
                "pages": list(storage_completeness.pages),
                "cursor_history": list(storage_completeness.cursor_history),
                "pagination_model": storage_completeness.pagination_model,
                "currency": storage_completeness.currency,
                "currency_basis": storage_completeness.currency_basis,
                "currency_field_in_api_contract": storage_completeness.currency_field_in_api_contract,
                "contract_period_coverage_evidence_documented": storage_facts[
                    "contract_period_coverage_evidence_documented"
                ],
                "contract_limitation": storage_facts["contract_limitation"],
                "observed_storage_sum": storage_facts["observed_storage_sum"],
                "observed_sum_complete": storage_facts["observed_sum_complete"],
            })
            storage_observed = _storage_observed_view(storage_completeness)
        elif isinstance(storage_completeness, dict):
            # Arbitrary metadata is never a completeness proof.  Keep the
            # derived unavailable state and record only that the input was
            # rejected, without echoing untrusted metadata into the result.
            storage_meta["completeness_reason"] = "storage_completeness_metadata_rejected"
        if storage_actual is None:
            if storage_meta.get("completeness_state") == "partial":
                storage_state = "partial"
                unknowns.append("storage_partial_not_complete")
            else:
                storage_state = "unavailable"
                unknowns.append("storage_unavailable")
        else:
            storage_state = "actual"
    elif storage_estimate is not None:
        estimate_ok = (
            storage_estimate.get("ok") is not False
            and storage_estimate.get("storage_cost") is not None
        )
        estimate_view = {
            "storage_cost": storage_estimate.get("storage_cost"),
            "source": storage_estimate.get("source"),
            "estimated": storage_estimate.get("estimated", True),
            "state": storage_estimate.get("state", "estimated" if estimate_ok else "unavailable"),
            "reason": storage_estimate.get("reason"),
            "warehouse": storage_estimate.get("warehouse"),
            "tariff_date": storage_estimate.get("tariff_date"),
            "limitations": storage_estimate.get("limitations"),
        }
        storage_state = "estimated" if estimate_ok else "unavailable"
        if not estimate_ok:
            unknowns.append("storage_unavailable")
    else:
        unknowns.append("storage_unavailable")

    if logistics_state == "unavailable":
        unknowns.append("estimated_logistics")
    if storage_state == "unavailable":
        if "storage_unavailable" not in unknowns:
            unknowns.append("storage_unavailable")
    for kind, values in report["by_operation"].items():
        for field_name, value in values.items():
            if value is None:
                unknowns.append(f"{kind}.{field_name}")

    dependent_state = (
        "partial"
        if storage_state == "partial"
        else ("complete" if complete else "unavailable")
    )
    result = {
        "rows": report["rows"],
        "currency": currency,
        "actual_by_operation": report["by_operation"],
        "logistics_estimate": quote_view,
        "logistics_state": logistics_state,
        "storage_actual": storage_actual,
        "storage_observed": storage_observed,
        "storage_estimate": estimate_view,
        "storage_state": storage_state,
        "storage_completeness": storage_meta,
        "settlement_confirmed": False,
        "unknowns": sorted(set(unknowns)),
        "limitations": (
            "Actual report rows are kept separate from estimated tariff "
            "logistics/storage; storage_actual is present only when a "
            "documented API-contract period-completeness proof is established, "
            "otherwise observed storage rows remain bounded partial evidence in "
            "storage_observed and are not a complete actual total; no payment "
            "reconciliation and no net profit."
        ),
        "traversal_complete": complete,
        "completeness_state": completeness_state,
        "completeness_reason": completeness_reason,
        "result_kind": meta["result_kind"],
        "partial": not complete,
        "dependent_figures_state": dependent_state,
        "profit": None,
        "margin_pct": None,
        "totals": None,
    }
    result.update(meta)
    return result


def finance_overview(
    rows=None,
    *,
    traversal: FinanceTraversal | None = None,
    logistics_quote=None,
    storage_rows=None,
    storage_estimate=None,
    storage_traversal: StorageTraversal | None = None,
    storage_completeness=None,
    allow_offline_fixture: bool = False,
):
    """User-facing bounded Finance overview with explicit states/sources.

    This is the service-level Finance overview used by E2E-01/08. It preserves
    typed traversal metadata and completeness; it never converts unavailable
    storage/logistics to zero and never asserts net profit or settlement
    confirmation.  Production callers must pass a receipt-backed traversal;
    ``allow_offline_fixture=True`` is only for the explicit offline slice.
    """
    view = consolidated_summary(
        rows,
        traversal=traversal,
        logistics_quote=logistics_quote,
        storage_rows=storage_rows,
        storage_estimate=storage_estimate,
        storage_traversal=storage_traversal,
        storage_completeness=storage_completeness,
        allow_offline_fixture=allow_offline_fixture,
    )
    view.update(
        {
            "overview": True,
            "actual_sources": [
                f"{view.get('method') or FINANCE_METHOD} (identified report rows)"
            ] if view["rows"] and view.get("source") else [],
            "estimated_sources": [
                name
                for name, item in (
                    ("tariffs_logistics", view["logistics_estimate"]),
                    ("tariffs_storage", view["storage_estimate"]),
                )
                if item is not None
            ],
            "unavailable_fields": [
                field_name for field_name in view["unknowns"] if "unavailable" in field_name
            ],
            "partial_fields": [
                field_name for field_name in view["unknowns"] if "partial" in field_name
            ],
            "net_profit": None,
            "settlement_confirmed": False,
        }
    )
    return view


__all__ = [
    "FinanceTraversal",
    "FinanceTraversalError",
    "StorageTraversal",
    "StorageResponseReceipt",
    "FinanceResponseReceipt",
    "PaidStorageDownloadTransport",
    "PaidStorageLifecycle",
    "PaidStorageTaskStatus",
    "PaidStorageTransportError",
    "PRODUCTION_TRUST_STATE",
    "OFFLINE_FIXTURE_TRUST_STATE",
    "build_storage_traversal",
    "build_storage_traversal_from_receipt",
    "unavailable_storage_traversal",
    "normalize_paid_storage_row",
    "normalize_paid_storage_payload",
    "normalize_paid_storage_response",
    "paid_storage_normalization_map",
    "paid_storage_required_api_fields",
    "storage_contract_capabilities",
    "storage_validation",
    "storage_view",
    "storage_traversal",
    "finance_view",
    "finance_view_receipted",
    "traverse_finance_report",
    "traverse_finance_report_receipted",
    "consolidated_summary",
    "finance_overview",
    "storage_total",
    "statement",
    "amounts",
    "money",
    "inspect_documents",
    "day",
    "FINANCE_METHOD",
    "FINANCE_ENDPOINT",
    "FINANCE_FAMILY",
    "STORAGE_METHOD",
    "STORAGE_ENDPOINT",
    "STORAGE_FAMILY",
]
