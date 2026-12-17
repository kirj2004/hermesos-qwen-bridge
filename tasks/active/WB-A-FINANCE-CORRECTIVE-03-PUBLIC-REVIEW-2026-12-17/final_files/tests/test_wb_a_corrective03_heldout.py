"""CORRECTIVE-03 sealed held-out tests (versioned separately from historical held-out).

Prediction: docs/session_artifacts/WB-A-FINANCE-CORRECTIVE-03-FINAL-2026-12-15/held_out/
EXE001_CORRECTIVE03_HELDOUT_PREDICTION.json (written before this source file).
Synthetic/offline only: no real credentials, no live network.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import types
from decimal import Decimal

import pytest

from operations.wizards.core import wb_finance as finance
from operations.wizards.core import wb_finance_offline as offline

TASK = "heldout-c03-task"
PERIOD = ("2026-12-08", "2026-12-14")
TOKEN = "SYNTHETIC-OFFLINE-ONLY-TOKEN"


def _api_row(day: int, price: float):
    return {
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
        "tariffFixDate": "2026-12-08",
        "tariffLowerDate": "2026-12-08",
    }


def _decoded(row):
    return json.loads(json.dumps(row), parse_float=Decimal)


class _Resp:
    def __init__(self, status_code, content=b"", headers=None, url=None):
        self.status_code = status_code
        self.content = content
        self.headers = headers or {"content-type": "application/json"}
        self.url = url


def _install_http(monkeypatch, responder):
    calls = []

    class Client:
        def __init__(self, *args, **kwargs):
            self.kwargs = kwargs

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, url, headers=None):
            calls.append((url, dict(headers or {})))
            response = responder(url)
            if response.url is None:
                response.url = url
            return response

    monkeypatch.setattr(finance, "httpx", types.SimpleNamespace(Client=Client))
    return calls


def _typed_finance():
    return finance.finance_view(
        lambda report_id, cursor: (204, None), 2, PERIOD[0], PERIOD[1]
    )


def test_c03_heldout_production_lifecycle_polling_new_processing_done_and_partial_rows(monkeypatch):
    rows = [_api_row(8, 25.50), _api_row(9, 35.50)]
    statuses = iter(("new", "processing", "done"))

    def responder(url):
        if finance.STORAGE_CREATE_ENDPOINT in url and "?" in url:
            return _Resp(200, json.dumps({"data": {"taskId": TASK}}).encode("utf-8"))
        if url.endswith("/status"):
            current = next(statuses)
            return _Resp(200, json.dumps({
                "data": {"id": TASK, "status": current}
            }).encode("utf-8"))
        return _Resp(200, json.dumps(rows, ensure_ascii=False).encode("utf-8"))

    calls = _install_http(monkeypatch, responder)
    transport = finance.PaidStorageDownloadTransport(TOKEN)
    lifecycle = transport.create_task(*PERIOD)
    status = transport.wait_for_task_done(lifecycle, max_polls=4)
    assert status.status == "done"
    receipt = transport.download_task(lifecycle)
    traversal = finance.build_storage_traversal_from_receipt(
        receipt, period_start=PERIOD[0], period_end=PERIOD[1]
    )
    assert len(calls) == 5
    assert traversal.completeness_state == "partial"
    assert traversal.traversal_complete is False
    facts = finance.storage_validation(traversal)
    assert facts["terminal_transport_provenance_verified"] is True
    assert facts["observed_storage_sum"] == Decimal("61.00")
    assert facts["storage_total"] is None
    assert TOKEN not in str(traversal.as_dict())


def test_c03_heldout_offline_fixture_204_never_empty_complete():
    def responder(url, method, headers):
        if "?" in url and finance.STORAGE_CREATE_ENDPOINT in url:
            return 200, json.dumps({"data": {"taskId": TASK}}).encode("utf-8"), "application/json"
        if url.endswith("/status"):
            return 200, json.dumps({
                "data": {"id": TASK, "status": "done"}
            }).encode("utf-8"), "application/json"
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
    assert finance.storage_total(traversal) is None
    assert finance.storage_validation(traversal)[
        "terminal_transport_provenance_verified"
    ] is False
    view = finance.finance_overview(_typed_finance(), storage_traversal=traversal)
    assert view["storage_state"] != "actual"
    assert view["storage_actual"] != Decimal("0")


def test_c03_heldout_uint64_unseen_interior_and_overflow():
    for value in (0, 2**64 - 2, 12345678901234567890):
        normalized = finance.normalize_paid_storage_row(
            _decoded(_api_row(8, 1.5) | {"chrtId": value})
        )
        assert normalized["normalization_basis"] == finance.PAID_STORAGE_NORMALIZATION_BASIS
    for value in (2**64, 2**64 + 1, "18446744073709551615", True):
        with pytest.raises(ValueError, match="chrtId"):
            finance.normalize_paid_storage_row(
                _decoded(_api_row(8, 1.5) | {"chrtId": value})
            )


def test_c03_heldout_receipt_status_sha_tamper_fails_closed(monkeypatch):
    rows = [_api_row(8, 25.50)]

    def responder(url):
        if finance.STORAGE_CREATE_ENDPOINT in url and "?" in url:
            return _Resp(200, json.dumps({"data": {"taskId": TASK}}).encode("utf-8"))
        if url.endswith("/status"):
            return _Resp(200, json.dumps({
                "data": {"id": TASK, "status": "done"}
            }).encode("utf-8"))
        return _Resp(200, json.dumps(rows, ensure_ascii=False).encode("utf-8"))

    _install_http(monkeypatch, responder)
    transport = finance.PaidStorageDownloadTransport(TOKEN)
    lifecycle = transport.create_task(*PERIOD)
    transport.wait_for_task_done(lifecycle)
    receipt = transport.download_task(lifecycle)
    tampered = dataclasses.replace(receipt, status_response_sha256="0" * 64)
    traversal = finance.build_storage_traversal_from_receipt(
        tampered, period_start=PERIOD[0], period_end=PERIOD[1]
    )
    assert traversal.completeness_state in ("partial", "unavailable")
    assert traversal.traversal_complete is False
    assert finance.storage_total(traversal) is None
    assert finance.storage_validation(traversal)[
        "terminal_transport_provenance_verified"
    ] is False
