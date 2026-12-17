"""KIR-70-CORRECTIVE-02 B1/A1 and B2/A2 adversarial tests.

Synthetic values only; no live API calls, credentials or network.  Tests cover
the trusted transport receipt boundary, forged terminal evidence, pinned
ResponsePaidStorage normalization, provenance-preserving currency/identity
semantics and the production service path to downstream Finance consumers.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
from decimal import Decimal
from pathlib import Path

import pytest
import yaml

from operations.wizards.core import wb_finance as finance
from operations.wizards.core import wb_finance_offline as offline
from operations.wizards.services import finance_overview as service

TASK = "corrective02-task"
PERIOD = ("2026-12-01", "2026-12-07")
TOKEN = "SYNTHETIC-ONLY-TOKEN-NOT-A-SECRET"
PKG = Path(__file__).resolve().parents[1] / "docs/session_artifacts" / (
    "WB-A-FINANCE-KIR70-CORRECTIVE-02-2026-12-15"
)
ORIGINAL_KIR70 = Path(__file__).resolve().parents[1] / "docs/session_artifacts" / (
    "WB-A-FINANCE-FINAL-CONSOLIDATION-2026-12-15"
)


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


def _api_body(rows):
    return json.dumps(rows, ensure_ascii=False).encode("utf-8")


def _decoded_row(row):
    return json.loads(json.dumps(row), parse_float=Decimal)


class _FakeResponse:
    def __init__(self, status_code: int, content: bytes, headers=None):
        self.status_code = status_code
        self.content = content
        self.headers = headers or {"content-type": "application/json"}


class _FakeClient:
    def __init__(self, response=None, *, error: Exception | None = None):
        self.response = response
        self.error = error
        self.calls = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def get(self, url, headers=None):
        self.calls.append((url, dict(headers or {})))
        if self.error is not None:
            raise self.error
        return self.response


def _receipt(status: int = 200, rows=None, *, body: bytes | None = None,
             task_id: str = TASK, period=PERIOD):
    """Offline fixture receipt (explicitly non-production trust state)."""
    if body is None:
        if status == 204:
            body = b""
        else:
            body = _api_body(rows if rows is not None else [_api_row()])
    receipt = offline.offline_receipt(
        status, body, task_id=task_id, period=period
    )
    return receipt, None


def _trusted_traversal(status: int = 200, rows=None, *, body: bytes | None = None):
    receipt, client = _receipt(status=status, rows=rows, body=body)
    traversal = finance.build_storage_traversal_from_receipt(
        receipt, period_start=PERIOD[0], period_end=PERIOD[1]
    )
    return traversal, receipt, client


def _typed_finance():
    return finance.finance_view(
        lambda *_: (204, None), 2, PERIOD[0], PERIOD[1]
    )


def _forged_evidence(status: int = 204, *, task_id: str = TASK, sha: str | None = None):
    digest = sha if sha is not None else hashlib.sha256(b"").hexdigest()
    return {
        "status": status,
        "documented_terminal": True,
        "contract_ref": finance.STORAGE_CONTRACT_REF,
        "task_id": task_id,
        "task_status": "done",
        "response_sha256": digest,
    }


def _forged_receipt(status: int = 204, *, task_id: str = TASK):
    body = b""
    digest = hashlib.sha256(body).hexdigest()
    return finance.StorageResponseReceipt(
        receipt_id="forged-receipt-id",
        issuer="trusted_http_transport",
        method=finance.STORAGE_METHOD,
        endpoint=finance.STORAGE_ENDPOINT,
        task_id=task_id,
        request_context={
            "http_method": "GET",
            "endpoint": finance.STORAGE_ENDPOINT,
            "path": finance.STORAGE_ENDPOINT.format(taskId=task_id),
            "task_id": task_id,
            "period_start": PERIOD[0],
            "period_end": PERIOD[1],
            "contract_ref": finance.STORAGE_CONTRACT_REF,
        },
        status=status,
        body_sha256=digest,
        body_length=0,
        content_type="application/json",
        contract_ref=finance.STORAGE_CONTRACT_REF,
        received_at="2026-12-15T19:30:00+00:00",
        body=body,
    )


# ---------------------------------------------------------------------------
# B1 / A1 — trusted terminal provenance
# ---------------------------------------------------------------------------

def test_a1_no_module_level_receipt_minting_helper_is_exposed():
    # Receipt creation stays inside the lifecycle transport; no module-level
    # minting helper and no public client_factory/base_url injection remain.
    assert not hasattr(finance, "_issue_storage_receipt")
    import inspect
    params = inspect.signature(finance.PaidStorageDownloadTransport).parameters
    assert "client_factory" not in params and "base_url" not in params


def test_b1_01_forged_mapping_with_consistent_sha_never_empty_complete():
    digest = hashlib.sha256(b"").hexdigest()
    traversal = finance.build_storage_traversal(
        [],
        period_start=PERIOD[0],
        period_end=PERIOD[1],
        terminal_evidence=_forged_evidence(204, sha=digest),
        complete=True,
        terminal_status=204,
        task_id=TASK,
        pages=[{
            "page_index": 0, "status": 204, "row_count": 0,
            "response_sha256": digest, "transport_receipt_id": "forged-page",
        }],
        row_count=0,
    )
    assert traversal.completeness_state == "unavailable"
    assert traversal.completeness_state != "empty_complete"
    assert traversal.traversal_complete is False
    assert "untrusted_terminal_evidence" in (traversal.completeness_reason or "")
    assert finance.storage_total(traversal) is None
    facts = finance.storage_validation(traversal)
    assert facts["terminal_transport_provenance_verified"] is False
    assert facts["storage_total"] is None
    assert facts["observed_sum_complete"] is False

    view = finance.finance_overview(_typed_finance(), storage_traversal=traversal)
    assert view["storage_state"] == "unavailable"
    assert view["storage_actual"] is None
    assert view["storage_actual"] != Decimal("0")
    assert view["storage_observed"]["is_complete_actual_total"] is False
    assert view["storage_observed"]["amount"] is None


def test_b1_02_fictional_task_id_and_forged_dataclass_fail_closed():
    forged = _forged_receipt(204, task_id="fictional-task-id")
    traversal = finance.build_storage_traversal_from_receipt(
        forged, period_start=PERIOD[0], period_end=PERIOD[1]
    )
    assert traversal.completeness_state == "unavailable"
    assert "untrusted_terminal_evidence" in (traversal.completeness_reason or "")
    assert finance.storage_total(traversal) is None
    assert finance.storage_validation(traversal)[
        "terminal_transport_provenance_verified"
    ] is False


def test_b1_03_hand_constructed_dataclass_with_correct_fields_is_not_provenance():
    receipt, _ = _receipt(status=204)
    forged = dataclasses.replace(receipt, receipt_id="copy-of-valid-fields")
    traversal = finance.build_storage_traversal_from_receipt(
        forged, period_start=PERIOD[0], period_end=PERIOD[1]
    )
    assert traversal.completeness_state == "unavailable"
    assert "untrusted_terminal_evidence" in (traversal.completeness_reason or "")
    assert finance.storage_total(traversal) is None


def test_b1_04_offline_fixture_or_forged_receipt_tamper_fails_closed():
    receipt, _ = _receipt(status=204)
    tampered_body = offline.offline_receipt(
        204, b"not-the-response-bytes", task_id=TASK, period=PERIOD
    )
    traversal_body = finance.build_storage_traversal_from_receipt(
        tampered_body, period_start=PERIOD[0], period_end=PERIOD[1]
    )
    assert traversal_body.completeness_state == "unavailable"
    assert "untrusted_terminal_evidence" in (
        traversal_body.completeness_reason or ""
    )
    assert finance.storage_total(traversal_body) is None

    forged = dataclasses.replace(_forged_receipt(204), body_sha256="0" * 64)
    traversal_sha = finance.build_storage_traversal_from_receipt(
        forged, period_start=PERIOD[0], period_end=PERIOD[1]
    )
    assert traversal_sha.completeness_state == "unavailable"
    assert "untrusted_terminal_evidence" in (
        traversal_sha.completeness_reason or ""
    )
    assert finance.storage_total(traversal_sha) is None
    assert receipt.trust_state == finance.OFFLINE_FIXTURE_TRUST_STATE


def test_b1_05_204_without_provenance_or_on_wrong_method_fails():
    legacy = finance.build_storage_traversal(
        [],
        period_start=PERIOD[0],
        period_end=PERIOD[1],
        terminal_evidence=_forged_evidence(204),
        complete=True,
        terminal_status=204,
        task_id=TASK,
        pages=[{
            "page_index": 0, "status": 204, "row_count": 0,
            "response_sha256": hashlib.sha256(b"").hexdigest(),
        }],
        row_count=0,
    )
    assert legacy.completeness_state == "unavailable"
    assert "untrusted_terminal_evidence" in (legacy.completeness_reason or "")
    assert finance.storage_total(legacy) is None

    wrong_method = finance.build_storage_traversal(
        [],
        period_start=PERIOD[0],
        period_end=PERIOD[1],
        terminal_evidence=_forged_evidence(204),
        complete=True,
        terminal_status=204,
        task_id=TASK,
        method="postV1SalesReportsDetailedReportId",
        endpoint="/api/v1/salesReports/detailed/{reportId}",
        api_family="finance-api",
        source="postV1SalesReportsDetailedReportId",
        pages=[{
            "page_index": 0, "status": 204, "row_count": 0,
            "response_sha256": hashlib.sha256(b"").hexdigest(),
        }],
        row_count=0,
    )
    assert wrong_method.completeness_state == "unavailable"
    assert "unsupported_storage_method_terminal_contract" in (
        wrong_method.completeness_reason or ""
    )
    assert finance.storage_total(wrong_method) is None


def test_b1_06_offline_fixture_204_is_never_production_empty_complete():
    traversal, receipt, _ = _trusted_traversal(status=204)
    assert receipt.status == 204
    assert receipt.body == b""
    assert receipt.body_sha256 == hashlib.sha256(b"").hexdigest()
    assert receipt.trust_state == finance.OFFLINE_FIXTURE_TRUST_STATE
    assert traversal.completeness_state == "unavailable"
    assert traversal.completeness_state != "empty_complete"
    assert traversal.traversal_complete is False
    assert traversal.period_complete is False
    assert finance.storage_total(traversal) is None
    facts = finance.storage_validation(traversal)
    assert facts["terminal_transport_provenance_verified"] is False
    assert facts["terminal_response_sha256"] is None
    evidence_view = traversal.as_dict()["terminal_evidence"]
    assert evidence_view["trust_state"] == finance.OFFLINE_FIXTURE_TRUST_STATE
    assert evidence_view["transport_provenance"] == "offline_fixture_not_production_trusted"
    assert TOKEN not in repr(receipt)
    assert TOKEN not in str(receipt.to_evidence_dict())
    assert TOKEN not in str(traversal.as_dict())


def test_b1_07_incomplete_or_unverified_history_before_terminal_fails():
    receipt, _ = _receipt(status=204)
    no_pages = finance.build_storage_traversal(
        [],
        period_start=PERIOD[0],
        period_end=PERIOD[1],
        terminal_evidence=receipt,
        terminal_status=204,
        task_id=TASK,
        pages=[],
        row_count=0,
    )
    assert no_pages.completeness_state == "unavailable"
    assert "missing_page_history" in (no_pages.completeness_reason or "")
    assert finance.storage_total(no_pages) is None

    unverified_page = finance.build_storage_traversal(
        [],
        period_start=PERIOD[0],
        period_end=PERIOD[1],
        terminal_evidence=receipt,
        terminal_status=204,
        task_id=TASK,
        pages=[{
            "page_index": 0,
            "status": 204,
            "row_count": 0,
            "response_sha256": receipt.body_sha256,
            "transport_receipt_id": "not-this-receipt",
        }],
        row_count=0,
    )
    assert unverified_page.completeness_state == "unavailable"
    assert (
        "untrusted_terminal_evidence" in (unverified_page.completeness_reason or "")
        or "invalid_terminal_evidence" in (unverified_page.completeness_reason or "")
    )
    assert finance.storage_total(unverified_page) is None


def test_b1_08_authentic_receipt_with_mismatched_rows_fails_closed():
    receipt, _ = _receipt(status=200, rows=[_api_row(1, 10.25)])
    legacy_rows = [{
        "source_row_id": "forged-row", "currency": "RUB",
        "date": "2026-12-01", "warehouse": "synthetic",
        "warehousePrice": "10.25",
    }]
    traversal = finance.build_storage_traversal(
        legacy_rows,
        period_start=PERIOD[0],
        period_end=PERIOD[1],
        terminal_evidence=receipt,
        complete=True,
        terminal_status=200,
        task_id=TASK,
        pages=[{
            "page_index": 0, "status": 200, "row_count": 1,
            "response_sha256": receipt.body_sha256,
            "transport_receipt_id": receipt.receipt_id,
        }],
        row_count=1,
    )
    assert traversal.completeness_state == "partial"
    assert "terminal_response_rows_mismatch" not in (
        traversal.completeness_reason or ""
    )
    assert "untrusted_terminal_evidence" in (
        traversal.completeness_reason or ""
    ) or "invalid_terminal_evidence" in (
        traversal.completeness_reason or ""
    )
    assert traversal.traversal_complete is False
    assert finance.storage_total(traversal) is None
    assert finance.storage_validation(traversal)[
        "terminal_transport_provenance_verified"
    ] is False


def test_b1_09_downstream_forged_empty_is_never_actual_zero():
    forged = finance.build_storage_traversal(
        [],
        period_start=PERIOD[0],
        period_end=PERIOD[1],
        terminal_evidence=_forged_evidence(204),
        complete=True,
        terminal_status=204,
        task_id=TASK,
        pages=[],
        row_count=0,
    )
    view = finance.finance_overview(_typed_finance(), storage_traversal=forged)
    assert view["storage_state"] == "unavailable"
    assert view["storage_actual"] is None
    assert view["storage_actual"] != Decimal("0")
    assert view["storage_observed"] is not None
    assert view["storage_observed"]["amount"] is None
    assert view["storage_observed"]["is_complete_actual_total"] is False
    assert view["storage_completeness"]["terminal_transport_provenance_verified"] is False


def test_b1_10_offline_204_never_reaches_actual_zero():
    traversal, _, _ = _trusted_traversal(status=204)
    view = finance.finance_overview(_typed_finance(), storage_traversal=traversal)
    assert view["storage_state"] == "unavailable"
    assert view["storage_state"] != "actual"
    assert view["storage_actual"] is None
    assert view["storage_actual"] != Decimal("0")
    assert view["storage_completeness"]["terminal_transport_provenance_verified"] is False
    assert view["storage_observed"]["is_complete_actual_total"] is False


# ---------------------------------------------------------------------------
# B2 / A2 — pinned API schema normalization and production path
# ---------------------------------------------------------------------------

def test_b2_01_pinned_schema_23_fields_and_exact_fixture():
    spec_path = (
        ORIGINAL_KIR70
        / "sources/wb_openapi_2026-12-15/12-reports.yaml"
    )
    spec = yaml.safe_load(spec_path.read_text(encoding="utf-8"))
    schema = spec["components"]["schemas"]["ResponsePaidStorage"]
    assert schema["type"] == "array"
    props = schema["items"]["properties"]
    required = tuple(schema["items"]["required"])
    assert len(required) == 23
    assert required == finance.paid_storage_required_api_fields()
    assert set(required) == set(props)
    assert "currency" not in props
    assert "source_row_id" not in props
    fixture = _api_row()
    assert tuple(fixture.keys()) == required
    normalized = finance.normalize_paid_storage_row(_decoded_row(fixture))
    assert normalized["date"] == "2026-12-01"
    assert normalized["warehouse"] == "Склад WB РФ"
    assert normalized["warehousePrice"] == "7.65"


def test_b2_02_normalization_without_currency_and_source_row_id():
    traversal, receipt, _ = _trusted_traversal(
        status=200, rows=[_api_row(1, 7.65)]
    )
    assert len(traversal.rows) == 1
    row = traversal.rows[0]
    assert row["date"] == "2026-12-01"
    assert row["warehouse"] == "Склад WB РФ"
    assert row["warehousePrice"] == "7.65"
    assert row["source_row_id"] is None
    assert row["currency"] is None
    assert row["identity_basis"] == finance.PAID_STORAGE_IDENTITY_BASIS
    assert row["normalization_basis"] == finance.PAID_STORAGE_NORMALIZATION_BASIS
    assert row["currency_field_in_api_contract"] is False
    assert row["api_field_provenance"] == {
        "date": "date", "warehouse": "warehouse",
        "warehousePrice": "warehousePrice",
        "source_row_id": None, "currency": None,
    }
    assert traversal.completeness_state == "partial"
    assert finance.storage_total(traversal) is None
    facts = finance.storage_validation(traversal)
    assert facts["observed_storage_sum"] == Decimal("7.65")
    assert facts["observed_sum_complete"] is False
    assert facts["storage_total"] is None
    assert facts["api_currency_fact"] is None
    assert facts["currency"] == "RUB"
    assert facts["currency_basis"] == finance.STORAGE_CURRENCY_BASIS
    assert facts["currency_field_in_api_contract"] is False
    assert facts["row_identity_available"] is False
    assert facts["row_identity_basis"] == finance.PAID_STORAGE_IDENTITY_BASIS
    assert facts["normalization_basis"] == finance.PAID_STORAGE_NORMALIZATION_BASIS
    assert facts["terminal_transport_provenance_verified"] is False
    assert receipt.trust_state == finance.OFFLINE_FIXTURE_TRUST_STATE
    reason = traversal.completeness_reason or ""
    assert "storage_api_contract_lacks_period_coverage_evidence" in reason
    assert "storage_api_contract_lacks_stable_row_identity" in reason
    assert "storage_currency_is_external_assumption_not_api_fact" in reason
    view = finance.finance_overview(_typed_finance(), storage_traversal=traversal)
    assert view["storage_state"] == "partial"
    assert view["storage_actual"] is None
    assert view["storage_observed"]["amount"] == Decimal("7.65")
    assert view["storage_observed"]["is_complete_actual_total"] is False
    assert view["storage_observed"]["api_currency_fact"] is None


def test_b2_03_normalization_map_and_csv_have_source_field_and_rule():
    rules = {row["canonical_field"]: row for row in finance.paid_storage_normalization_map()}
    assert set(rules) == {"date", "warehouse", "warehousePrice", "source_row_id", "currency"}
    assert rules["date"]["api_source_field"] == "date"
    assert rules["warehouse"]["api_source_field"] == "warehouse"
    assert rules["warehousePrice"]["api_source_field"] == "warehousePrice"
    assert rules["source_row_id"]["api_source_field"].startswith("<absent")
    assert rules["currency"]["api_source_field"].startswith("<absent")
    assert rules["currency"]["provenance_class"] == "external_assumption_only"
    for rule in rules.values():
        assert rule["rule"].strip()
    csv_path = PKG / "B2_API_NORMALIZATION_MAP.csv"
    assert csv_path.exists()
    text = csv_path.read_text(encoding="utf-8")
    for name in ("date", "warehouse", "warehousePrice", "source_row_id", "currency"):
        assert name in text
    assert "ResponsePaidStorage" in text


def test_b2_04_missing_fields_float_and_fabricated_metadata_rejected():
    raw = _api_row()
    missing = dict(raw)
    missing.pop("warehouse")
    with pytest.raises(ValueError, match="missing_required_fields"):
        finance.normalize_paid_storage_row(_decoded_row(missing))

    float_row = dict(raw)
    float_row["warehousePrice"] = 7.65
    with pytest.raises(ValueError, match="not_number"):
        finance.normalize_paid_storage_row(float_row)

    normalized = finance.normalize_paid_storage_row(_decoded_row(raw))
    fabricated_currency = dict(normalized, currency="RUB")
    with pytest.raises(ValueError, match="fabricated_currency"):
        finance.build_storage_traversal(
            [fabricated_currency], period_start=PERIOD[0], period_end=PERIOD[1],
            terminal_evidence=None, terminal_status=200, task_id=TASK,
        )
    fabricated_id = dict(normalized, source_row_id="synthetic-id")
    with pytest.raises(ValueError, match="fabricated_identity"):
        finance.build_storage_traversal(
            [fabricated_id], period_start=PERIOD[0], period_end=PERIOD[1],
            terminal_evidence=None, terminal_status=200, task_id=TASK,
        )
    missing_provenance = dict(normalized)
    missing_provenance.pop("api_field_provenance")
    with pytest.raises(ValueError, match="missing_provenance"):
        finance.build_storage_traversal(
            [missing_provenance], period_start=PERIOD[0], period_end=PERIOD[1],
            terminal_evidence=None, terminal_status=200, task_id=TASK,
        )


def test_b2_05_observed_sum_separate_from_actual_total():
    rows = [
        _api_row(day, 5.5 if day == 1 else 0)
        for day in range(1, 8)
    ]
    traversal, receipt, _ = _trusted_traversal(status=200, rows=rows)
    assert traversal.completeness_state == "partial"
    assert traversal.completeness_state != "complete"
    assert finance.storage_total(traversal) is None
    facts = finance.storage_validation(traversal)
    assert facts["row_count"] == 7
    assert facts["observed_storage_sum"] == Decimal("5.5")
    assert facts["observed_sum_complete"] is False
    assert facts["storage_total"] is None
    assert facts["terminal_transport_provenance_verified"] is False
    assert receipt.trust_state == finance.OFFLINE_FIXTURE_TRUST_STATE
    view = finance.finance_overview(_typed_finance(), storage_traversal=traversal)
    assert view["storage_state"] == "partial"
    assert view["storage_actual"] is None
    assert view["storage_observed"]["amount"] == Decimal("5.5")
    assert view["storage_observed"]["amount_status"] == (
        "partial_observed_not_complete_actual_total"
    )
    assert view["storage_observed"]["is_complete_actual_total"] is False
    assert view["storage_completeness"]["normalization_basis"] == (
        finance.PAID_STORAGE_NORMALIZATION_BASIS
    )


def test_b2_06_production_service_path_api_response_to_finance_result():
    rows = [
        _api_row(1, 3.25),
        _api_row(2, 1.75),
    ]

    class _FinanceTransport:
        def fetch_page(self, report_id, cursor):
            return 204, None

    class _Provider:
        def get_token(self, *, purpose="finance"):
            return TOKEN

    create_body = json.dumps({"data": {"taskId": TASK}}).encode("utf-8")
    status_body = json.dumps({
        "data": {"id": TASK, "status": "done"}
    }).encode("utf-8")

    def responder(url, method, headers):
        assert method == "GET"
        assert headers["Authorization"]
        assert "x-readonly-method" in headers
        if finance.STORAGE_CREATE_ENDPOINT in url and "?" in url:
            return 200, create_body, "application/json"
        if url.endswith(f"/tasks/{TASK}/status"):
            return 200, status_body, "application/json"
        if url.endswith(f"/tasks/{TASK}/download"):
            return 200, _api_body(rows), "application/json"
        raise AssertionError(f"unexpected url {url}")

    storage_transport = offline.OfflinePaidStorageLifecycleTransport(responder)
    view = service.run_finance_overview(
        2, PERIOD[0], PERIOD[1],
        credential_provider=_Provider(),
        transport=_FinanceTransport(),
        paid_storage_period=PERIOD,
        paid_storage_transport=storage_transport,
        evidence_refs=("synthetic-production-path",),
    )
    assert len(storage_transport.calls) == 3
    assert storage_transport.calls[0]["url"].startswith(
        finance.STORAGE_API_BASE + finance.STORAGE_CREATE_ENDPOINT + "?"
    )
    assert storage_transport.calls[1]["url"].endswith(f"/tasks/{TASK}/status")
    assert storage_transport.calls[2]["url"].endswith(f"/tasks/{TASK}/download")
    assert view["storage_state"] == "partial"
    assert view["storage_actual"] is None
    assert view["storage_actual"] != Decimal("5.00")
    assert view["storage_observed"]["amount"] == Decimal("5.00")
    assert view["storage_observed"]["is_complete_actual_total"] is False
    assert view["storage_observed"]["api_currency_fact"] is None
    assert view["storage_observed"]["row_identity_available"] is False
    completeness = view["storage_completeness"]
    # Offline fixture transport is explicitly NOT production provenance.
    assert completeness["terminal_transport_provenance_verified"] is False
    assert completeness["normalization_basis"] == finance.PAID_STORAGE_NORMALIZATION_BASIS
    assert completeness["row_identity_basis"] == finance.PAID_STORAGE_IDENTITY_BASIS
    assert completeness["api_currency_fact"] is None
    assert completeness["currency_field_in_api_contract"] is False
    assert "storage_api_contract_lacks_period_coverage_evidence" in (
        completeness["completeness_reason"] or ""
    )
    assert "storage_api_contract_lacks_stable_row_identity" in (
        completeness["completeness_reason"] or ""
    )
    assert "source_evidence_refs" in view
    assert view["source_evidence_refs"] == ["synthetic-production-path"]
    assert TOKEN not in str(completeness)


def test_b2_07_raw_api_rows_cannot_bypass_normalization_to_actual_total():
    raw_rows = [_api_row(1, 7.65)]
    with pytest.raises(ValueError):
        finance.build_storage_traversal(
            raw_rows,
            period_start=PERIOD[0],
            period_end=PERIOD[1],
            terminal_evidence=None,
            terminal_status=200,
            task_id=TASK,
        )
    with pytest.raises(ValueError):
        finance.storage_total(raw_rows)

    forged = finance.StorageTraversal(
        period_start=PERIOD[0],
        period_end=PERIOD[1],
        rows=tuple(raw_rows),
        pages=(),
        terminal_status=200,
        terminal_evidence=None,
        currency="RUB",
        source=finance.STORAGE_METHOD,
        api_family=finance.STORAGE_FAMILY,
        method=finance.STORAGE_METHOD,
        endpoint=finance.STORAGE_ENDPOINT,
        task_id=TASK,
        completeness_state="complete",
        completeness_reason=None,
        result_kind="actual",
        traversal_complete=True,
        row_count=1,
    )
    validation = finance.storage_validation(forged)
    assert validation["completeness_state"] in ("partial", "unavailable")
    assert validation["storage_total"] is None
    with pytest.raises(ValueError):
        finance.storage_total(forged)


def test_b2_08_service_fetch_failure_is_unavailable_not_actual_zero():
    class _FinanceTransport:
        def fetch_page(self, report_id, cursor):
            return 204, None

    class _Provider:
        def get_token(self, *, purpose="finance"):
            return TOKEN

    def failing_responder(url, method, headers):
        raise TimeoutError("synthetic timeout")

    storage_transport = offline.OfflinePaidStorageLifecycleTransport(failing_responder)
    view = service.run_finance_overview(
        2, PERIOD[0], PERIOD[1],
        credential_provider=_Provider(),
        transport=_FinanceTransport(),
        paid_storage_period=PERIOD,
        paid_storage_transport=storage_transport,
    )
    assert view["storage_state"] == "unavailable"
    assert view["storage_actual"] is None
    assert view["storage_actual"] != Decimal("0")
    assert view["storage_completeness"]["completeness_reason"] == (
        "paid_storage_fetch_failed:TimeoutError"
    )
    assert view["storage_completeness"]["terminal_transport_provenance_verified"] is False
