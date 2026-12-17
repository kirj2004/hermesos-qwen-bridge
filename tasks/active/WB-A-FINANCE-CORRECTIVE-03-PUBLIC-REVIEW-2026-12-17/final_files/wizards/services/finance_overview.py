"""Production service entry point for the Wildberries Finance overview.

This is the supported application/service boundary for the typed Finance
workflow: credential provider -> report traversal -> typed FinanceTraversal ->
``finance_overview``.  It does not invent a UI and does not silently read an
environment token.  The existing Finance UI is not runtime-verified by this
service module; service-level E2E is separate from UI/runtime verification.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import time
from typing import Any, Callable

import httpx

from operations.wizards.core import wb_finance as finance
from operations.wizards.core.wb_credentials import (
    CredentialProvider,
    CredentialProviderError,
)
from operations.wizards.marketplaces.wildberries.adapter import WildberriesAdapter


FINANCE_API_BASE = "https://finance-api.wildberries.ru"
PAID_STORAGE_API_BASE = "https://seller-analytics-api.wildberries.ru"
REPORT_PATH = "/api/finance/v1/sales-reports/detailed/{report_id}"
FINANCE_METHOD = "postV1SalesReportsDetailedReportId"


class FinanceReportTransport:
    """Authorized, token-scoped transport for one detailed WB report.

    Token is accepted only as an in-memory string from the credential provider
    path.  It is sent in the Authorization header and never logged or stored.
    """

    def __init__(
        self,
        token: str,
        *,
        client_factory: Callable[..., Any] | None = None,
        base_url: str = FINANCE_API_BASE,
        limit: int = 100000,
        page_pause: float = 0.0,
    ) -> None:
        if not isinstance(token, str) or not token.strip():
            raise CredentialProviderError("empty_finance_token")
        self._token = token.strip()
        self._client_factory = client_factory or httpx.Client
        self._base_url = base_url.rstrip("/")
        self._limit = int(limit)
        self._page_pause = max(0.0, float(page_pause))
        self._last_call: float | None = None

    def fetch_page(self, report_id: int, cursor: int) -> tuple[int, Any, dict[str, Any]]:
        # Official detailed-report limit is 1 request/minute per profile.
        # Callers may set page_pause=65 for consecutive live pages.
        if self._page_pause and self._last_call is not None:
            remaining = self._page_pause - (time.monotonic() - self._last_call)
            if remaining > 0:
                time.sleep(remaining)
        self._last_call = time.monotonic()
        url = self._base_url + REPORT_PATH.format(report_id=report_id)
        headers = {"Authorization": self._token, "Content-Type": "application/json"}
        body = {"limit": self._limit, "rrdId": int(cursor)}
        with self._client_factory(timeout=60.0) as client:
            response = client.post(url, headers=headers, json=body)
            status = int(response.status_code)
            content = getattr(response, "content", b"") or b""
            digest = hashlib.sha256(content).hexdigest() if content else None
            if status == 204:
                return status, None, {
                    "response_sha256": digest,
                    "content_type": response.headers.get("content-type"),
                }
            if status != 200:
                return status, None, {
                    "response_sha256": digest,
                    "content_type": response.headers.get("content-type"),
                }
            payload = response.json()
            return status, payload if isinstance(payload, list) else [], {
                "response_sha256": digest,
                "content_type": response.headers.get("content-type"),
            }


class PaidStorageDownloadTransport(finance.PaidStorageDownloadTransport):
    """Production paidStorage lifecycle transport; no injectable client/URL.

    The provider token is held in memory only.  Host, endpoints, HTTP client
    creation and receipt issuance stay inside the core production transport;
    no client_factory or base_url parameter is exposed here.
    """

    def __init__(self, token: str, *, timeout: float = 60.0) -> None:
        if not isinstance(token, str) or not token.strip():
            raise CredentialProviderError("empty_paid_storage_token")
        super().__init__(token, timeout=timeout)


def _unavailable_overview(reason: str, *, start: str, end: str, report_id: int) -> dict[str, Any]:
    """Return a typed, visibly unavailable overview when no token is available."""
    now = datetime.now(timezone.utc).isoformat()
    traversal = finance.FinanceTraversal(
        report_id=report_id,
        period_start=start,
        period_end=end,
        rows=(),
        pages=(),
        cursor_history=(),
        terminal_status=None,
        terminal_evidence=None,
        completeness_state="unavailable",
        completeness_reason=reason,
        currency=None,
        source=FINANCE_METHOD,
        api_family="finance-api",
        method=FINANCE_METHOD,
        endpoint="/api/finance/v1/sales-reports/detailed/{reportId}",
        retrieved_at=now,
        evidence_refs=(),
        result_kind="unavailable",
        traversal_complete=False,
    )
    return finance.finance_overview(traversal=traversal)


def run_finance_overview(
    report_id: int,
    start: str,
    end: str,
    *,
    credential_provider: CredentialProvider | None,
    transport: Any | None = None,
    warehouse: str | None = None,
    tariff_date: str | None = None,
    storage_traversal: finance.StorageTraversal | None = None,
    storage_estimate: dict[str, Any] | None = None,
    paid_storage_task_id: str | None = None,
    paid_storage_period: tuple[str, str] | None = None,
    paid_storage_transport: Any | None = None,
    paid_storage_max_polls: int = 10,
    evidence_refs: tuple[str, ...] = (),
    max_pages: int = 100,
    page_pause: float = 0.0,
) -> dict[str, Any]:
    """Run the real Finance overview path with an explicit credential provider.

    ``credential_provider`` is mandatory for a live path.  A missing provider
    or provider failure produces an explicitly unavailable overview; no
    environment-only fallback is consulted.  Tests can inject a transport that
    records how the resolved token was propagated.
    """
    if credential_provider is None:
        return _unavailable_overview(
            "credential_provider_required", start=start, end=end, report_id=report_id
        )
    try:
        token = credential_provider.get_token(purpose="finance")
    except CredentialProviderError as exc:
        return _unavailable_overview(
            f"credential_provider_failed:{exc}", start=start, end=end, report_id=report_id
        )
    except Exception:
        return _unavailable_overview(
            "credential_provider_failed", start=start, end=end, report_id=report_id
        )
    if not isinstance(token, str) or not token.strip():
        return _unavailable_overview(
            "empty_finance_token", start=start, end=end, report_id=report_id
        )

    if transport is None:
        if page_pause:
            transport = FinanceReportTransport(token, page_pause=page_pause)
        else:
            transport = FinanceReportTransport(token)
    else:
        # A test/alternate transport may expose a token setter; production
        # transport uses the resolved token passed at construction.
        setter = getattr(transport, "set_token", None)
        if callable(setter):
            setter(token)

    traversal = finance.traverse_finance_report(
        transport.fetch_page,
        report_id,
        start,
        end,
        max_pages=max_pages,
        evidence_refs=evidence_refs,
    )

    if storage_traversal is not None and (
        paid_storage_task_id is not None or paid_storage_period is not None
    ):
        raise ValueError(
            "Provide either storage_traversal or paidStorage lifecycle parameters, not both"
        )
    if paid_storage_task_id is not None or paid_storage_period is not None:
        if paid_storage_period is None:
            storage_start, storage_end = start, end
        else:
            if (
                not isinstance(paid_storage_period, (tuple, list))
                or len(paid_storage_period) != 2
            ):
                raise ValueError("paid_storage_period must be (start, end)")
            storage_start, storage_end = paid_storage_period
        try:
            if paid_storage_transport is None:
                storage_transport = PaidStorageDownloadTransport(token)
            else:
                storage_transport = paid_storage_transport
            trust_state = getattr(storage_transport, "trust_state", None)
            if trust_state not in (
                finance.PRODUCTION_TRUST_STATE,
                finance.OFFLINE_FIXTURE_TRUST_STATE,
            ):
                raise finance.PaidStorageTransportError(
                    "paid_storage_transport_trust_state_unsupported"
                )
            if paid_storage_task_id is not None:
                # Resuming is allowed only for a lifecycle created by this
                # trusted transport instance with the same task ID and period.
                lifecycle = storage_transport.resolve_lifecycle(
                    paid_storage_task_id, storage_start, storage_end
                )
            else:
                # Caller-supplied period is only the create-request input; the
                # returned task ID and exact period are bound by the transport.
                lifecycle = storage_transport.create_task(
                    storage_start, storage_end
                )
            status = storage_transport.wait_for_task_done(
                lifecycle.lifecycle_id, max_polls=paid_storage_max_polls
            )
            if status.status != "done":
                raise finance.PaidStorageTransportError(
                    "paid_storage_lifecycle_not_done"
                )
            receipt = storage_transport.download_task(lifecycle.lifecycle_id)
            storage_traversal = finance.build_storage_traversal_from_receipt(
                receipt,
                period_start=lifecycle.period_start,
                period_end=lifecycle.period_end,
                evidence_refs=evidence_refs,
            )
        except Exception as exc:
            storage_traversal = finance.unavailable_storage_traversal(
                f"paid_storage_fetch_failed:{type(exc).__name__}",
                period_start=storage_start,
                period_end=storage_end,
                evidence_refs=evidence_refs,
            )

    quote = None
    if warehouse:
        adapter = WildberriesAdapter(credential_provider=credential_provider)
        quote = adapter.logistics_quote(
            volume_l=1,
            warehouse=warehouse,
            scheme="FBW",
            date=tariff_date,
        )

    return finance.finance_overview(
        traversal=traversal,
        logistics_quote=quote,
        storage_traversal=storage_traversal,
        storage_estimate=storage_estimate,
    )


__all__ = ["FinanceReportTransport", "PaidStorageDownloadTransport", "run_finance_overview"]
