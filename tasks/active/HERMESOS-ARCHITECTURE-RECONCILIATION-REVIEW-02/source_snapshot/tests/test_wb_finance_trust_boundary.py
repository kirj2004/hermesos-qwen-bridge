"""Targeted tests for the WB Finance production trust boundary.

These tests use synthetic values only and inject every transport.  They prove
that a receipt-backed production traversal is accepted, while a caller-built
complete traversal, an unbacked transport, a forged receipt, a modified receipt
body and an offline fixture outside the explicit offline mode fail closed.
"""

from __future__ import annotations

import json as jsonlib
import dataclasses
import hashlib
import json

import pytest

from operations.wizards.core import wb_finance as finance
from operations.wizards.core.wb_credentials import StaticCredentialProvider
from operations.wizards.services import finance_overview as service

START = "2026-12-01"
END = "2026-12-07"


def _row(rrd_id: int, **updates):
    row = {
        "reportId": 2,
        "rrdId": rrd_id,
        "dateFrom": START,
        "dateTo": END,
        "sellerOperName": "sale",
        "currency": "RUB",
        "forPay": "100",
        "retailAmount": "120",
        "ppvzSalesCommission": "18",
        "acquiringFee": "2",
        "deliveryService": "5",
        "paidStorage": None,
        "paidAcceptance": None,
        "penalty": None,
        "deduction": None,
        "additionalPayment": None,
    }
    row.update(updates)
    return row


def _issue(
    status: int,
    page,
    *,
    report_id: int = 2,
    transport_id: str = "test-finance-transport",
    trust_state: str = finance.PRODUCTION_TRUST_STATE,
    register: bool = True,
):
    content = (
        b""
        if status == 204
        else json.dumps(page, separators=(",", ":")).encode("utf-8")
    )
    return finance._issue_finance_receipt(
        transport_id=transport_id,
        report_id=report_id,
        period_start=START,
        period_end=END,
        status=status,
        body=content,
        content_type="application/json" if status == 200 else None,
        trust_state=trust_state,
        register=register,
    )


class ReceiptTransport:
    """Production-shaped transport that registers every page and terminal."""

    trust_state = finance.PRODUCTION_TRUST_STATE

    def __init__(
        self,
        pages,
        *,
        report_id: int = 2,
        transport_id: str = "test-finance-transport",
        receipts=None,
    ):
        self.pages = pages
        self.report_id = report_id
        self.transport_id = transport_id
        self.receipts = receipts or {}

    def fetch_page_receipt(self, report_id, cursor):
        status, page = self.pages[cursor]
        if (cursor, status) in self.receipts:
            receipt = self.receipts[(cursor, status)]
        else:
            receipt = _issue(
                status,
                page,
                report_id=report_id,
                transport_id=self.transport_id,
            )
        content = (
            b""
            if status == 204
            else json.dumps(page, separators=(",", ":")).encode("utf-8")
        )
        return (
            status,
            None if status == 204 else page,
            {"response_sha256": receipt.body_sha256},
            receipt,
        )


class OfflineReceiptTransport(ReceiptTransport):
    trust_state = finance.OFFLINE_FIXTURE_TRUST_STATE

    def fetch_page_receipt(self, report_id, cursor):
        status, page = self.pages[cursor]
        if (cursor, status) in self.receipts:
            receipt = self.receipts[(cursor, status)]
        else:
            receipt = _issue(
                status,
                page,
                report_id=report_id,
                transport_id=self.transport_id,
                trust_state=finance.OFFLINE_FIXTURE_TRUST_STATE,
                register=False,
            )
        content = (
            b""
            if status == 204
            else json.dumps(page, separators=(",", ":")).encode("utf-8")
        )
        return (
            status,
            None if status == 204 else page,
            {"response_sha256": receipt.body_sha256},
            receipt,
        )


def _complete_pages():
    return {
        0: (200, [_row(1)]),
        1: (200, [_row(2)]),
        2: (204, None),
    }


def test_receipted_traversal_is_complete_and_accepted():
    typed = finance.traverse_finance_report_receipted(
        ReceiptTransport(_complete_pages()).fetch_page_receipt,
        2,
        START,
        END,
    )
    assert typed.completeness_state == "complete"
    assert typed.traversal_complete is True
    assert typed.row_count == 2
    assert typed.terminal_status == 204
    assert isinstance(typed.terminal_evidence, finance.FinanceResponseReceipt)

    summary = finance.consolidated_summary(typed)
    overview = finance.finance_overview(typed)
    assert summary["traversal_complete"] is True
    assert summary["rows"] == 2
    assert overview["traversal_complete"] is True
    assert overview["terminal_evidence"]["status"] == 204
    assert overview["terminal_evidence"]["trust_state"] == finance.PRODUCTION_TRUST_STATE


def test_caller_constructed_dict_traversal_is_rejected():
    typed = finance.finance_view(
        lambda rid, cursor: (200, [_row(1)]) if cursor == 0 else (204, None),
        2,
        START,
        END,
    )
    assert typed.traversal_complete is True
    assert isinstance(typed.terminal_evidence, dict)

    summary = finance.consolidated_summary(typed)
    overview = finance.finance_overview(typed)
    assert summary["traversal_complete"] is False
    assert overview["traversal_complete"] is False
    assert summary["completeness_state"] in ("partial", "unavailable")
    assert overview["completeness_state"] in ("partial", "unavailable")
    assert "untrusted_terminal_evidence" in (
        summary["completeness_reason"] or ""
    )


def test_untrusted_transport_is_rejected_before_request():
    class Untrusted:
        trust_state = "unverified"

        def fetch_page_receipt(self, report_id, cursor):
            raise AssertionError("untrusted transport must not be called")

    view = service.run_finance_overview(
        2,
        START,
        END,
        credential_provider=StaticCredentialProvider("synthetic-token"),
        transport=Untrusted(),
    )
    assert view["completeness_state"] == "unavailable"
    assert view["completeness_reason"] == "untrusted_finance_transport"
    assert view["traversal_complete"] is False


def test_low_level_fetch_page_transport_is_rejected():
    class LegacyFetchPage:
        trust_state = finance.PRODUCTION_TRUST_STATE

        def fetch_page(self, report_id, cursor):
            return 200, [_row(1)], {}

    view = service.run_finance_overview(
        2,
        START,
        END,
        credential_provider=StaticCredentialProvider("synthetic-token"),
        transport=LegacyFetchPage(),
    )
    assert view["completeness_state"] == "unavailable"
    assert view["completeness_reason"] == "untrusted_finance_transport"


def test_offline_transport_requires_explicit_allow_offline_fixture():
    pages = {0: (200, [_row(1)]), 1: (204, None)}
    transport = OfflineReceiptTransport(pages)
    blocked = service.run_finance_overview(
        2,
        START,
        END,
        credential_provider=StaticCredentialProvider("synthetic-token"),
        transport=transport,
    )
    assert blocked["completeness_state"] == "unavailable"
    assert blocked["completeness_reason"] == "offline_fixture_not_allowed"

    allowed = service.run_finance_overview(
        2,
        START,
        END,
        credential_provider=StaticCredentialProvider("synthetic-token"),
        transport=transport,
        allow_offline_fixture=True,
    )
    assert allowed["completeness_state"] == "complete"
    assert allowed["traversal_complete"] is True
    assert allowed["rows"] == 1


def test_forged_terminal_receipt_with_wrong_report_id_is_rejected():
    pages = _complete_pages()

    class ForgedReport(ReceiptTransport):
        def fetch_page_receipt(self, report_id, cursor):
            status, page = self.pages[cursor]
            receipt = _issue(
                status,
                page,
                report_id=1,  # forged: registered for another report
                transport_id=self.transport_id,
            )
            content = (
                b""
                if status == 204
                else json.dumps(page, separators=(",", ":")).encode("utf-8")
            )
            return (
                status,
                None if status == 204 else page,
                {"response_sha256": receipt.body_sha256},
                receipt,
            )

    view = service.run_finance_overview(
        2,
        START,
        END,
        credential_provider=StaticCredentialProvider("synthetic-token"),
        transport=ForgedReport(pages),
    )
    assert view["traversal_complete"] is False
    assert view["completeness_state"] in ("partial", "unavailable")
    assert "untrusted_terminal_evidence" in (view["completeness_reason"] or "")


def test_forged_page_receipt_with_wrong_report_id_is_rejected():
    pages = _complete_pages()

    class ForgedPage(ReceiptTransport):
        def fetch_page_receipt(self, report_id, cursor):
            status, page = self.pages[cursor]
            if cursor == 0:
                receipt = _issue(
                    status,
                    page,
                    report_id=1,  # forged page receipt for another report
                    transport_id=self.transport_id,
                )
            else:
                receipt = _issue(
                    status,
                    page,
                    report_id=report_id,
                    transport_id=self.transport_id,
                )
            content = (
                b""
                if status == 204
                else json.dumps(page, separators=(",", ":")).encode("utf-8")
            )
            return (
                status,
                None if status == 204 else page,
                {"response_sha256": receipt.body_sha256},
                receipt,
            )

    view = service.run_finance_overview(
        2,
        START,
        END,
        credential_provider=StaticCredentialProvider("synthetic-token"),
        transport=ForgedPage(pages),
    )
    assert view["traversal_complete"] is False
    assert view["completeness_state"] in ("partial", "unavailable")
    assert "untrusted_terminal_evidence" in (view["completeness_reason"] or "")


def test_modified_finance_receipt_body_is_rejected():
    pages = _complete_pages()

    class ModifiedBody(ReceiptTransport):
        def fetch_page_receipt(self, report_id, cursor):
            status, page = self.pages[cursor]
            if status == 204:
                base = _issue(status, None, report_id=report_id)
                forged = dataclasses.replace(
                    base,
                    body=b"not-empty",
                    body_sha256=hashlib.sha256(b"not-empty").hexdigest(),
                    body_length=9,
                )
                return status, None, {"response_sha256": forged.body_sha256}, forged
            return super().fetch_page_receipt(report_id, cursor)

    view = service.run_finance_overview(
        2,
        START,
        END,
        credential_provider=StaticCredentialProvider("synthetic-token"),
        transport=ModifiedBody(pages),
    )
    assert view["traversal_complete"] is False
    assert view["completeness_state"] in ("partial", "unavailable")
    assert "untrusted_terminal_evidence" in (view["completeness_reason"] or "")


def test_run_finance_overview_accepts_receipted_transport():
    view = service.run_finance_overview(
        2,
        START,
        END,
        credential_provider=StaticCredentialProvider("synthetic-token"),
        transport=ReceiptTransport(_complete_pages()),
        allow_offline_fixture=False,
    )
    assert view["completeness_state"] == "complete"
    assert view["traversal_complete"] is True
    assert view["rows"] == 2
    assert view["terminal_status"] == 204
    assert view["terminal_evidence"]["status"] == 204
    assert view["terminal_evidence"]["trust_state"] == finance.PRODUCTION_TRUST_STATE
    assert "synthetic-token" not in repr(view)


class _FakeResponse:
    def __init__(self, status, content):
        self.status_code = status
        self.content = content
        self.headers = {"content-type": "application/json" if status == 200 else ""}

    def json(self):
        if self.status_code == 204:
            raise AssertionError("json should not be called for 204")
        payload = jsonlib.loads(self.content)
        if not isinstance(payload, list):
            return []
        return payload


class _FakeClient:
    def __init__(self, pages):
        self.pages = pages

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def post(self, url, headers=None, json=None):
        payload = json
        cursor = int(payload["rrdId"])
        status, page = self.pages[cursor]
        content = (
            b""
            if status == 204
            else jsonlib.dumps(page, separators=(",", ":")).encode("utf-8")
        )
        return _FakeResponse(status, content)


def test_run_finance_overview_default_transport_accepts_receipt_path(monkeypatch):
    pages = _complete_pages()
    monkeypatch.setattr(service.httpx, "Client", lambda **kwargs: _FakeClient(pages))

    view = service.run_finance_overview(
        2,
        START,
        END,
        credential_provider=StaticCredentialProvider("synthetic-token"),
        allow_offline_fixture=False,
    )
    assert view["completeness_state"] == "complete", view["completeness_reason"]
    assert view["traversal_complete"] is True
    assert view["rows"] == 2
    assert view["terminal_status"] == 204
    assert view["terminal_evidence"]["status"] == 204
    assert view["terminal_evidence"]["trust_state"] == finance.PRODUCTION_TRUST_STATE


def test_run_finance_overview_default_transport_http_500_is_not_success(monkeypatch):
    pages = {0: (500, None)}

    class _ErrorClient(_FakeClient):
        def post(self, url, headers=None, json=None):
            return _FakeResponse(500, b"")

    monkeypatch.setattr(
        service.httpx, "Client", lambda **kwargs: _ErrorClient(pages)
    )
    view = service.run_finance_overview(
        2,
        START,
        END,
        credential_provider=StaticCredentialProvider("synthetic-token"),
        allow_offline_fixture=False,
    )
    assert view["completeness_state"] in ("failed", "unavailable")
    assert view["traversal_complete"] is False
    assert view["rows"] == 0
    assert view.get("actual_total") is None


def test_receipted_empty_204_is_empty_complete():
    pages = {0: (204, None)}
    typed = finance.traverse_finance_report_receipted(
        ReceiptTransport(pages).fetch_page_receipt,
        2,
        START,
        END,
    )
    assert typed.completeness_state == "empty_complete"
    assert typed.result_kind == "empty"
    assert typed.row_count == 0
    assert finance.finance_overview(typed)["traversal_complete"] is True


def test_receipted_200_empty_intermediate_is_partial():
    pages = {0: (200, []), 1: (204, None)}
    typed = finance.traverse_finance_report_receipted(
        ReceiptTransport(pages).fetch_page_receipt,
        2,
        START,
        END,
    )
    assert typed.completeness_state == "partial"
    assert typed.traversal_complete is False
    assert "http_200_empty_not_documented_terminal" in (
        typed.completeness_reason or ""
    )
