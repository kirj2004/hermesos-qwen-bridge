"""OFFLINE TEST FIXTURES for paidStorage — NOT production trust.

This module is intentionally outside the production import graph.  Fake/scripted
HTTP responses produce only :class:`OfflineStorageResponseReceipt` objects with
``trust_state='offline_fixture'``.  They may exercise normalization and partial
observed sums, but can never enter the production receipt/lifecycle registries,
never set ``terminal_transport_provenance_verified`` and never produce
``empty_complete`` or ``storage_total=0`` for a synthetic 204.
"""

from __future__ import annotations

import hashlib
import json
import secrets
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from typing import Any, Callable
from urllib.parse import urlencode

from . import wb_finance as finance


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass(frozen=True)
class OfflineStorageResponseReceipt:
    """Explicitly untrusted offline fixture receipt; never production provenance."""

    receipt_id: str
    status: int
    body: bytes = field(repr=False)
    task_id: str
    period_start: str
    period_end: str
    lifecycle_id: str | None = None
    create_response_sha256: str | None = None
    status_response_sha256: str | None = None
    received_at: str = field(default_factory=_utc_now)
    trust_state: str = finance.OFFLINE_FIXTURE_TRUST_STATE

    @property
    def body_sha256(self) -> str:
        return hashlib.sha256(self.body).hexdigest()

    def to_evidence_dict(self) -> dict[str, Any]:
        return {
            "receipt_id": self.receipt_id,
            "issuer": "offline_fixture_transport",
            "trust_state": self.trust_state,
            "status": self.status,
            "documented_terminal": False,
            "contract_ref": finance.STORAGE_CONTRACT_REF,
            "task_id": self.task_id,
            "response_sha256": self.body_sha256,
            "body_length": len(self.body),
            "request_context": {
                "period_start": self.period_start,
                "period_end": self.period_end,
                "lifecycle_id": self.lifecycle_id,
            },
            "lifecycle_id": self.lifecycle_id,
            "create_response_sha256": self.create_response_sha256,
            "status_response_sha256": self.status_response_sha256,
            "received_at": self.received_at,
            "transport_provenance": "offline_fixture_not_production_trusted",
        }


def offline_receipt(
    status: int,
    body: bytes,
    *,
    task_id: str,
    period: tuple[str, str],
    lifecycle_id: str | None = None,
    create_response_sha256: str | None = None,
    status_response_sha256: str | None = None,
) -> OfflineStorageResponseReceipt:
    return OfflineStorageResponseReceipt(
        receipt_id=secrets.token_hex(16),
        status=status,
        body=bytes(body),
        task_id=task_id,
        period_start=period[0],
        period_end=period[1],
        lifecycle_id=lifecycle_id,
        create_response_sha256=create_response_sha256,
        status_response_sha256=status_response_sha256,
    )


@dataclass(frozen=True)
class _OfflineLifecycle:
    lifecycle_id: str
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
    trust_state: str = finance.OFFLINE_FIXTURE_TRUST_STATE


class OfflinePaidStorageLifecycleTransport:
    """Scripted lifecycle transport for offline tests; trust_state=offline_fixture.

    ``responder(url, method, headers) -> (status, body_bytes, content_type)`` is
    the fake HTTP client.  No production registry is touched.
    """

    trust_state = finance.OFFLINE_FIXTURE_TRUST_STATE

    def __init__(
        self,
        responder: Callable[[str, str, dict[str, str]], tuple[int, bytes, str | None]],
        *,
        token: str = "SYNTHETIC-OFFLINE-TOKEN-NOT-A-SECRET",
    ) -> None:
        self._responder = responder
        self._token = token
        self.calls: list[dict[str, Any]] = []
        self._lifecycles: dict[str, _OfflineLifecycle] = {}

    def _request(self, method: str, path: str) -> tuple[int, bytes, str | None]:
        url = finance.STORAGE_API_BASE + path
        headers = {
            "Authorization": self._token,
            "x-readonly-method": "true",
        }
        self.calls.append({"method": method, "url": url, "path": path})
        response = self._responder(url, method, headers)
        status = int(response[0])
        body = response[1]
        content_type = response[2] if len(response) > 2 else None
        if body is None:
            body = b""
        if not isinstance(body, (bytes, bytearray)):
            raise finance.PaidStorageTransportError(
                "offline_fixture_response_body_not_bytes"
            )
        if 300 <= status < 400:
            raise finance.PaidStorageTransportError(
                f"paid_storage_redirect_refused:{status}"
            )
        return status, bytes(body), content_type

    def _lookup(self, lifecycle_or_id: Any) -> _OfflineLifecycle:
        lifecycle_id = (
            lifecycle_or_id.lifecycle_id
            if isinstance(lifecycle_or_id, finance.PaidStorageLifecycle)
            else lifecycle_or_id
        )
        record = self._lifecycles.get(lifecycle_id)
        if record is None or record.trust_state != finance.OFFLINE_FIXTURE_TRUST_STATE:
            raise finance.PaidStorageTransportError("paid_storage_lifecycle_unverified")
        return record

    @staticmethod
    def _public(record: _OfflineLifecycle) -> finance.PaidStorageLifecycle:
        return finance.PaidStorageLifecycle(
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

    def create_task(self, period_start: str, period_end: str) -> finance.PaidStorageLifecycle:
        if not finance._valid_storage_period(period_start, period_end):
            raise ValueError("Invalid storage period")
        path = finance.STORAGE_CREATE_ENDPOINT + "?" + urlencode({
            "dateFrom": period_start,
            "dateTo": period_end,
        })
        status, content, _ct = self._request("GET", path)
        if status != 200:
            raise finance.PaidStorageTransportError(f"paid_storage_create_failed:{status}")
        try:
            payload = json.loads(content.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise finance.PaidStorageTransportError("paid_storage_create_invalid_json") from exc
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, dict):
            raise finance.PaidStorageTransportError("paid_storage_create_invalid_payload")
        task_id = data.get("taskId")
        if not isinstance(task_id, str) or not task_id.strip():
            raise finance.PaidStorageTransportError("paid_storage_create_missing_task_id")
        task_id = task_id.strip()
        if any(m in task_id for m in ("/", "?", "#")):
            raise finance.PaidStorageTransportError("invalid_storage_task_id")
        record = _OfflineLifecycle(
            lifecycle_id=secrets.token_hex(16),
            task_id=task_id,
            period_start=period_start,
            period_end=period_end,
            create_request_path=path,
            create_response_sha256=hashlib.sha256(content).hexdigest(),
            create_status=status,
            created_at=_utc_now(),
        )
        self._lifecycles[record.lifecycle_id] = record
        return self._public(record)

    def get_task_status(self, lifecycle_or_id: Any) -> finance.PaidStorageTaskStatus:
        record = self._lookup(lifecycle_or_id)
        path = finance.STORAGE_STATUS_ENDPOINT.format(taskId=record.task_id)
        status, content, _ct = self._request("GET", path)
        if status != 200:
            raise finance.PaidStorageTransportError(f"paid_storage_status_failed:{status}")
        try:
            payload = json.loads(content.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise finance.PaidStorageTransportError("paid_storage_status_invalid_json") from exc
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, dict):
            raise finance.PaidStorageTransportError("paid_storage_status_invalid_payload")
        if data.get("id") != record.task_id:
            raise finance.PaidStorageTransportError("paid_storage_status_task_mismatch")
        task_status = data.get("status")
        if task_status not in finance._STORAGE_STATUSES:
            raise finance.PaidStorageTransportError("paid_storage_status_unsupported")
        observed_at = _utc_now()
        digest = hashlib.sha256(content).hexdigest()
        updated = replace(
            record,
            status_current=task_status,
            status_task_id=record.task_id,
            status_response_sha256=digest,
            status_observed_at=observed_at,
        )
        self._lifecycles[record.lifecycle_id] = updated
        return finance.PaidStorageTaskStatus(
            lifecycle_id=record.lifecycle_id,
            task_id=record.task_id,
            status=task_status,
            status_response_sha256=digest,
            observed_at=observed_at,
            trust_state=finance.OFFLINE_FIXTURE_TRUST_STATE,
        )

    def wait_for_task_done(
        self,
        lifecycle_or_id: Any,
        *,
        max_polls: int = 10,
        poll_interval: float = 0.0,
    ) -> finance.PaidStorageTaskStatus:
        last = None
        for _attempt in range(max_polls):
            last = self.get_task_status(lifecycle_or_id)
            if last.status == "done":
                return last
            if last.status in ("purged", "canceled"):
                raise finance.PaidStorageTransportError(
                    f"paid_storage_task_not_done:{last.status}"
                )
        raise finance.PaidStorageTransportError(
            "paid_storage_task_not_done:"
            + (last.status if last is not None else "unknown")
        )

    def resolve_lifecycle(
        self,
        task_id: str,
        period_start: str,
        period_end: str,
    ) -> finance.PaidStorageLifecycle:
        matches = [
            record for record in self._lifecycles.values()
            if record.task_id == task_id
            and record.period_start == period_start
            and record.period_end == period_end
        ]
        if not matches:
            raise finance.PaidStorageTransportError("paid_storage_lifecycle_not_verified")
        return self._public(matches[-1])

    def download_task(self, lifecycle_or_id: Any) -> OfflineStorageResponseReceipt:
        record = self._lookup(lifecycle_or_id)
        if (
            record.status_current != "done"
            or record.status_task_id != record.task_id
            or not record.status_response_sha256
        ):
            raise finance.PaidStorageTransportError("paid_storage_lifecycle_not_done")
        path = finance.STORAGE_ENDPOINT.format(taskId=record.task_id)
        status, content, _ct = self._request("GET", path)
        if status not in finance._STORAGE_TERMINAL_STATUSES:
            raise finance.PaidStorageTransportError(f"paid_storage_download_failed:{status}")
        if status == 204 and content:
            raise finance.PaidStorageTransportError("paid_storage_204_body_not_empty")
        return OfflineStorageResponseReceipt(
            receipt_id=secrets.token_hex(16),
            status=status,
            body=content,
            task_id=record.task_id,
            period_start=record.period_start,
            period_end=record.period_end,
            lifecycle_id=record.lifecycle_id,
            create_response_sha256=record.create_response_sha256,
            status_response_sha256=record.status_response_sha256,
        )

    def fetch_download(
        self,
        task_id: str,
        *,
        period_start: str | None = None,
        period_end: str | None = None,
    ) -> OfflineStorageResponseReceipt:
        raise finance.PaidStorageTransportError(
            "paid_storage_lifecycle_required:direct_download_is_not_allowed"
        )
