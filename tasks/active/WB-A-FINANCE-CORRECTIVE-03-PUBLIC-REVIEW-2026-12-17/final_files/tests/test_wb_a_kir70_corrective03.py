"""CORRECTIVE-03 targeted tests: A1 trust boundary/lifecycle and A2 uint64.

Synthetic values only.  No live API calls, no real credentials, no network.
Production transport happy paths replace the module HTTP client library only
inside the test harness; the transport still creates its own HTTP client on
the pinned host and issues receipts only through its registered lifecycle.
Offline fixtures use a distinct trust_state and never produce trusted receipts.
"""

from __future__ import annotations

import dataclasses
import hashlib
import inspect
import json
import types
from decimal import Decimal

import pytest

from operations.wizards.core import wb_finance as finance
from operations.wizards.core import wb_finance_offline as offline
from operations.wizards.services import finance_overview as service

TASK = "c03-production-task"
PERIOD = ("2026-12-01", "2026-12-07")
TOKEN = "SYNTHETIC-ONLY-TOKEN-NOT-A-SECRET"


def _api_row(day: int = 1, price: float = 7.65, **overrides):
    row = {
        "date": f"2026-12-{day:02d}",
        "logWarehouseCoef": 0,
        "officeId": 0,
        "warehouse": "Склад WB РФ",
        "warehouseCoef": 1.7,
        "giId": 123456,
        "chrtId": 1234567,
        "size": "0",
        "barcode": "2000000000001",
        "subject": "synthetic-subject",
        "brand": "synthetic-brand",
        "vendorCode": "SYNTHETIC-ART-1",
        "nmId": 1234567,
        "volume": 1.2,
        "calcType": "короба: без габаритов",
        "warehousePrice": price,
        "barcodesCount": 1,
        "palletPlaceCode": 0,
        "palletCount": 0,
        "originalDate": f"2026-12-{day:02d}",
        "loyaltyDiscount": 0,
        "tariffFixDate": "2026-12-01",
        "tariffLowerDate": "2026-12-01",
    }
    row.update(overrides)
    return row


def _api_body(rows) -> bytes:
    return json.dumps(rows, ensure_ascii=False).encode("utf-8")


def _decoded(row):
    return json.loads(json.dumps(row), parse_float=Decimal)


class _Resp:
    def __init__(self, status_code, content=b"", *, headers=None, url=None):
        self.status_code = status_code
        self.content = content
        self.headers = headers or {"content-type": "application/json"}
        self.url = url


def _install_http(monkeypatch, responder):
    """Replace only the module-level HTTP client library for offline tests."""
    calls = []

    class Client:
        def __init__(self, *args, **kwargs):
            self.init_kwargs = kwargs

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, url, headers=None):
            calls.append({
                "url": url,
                "headers": dict(headers or {}),
                "client_kwargs": dict(self.init_kwargs),
            })
            response = responder(url, dict(headers or {}))
            if response.url is None:
                response.url = url
            return response

    monkeypatch.setattr(finance, "httpx", types.SimpleNamespace(Client=Client))
    return calls


def _scripted(monkeypatch, *, statuses=("done",), download_status=200,
              download_body=None, create_task_id=TASK,
              create_status_code=200, create_body=None,
              status_body_factory=None, download_headers=None,
              download_url=None, raise_on=None):
    rows = [_api_row(1, 3.25)] if download_body is None and download_status == 200 else None
    if download_body is None:
        download_body = b"" if download_status == 204 else _api_body(rows)
    status_iter = iter(statuses)

    def responder(url, headers):
        if raise_on and raise_on in url:
            raise TimeoutError("synthetic timeout")
        if finance.STORAGE_CREATE_ENDPOINT in url and "?" in url:
            if create_body is not None:
                return _Resp(create_status_code, create_body)
            return _Resp(
                create_status_code,
                json.dumps({"data": {"taskId": create_task_id}}).encode("utf-8"),
            )
        if url.endswith("/status"):
            if status_body_factory is not None:
                return _Resp(200, status_body_factory())
            current = next(status_iter, "done")
            if isinstance(current, bytes):
                return _Resp(200, current)
            payload = (
                current
                if isinstance(current, dict)
                else {"data": {"id": TASK, "status": current}}
            )
            return _Resp(200, json.dumps(payload).encode("utf-8"))
        if url.endswith("/download"):
            return _Resp(
                download_status,
                download_body,
                headers=download_headers,
                url=download_url,
            )
        raise AssertionError(f"unexpected URL: {url}")

    return _install_http(monkeypatch, responder)


def _create(monkeypatch, **kwargs):
    calls = _scripted(monkeypatch, **kwargs)
    transport = finance.PaidStorageDownloadTransport(TOKEN)
    lifecycle = transport.create_task(*PERIOD)
    return transport, lifecycle, calls


def _done_lifecycle(monkeypatch, **kwargs):
    transport, lifecycle, calls = _create(monkeypatch, **kwargs)
    status = transport.wait_for_task_done(lifecycle, max_polls=3)
    assert status.status == "done"
    return transport, lifecycle, calls


# ---------------------------------------------------------------------------
# A1: production trust boundary
# ---------------------------------------------------------------------------

def test_a1_01_caller_cannot_pass_client_factory_to_production_transport():
    params = inspect.signature(finance.PaidStorageDownloadTransport).parameters
    assert "client_factory" not in params
    with pytest.raises(TypeError):
        finance.PaidStorageDownloadTransport(
            TOKEN, client_factory=lambda **kwargs: None
        )


def test_a1_02_caller_cannot_pass_arbitrary_base_url():
    params = inspect.signature(finance.PaidStorageDownloadTransport).parameters
    assert "base_url" not in params
    with pytest.raises(TypeError):
        finance.PaidStorageDownloadTransport(
            TOKEN, base_url="https://attacker.invalid"
        )


def test_a1_03_production_transport_rejects_non_pinned_endpoint_url(monkeypatch):
    _install_http(monkeypatch, lambda url, headers: _Resp(200, b"{}"))
    transport = finance.PaidStorageDownloadTransport(TOKEN)
    with pytest.raises(finance.PaidStorageTransportError, match="endpoint_not_pinned"):
        transport._http_get("https://attacker.invalid/api/v1/paid_storage")
    with pytest.raises(finance.PaidStorageTransportError, match="endpoint_not_pinned"):
        transport._http_get("/api/v1/other")


def test_a1_04_fake_client_offline_fixture_cannot_produce_production_trust():
    rows = [_api_row(1, 3.25)]
    receipt = offline.offline_receipt(
        200, _api_body(rows), task_id=TASK, period=PERIOD
    )
    assert receipt.trust_state == finance.OFFLINE_FIXTURE_TRUST_STATE
    traversal = finance.build_storage_traversal_from_receipt(
        receipt, period_start=PERIOD[0], period_end=PERIOD[1]
    )
    assert traversal.completeness_state == "partial"
    assert finance.storage_validation(traversal)[
        "terminal_transport_provenance_verified"
    ] is False
    assert finance.storage_total(traversal) is None
    assert receipt.to_evidence_dict()["transport_provenance"] == (
        "offline_fixture_not_production_trusted"
    )


def test_a1_05_synthetic_204_from_fake_client_is_never_empty_complete():
    def responder(url, method, headers):
        if "?" in url and finance.STORAGE_CREATE_ENDPOINT in url:
            return 200, json.dumps({"data": {"taskId": TASK}}).encode(), "application/json"
        if url.endswith("/status"):
            return 200, json.dumps({
                "data": {"id": TASK, "status": "done"}
            }).encode(), "application/json"
        return 204, b"", "application/json"

    fake = offline.OfflinePaidStorageLifecycleTransport(responder)
    lifecycle = fake.create_task(*PERIOD)
    fake.wait_for_task_done(lifecycle)
    receipt = fake.download_task(lifecycle)
    assert receipt.trust_state == finance.OFFLINE_FIXTURE_TRUST_STATE
    traversal = finance.build_storage_traversal_from_receipt(
        receipt, period_start=PERIOD[0], period_end=PERIOD[1]
    )
    assert traversal.completeness_state == "unavailable"
    assert traversal.completeness_state != "empty_complete"
    assert traversal.traversal_complete is False
    assert finance.storage_total(traversal) is None
    view = finance.finance_overview(_typed_finance(), storage_traversal=traversal)
    assert view["storage_state"] != "actual"
    assert view["storage_actual"] is None
    assert view["storage_actual"] != Decimal("0")


def test_a1_06_forged_receipt_without_create_lifecycle_is_rejected():
    body = b""
    sha = hashlib.sha256(body).hexdigest()
    forged = finance.StorageResponseReceipt(
        receipt_id="forged-no-lifecycle",
        issuer="production_http_transport",
        method=finance.STORAGE_METHOD,
        endpoint=finance.STORAGE_ENDPOINT,
        task_id=TASK,
        request_context={
            "http_method": "GET",
            "endpoint": finance.STORAGE_ENDPOINT,
            "path": finance.STORAGE_ENDPOINT.format(taskId=TASK),
            "task_id": TASK,
            "period_start": PERIOD[0],
            "period_end": PERIOD[1],
            "contract_ref": finance.STORAGE_CONTRACT_REF,
            "lifecycle_id": None,
        },
        status=204,
        body_sha256=sha,
        body_length=0,
        content_type="application/json",
        contract_ref=finance.STORAGE_CONTRACT_REF,
        received_at="2026-12-15T00:00:00+00:00",
        body=body,
        trust_state=finance.PRODUCTION_TRUST_STATE,
        lifecycle_id=None,
        create_response_sha256=None,
        status_response_sha256=None,
    )
    traversal = finance.build_storage_traversal_from_receipt(
        forged, period_start=PERIOD[0], period_end=PERIOD[1]
    )
    assert traversal.completeness_state == "unavailable"
    assert "untrusted_terminal_evidence" in (traversal.completeness_reason or "")
    assert finance.storage_total(traversal) is None


def test_a1_07_receipt_with_different_task_id_is_rejected(monkeypatch):
    transport, lifecycle, _ = _done_lifecycle(monkeypatch)
    receipt = transport.download_task(lifecycle)
    forged = dataclasses.replace(receipt, task_id="different-task-id")
    traversal = finance.build_storage_traversal_from_receipt(
        forged, period_start=PERIOD[0], period_end=PERIOD[1]
    )
    assert traversal.completeness_state == "unavailable"
    reason = traversal.completeness_reason or ""
    assert "terminal_receipt_registry_mismatch" in reason
    assert "terminal_lifecycle_task_mismatch" in reason
    assert finance.storage_total(traversal) is None
    # Also, a caller cannot tell the transport to download an unregistered task ID.
    with pytest.raises(finance.PaidStorageTransportError, match="lifecycle_unverified"):
        transport.download_task("different-task-id")


def test_a1_08_receipt_with_substituted_period_is_rejected(monkeypatch):
    transport, lifecycle, _ = _done_lifecycle(monkeypatch)
    receipt = transport.download_task(lifecycle)
    traversal = finance.build_storage_traversal_from_receipt(
        receipt, period_start="2026-12-02", period_end=PERIOD[1]
    )
    assert traversal.completeness_state == "unavailable"
    reason = traversal.completeness_reason or ""
    assert "terminal_lifecycle_period_mismatch" in reason
    assert "terminal_request_context_mismatch" in reason
    assert finance.storage_total(traversal) is None
    with pytest.raises(finance.PaidStorageTransportError, match="lifecycle_not_verified"):
        transport.resolve_lifecycle(lifecycle.task_id, "2026-12-02", PERIOD[1])


def test_a1_09_status_done_for_another_task_does_not_confirm_download(monkeypatch):
    transport, lifecycle, calls = _create(
        monkeypatch,
        status_body_factory=lambda: json.dumps({
            "data": {"id": "other-task-id", "status": "done"}
        }).encode("utf-8"),
    )
    with pytest.raises(finance.PaidStorageTransportError, match="status_task_mismatch"):
        transport.wait_for_task_done(lifecycle, max_polls=1)
    with pytest.raises(finance.PaidStorageTransportError, match="lifecycle_not_done"):
        transport.download_task(lifecycle)
    assert not any(call["url"].endswith("/download") for call in calls)


def test_a1_10_download_before_confirmed_done_creates_no_terminal_receipt(monkeypatch):
    transport, lifecycle, calls = _create(monkeypatch, statuses=("processing",))
    with pytest.raises(finance.PaidStorageTransportError, match="task_not_done:processing"):
        transport.wait_for_task_done(lifecycle, max_polls=1)
    with pytest.raises(finance.PaidStorageTransportError, match="lifecycle_not_done"):
        transport.download_task(lifecycle)
    assert not any(call["url"].endswith("/download") for call in calls)


def test_a1_11_receipt_cannot_be_replayed_for_another_task_or_period(monkeypatch):
    transport, lifecycle, calls = _done_lifecycle(monkeypatch)
    receipt = transport.download_task(lifecycle)
    # Reuse against another period is rejected.
    replay_period = finance.build_storage_traversal_from_receipt(
        receipt, period_start="2026-12-01", period_end="2026-12-06"
    )
    assert replay_period.completeness_state == "unavailable"
    assert finance.storage_total(replay_period) is None
    # Reuse with a substituted task ID is rejected (registry + lifecycle binding).
    replay_task = finance.build_storage_traversal_from_receipt(
        dataclasses.replace(receipt, task_id="another-task"),
        period_start=PERIOD[0],
        period_end=PERIOD[1],
    )
    assert replay_task.completeness_state == "unavailable"
    # A second trusted transport instance cannot resolve or download this lifecycle.
    other = finance.PaidStorageDownloadTransport(TOKEN)
    with pytest.raises(finance.PaidStorageTransportError, match="lifecycle_not_verified"):
        other.resolve_lifecycle(lifecycle.task_id, *PERIOD)
    with pytest.raises(finance.PaidStorageTransportError, match="lifecycle_unverified"):
        other.download_task(lifecycle)
    download_calls = [c for c in calls if c["url"].endswith("/download")]
    assert len(download_calls) == 1


def test_a1_12_invalid_http_responses_never_create_successful_confirmation(monkeypatch):
    # Invalid create JSON.
    _scripted(monkeypatch, create_body=b"not-json")
    transport = finance.PaidStorageDownloadTransport(TOKEN)
    with pytest.raises(finance.PaidStorageTransportError, match="create_invalid_json"):
        transport.create_task(*PERIOD)

    # Create HTTP error.
    _scripted(monkeypatch, create_status_code=500)
    transport = finance.PaidStorageDownloadTransport(TOKEN)
    with pytest.raises(finance.PaidStorageTransportError, match="create_failed:500"):
        transport.create_task(*PERIOD)

    # Download HTTP error after done.
    def responder_fail_download(url, headers):
        if url.endswith("/download"):
            return _Resp(500, b"server error")
        if "?" in url and finance.STORAGE_CREATE_ENDPOINT in url:
            return _Resp(200, json.dumps({"data": {"taskId": TASK}}).encode())
        return _Resp(200, json.dumps({"data": {"id": TASK, "status": "done"}}).encode())
    _install_http(monkeypatch, responder_fail_download)
    transport2 = finance.PaidStorageDownloadTransport(TOKEN)
    lifecycle2 = transport2.create_task(*PERIOD)
    transport2.wait_for_task_done(lifecycle2)
    with pytest.raises(finance.PaidStorageTransportError, match="download_failed:500"):
        transport2.download_task(lifecycle2)


def test_a1_13_timeout_and_transport_errors_never_produce_completed_traversal(monkeypatch):
    _scripted(monkeypatch, raise_on="/tasks/")
    transport = finance.PaidStorageDownloadTransport(TOKEN)
    lifecycle = transport.create_task(*PERIOD)
    with pytest.raises(TimeoutError):
        transport.wait_for_task_done(lifecycle, max_polls=1)
    with pytest.raises(finance.PaidStorageTransportError, match="lifecycle_not_done"):
        transport.download_task(lifecycle)

    class _Provider:
        def get_token(self, *, purpose="finance"):
            return TOKEN

    class _FinanceTransport:
        def fetch_page(self, report_id, cursor):
            return 204, None

    def timeout_responder(url, headers):
        raise TimeoutError("synthetic network failure")

    _install_http(monkeypatch, timeout_responder)
    production_transport = finance.PaidStorageDownloadTransport(TOKEN)
    view = service.run_finance_overview(
        2, PERIOD[0], PERIOD[1],
        credential_provider=_Provider(),
        transport=_FinanceTransport(),
        paid_storage_period=PERIOD,
        paid_storage_transport=production_transport,
    )
    assert view["storage_state"] == "unavailable"
    assert view["storage_actual"] is None
    assert view["storage_completeness"]["completeness_reason"] == (
        "paid_storage_fetch_failed:TimeoutError"
    )
    assert view["storage_completeness"]["terminal_transport_provenance_verified"] is False


def test_a1_14_offline_test_transport_still_tests_valid_scenarios():
    rows = [_api_row(1, 3.25), _api_row(2, 1.75)]

    def responder(url, method, headers):
        if "?" in url and finance.STORAGE_CREATE_ENDPOINT in url:
            return 200, json.dumps({"data": {"taskId": TASK}}).encode(), "application/json"
        if url.endswith("/status"):
            return 200, json.dumps({
                "data": {"id": TASK, "status": "done"}
            }).encode(), "application/json"
        return 200, _api_body(rows), "application/json"

    fake = offline.OfflinePaidStorageLifecycleTransport(responder)
    lifecycle = fake.create_task(*PERIOD)
    fake.wait_for_task_done(lifecycle)
    receipt = fake.download_task(lifecycle)
    traversal = finance.build_storage_traversal_from_receipt(
        receipt, period_start=PERIOD[0], period_end=PERIOD[1]
    )
    assert traversal.completeness_state == "partial"
    assert finance.storage_validation(traversal)["observed_storage_sum"] == Decimal("5.00")
    assert finance.storage_validation(traversal)[
        "terminal_transport_provenance_verified"
    ] is False
    assert len(fake.calls) == 3


def test_a1_15_production_happy_path_offline_http_harness(monkeypatch):
    transport, lifecycle, calls = _done_lifecycle(monkeypatch)
    receipt = transport.download_task(lifecycle)
    assert receipt.trust_state == finance.PRODUCTION_TRUST_STATE
    assert receipt.issuer == "production_http_transport"
    assert receipt.lifecycle_id == lifecycle.lifecycle_id
    assert receipt.create_response_sha256 == lifecycle.create_response_sha256
    assert receipt.status_response_sha256
    assert receipt.task_id == TASK
    assert len(calls) == 3
    assert all(call["client_kwargs"].get("follow_redirects") is False for call in calls)
    assert calls[0]["url"].startswith(
        finance.STORAGE_API_BASE + finance.STORAGE_CREATE_ENDPOINT + "?"
    )
    assert calls[1]["url"].endswith(f"/tasks/{TASK}/status")
    assert calls[2]["url"].endswith(f"/tasks/{TASK}/download")
    traversal = finance.build_storage_traversal_from_receipt(
        receipt, period_start=PERIOD[0], period_end=PERIOD[1]
    )
    assert traversal.completeness_state == "partial"
    facts = finance.storage_validation(traversal)
    assert facts["terminal_transport_provenance_verified"] is True
    assert facts["terminal_response_sha256"] == receipt.body_sha256
    assert facts["observed_storage_sum"] == Decimal("3.25")
    assert facts["storage_total"] is None
    assert traversal.pages[0]["transport_receipt_id"] == receipt.receipt_id
    assert TOKEN not in str(receipt.to_evidence_dict())
    assert TOKEN not in str(traversal.as_dict())


def test_a1_16_production_204_empty_is_empty_complete_only_with_lifecycle(monkeypatch):
    transport, lifecycle, _ = _done_lifecycle(
        monkeypatch, download_status=204, download_body=b""
    )
    receipt = transport.download_task(lifecycle)
    traversal = finance.build_storage_traversal_from_receipt(
        receipt, period_start=PERIOD[0], period_end=PERIOD[1]
    )
    assert traversal.completeness_state == "empty_complete"
    assert traversal.traversal_complete is True
    assert finance.storage_total(traversal) == Decimal("0")
    facts = finance.storage_validation(traversal)
    assert facts["terminal_transport_provenance_verified"] is True
    assert facts["terminal_response_sha256"] == hashlib.sha256(b"").hexdigest()


# Additional adversarial cases derived from the new architecture.

def test_a1_17_manual_lifecycle_handle_cannot_bypass_registry(monkeypatch):
    _scripted(monkeypatch)
    transport = finance.PaidStorageDownloadTransport(TOKEN)
    forged_handle = finance.PaidStorageLifecycle(
        lifecycle_id="forged-lifecycle",
        task_id=TASK,
        period_start=PERIOD[0],
        period_end=PERIOD[1],
        create_request_path=finance.STORAGE_CREATE_ENDPOINT + "?x=1",
        create_response_sha256="0" * 64,
        create_status=200,
        created_at="2026-12-15T00:00:00+00:00",
    )
    with pytest.raises(finance.PaidStorageTransportError, match="lifecycle_unverified"):
        transport.download_task(forged_handle)
    with pytest.raises(finance.PaidStorageTransportError, match="lifecycle_unverified"):
        transport.get_task_status(forged_handle)


def test_a1_18_response_url_host_mismatch_and_redirect_are_refused(monkeypatch):
    calls = _scripted(monkeypatch, download_url="https://attacker.invalid/download")
    transport = finance.PaidStorageDownloadTransport(TOKEN)
    lifecycle = transport.create_task(*PERIOD)
    transport.wait_for_task_done(lifecycle)
    with pytest.raises(finance.PaidStorageTransportError, match="response_url_mismatch"):
        transport.download_task(lifecycle)
    assert len(calls) >= 3

    calls = _scripted(monkeypatch, download_status=302, download_body=b"")
    transport = finance.PaidStorageDownloadTransport(TOKEN)
    lifecycle = transport.create_task(*PERIOD)
    transport.wait_for_task_done(lifecycle)
    with pytest.raises(finance.PaidStorageTransportError, match="redirect_refused:302"):
        transport.download_task(lifecycle)


def test_a1_19_204_nonempty_body_is_rejected(monkeypatch):
    transport, lifecycle, _ = _done_lifecycle(
        monkeypatch, download_status=204, download_body=b"unexpected"
    )
    with pytest.raises(finance.PaidStorageTransportError, match="204_body_not_empty"):
        transport.download_task(lifecycle)


def test_a1_20_status_change_after_done_blocks_download(monkeypatch):
    transport, lifecycle, _ = _create(monkeypatch, statuses=("done", "purged"))
    first = transport.get_task_status(lifecycle)
    assert first.status == "done"
    second = transport.get_task_status(lifecycle)
    assert second.status == "purged"
    with pytest.raises(finance.PaidStorageTransportError, match="lifecycle_not_done"):
        transport.download_task(lifecycle)


def test_a1_21_production_receipt_sha_mutation_fails_closed(monkeypatch):
    transport, lifecycle, _ = _done_lifecycle(monkeypatch)
    receipt = transport.download_task(lifecycle)
    forged = dataclasses.replace(receipt, body_sha256="0" * 64)
    traversal = finance.build_storage_traversal_from_receipt(
        forged, period_start=PERIOD[0], period_end=PERIOD[1]
    )
    assert traversal.completeness_state == "unavailable"
    assert "terminal_receipt_registry_mismatch" in (traversal.completeness_reason or "")
    assert finance.storage_total(traversal) is None


def test_a1_22_invalid_lifecycle_inputs_are_rejected(monkeypatch):
    _scripted(monkeypatch)
    transport = finance.PaidStorageDownloadTransport(TOKEN)
    with pytest.raises(ValueError):
        transport.create_task("2026-12-10", "2026-12-01")
    with pytest.raises(ValueError):
        transport.create_task("2026-12-01", "2026-12-20")
    with pytest.raises(finance.PaidStorageTransportError, match="lifecycle_required"):
        transport.fetch_download(TASK, period_start=PERIOD[0], period_end=PERIOD[1])
    with pytest.raises(ValueError):
        finance.PaidStorageDownloadTransport("")


# ---------------------------------------------------------------------------
# Production service-level supported path (KIR-69 evidence)
# ---------------------------------------------------------------------------

def test_a1_23_service_supported_path_uses_production_lifecycle_boundary(monkeypatch):
    class _Provider:
        def get_token(self, *, purpose="finance"):
            return TOKEN

    class _FinanceTransport:
        def fetch_page(self, report_id, cursor):
            return 204, None

    calls = _scripted(monkeypatch)
    transport = finance.PaidStorageDownloadTransport(TOKEN)
    view = service.run_finance_overview(
        2, PERIOD[0], PERIOD[1],
        credential_provider=_Provider(),
        transport=_FinanceTransport(),
        paid_storage_period=PERIOD,
        paid_storage_transport=transport,
        evidence_refs=("c03-service-supported-path",),
    )
    assert [c["url"].split("?")[0].split(finance.STORAGE_API_BASE)[-1] for c in calls] == [
        finance.STORAGE_CREATE_ENDPOINT,
        finance.STORAGE_STATUS_ENDPOINT.format(taskId=TASK),
        finance.STORAGE_ENDPOINT.format(taskId=TASK),
    ]
    assert view["storage_state"] == "partial"
    assert view["storage_actual"] is None
    assert view["storage_observed"]["amount"] == Decimal("3.25")
    assert view["storage_completeness"]["terminal_transport_provenance_verified"] is True
    assert view["storage_observed"]["is_complete_actual_total"] is False
    assert view["source_evidence_refs"] == ["c03-service-supported-path"]
    assert TOKEN not in str(view)


# ---------------------------------------------------------------------------
# A2: uint64 validation for chrtId
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("value", [0, 1, 2**64 - 1])
def test_a2_01_chrtid_accepts_uint64_boundaries(value):
    row = _decoded(_api_row(chrtId=value))
    normalized = finance.normalize_paid_storage_row(row)
    assert normalized["normalization_basis"] == finance.PAID_STORAGE_NORMALIZATION_BASIS


@pytest.mark.parametrize(
    "value",
    [-1, -2, 2**64, True, False, 1.0, 1.5, "1", None],
)
def test_a2_02_chrtid_rejects_invalid_uint64_and_types(value):
    row = _decoded(_api_row(chrtId=value))
    with pytest.raises(ValueError, match="chrtId"):
        finance.normalize_paid_storage_row(row)


def test_a2_03_neighbor_integer_fields_still_reject_bool_and_float():
    for field in ("officeId", "giId", "nmId", "barcodesCount", "palletPlaceCode"):
        with pytest.raises(ValueError, match=field):
            finance.normalize_paid_storage_row(_decoded(_api_row(**{field: True})))
        with pytest.raises(ValueError, match=field):
            finance.normalize_paid_storage_row(_decoded(_api_row(**{field: 1.5})))


def test_a2_04_int_is_not_unsigned_integer_and_bool_is_int_subclass():
    # Documentation/regression of the exact Python distinction required by A2:
    # int permits negatives; bool passes isinstance(x, int) but must be rejected.
    assert isinstance(True, int) and type(True) is bool
    assert -1 < 0 <= 2**64 - 1
    assert type(2**64) is int and 2**64 > 2**64 - 1
    with pytest.raises(ValueError, match="out_of_uint64_range"):
        finance._storage_api_uint64(-1, "chrtId")
    with pytest.raises(ValueError, match="out_of_uint64_range"):
        finance._storage_api_uint64(2**64, "chrtId")
    with pytest.raises(ValueError, match="not_integer"):
        finance._storage_api_uint64(True, "chrtId")
    with pytest.raises(ValueError, match="not_integer"):
        finance._storage_api_uint64(1.0, "chrtId")
    # Valid contract values accepted.
    finance._storage_api_uint64(0, "chrtId")
    finance._storage_api_uint64(2**64 - 1, "chrtId")


def _typed_finance():
    reports = {0: (204, None)}
    return finance.finance_view(
        lambda report_id, cursor: reports[cursor],
        2,
        PERIOD[0],
        PERIOD[1],
    )
