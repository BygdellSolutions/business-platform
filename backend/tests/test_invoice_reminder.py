"""A payment reminder: the same invoice (its frozen PDF) emailed again with a new date to pay by and the organization's fee, only while something
is still owed, with the fee never above what the organization set (itself capped at the legal 60)."""

import base64
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import rate_limit
from app.core.org_time import today_in
from app.modules.invoicing.models import InvoiceEmail
from tests.invoicing_support import INVOICES, Two
from tests.pdf_support import pdf_text
from tests.test_invoice_email import FakeProvider, issued

ORG = "/api/organization"


@pytest.fixture(autouse=True)
def fresh_limits():
    rate_limit.reset()
    yield
    rate_limit.reset()


def tomorrow() -> str:
    return str(today_in(None) + timedelta(days=7))


def remind(client: TestClient, headers, invoice, **body):
    return client.post(f"{INVOICES}/{invoice['id']}/email", json={"to": "kund@example.test", "reminder_due_date": tomorrow(), **body}, headers=headers)


def test_the_fee_setting_is_zero_to_the_legal_maximum(client: TestClient, db_session: Session):
    two = Two(db_session)
    assert client.get(ORG, headers=two.a).json()["reminder_fee"] == "0.00"
    assert client.patch(ORG, json={"reminder_fee": "60"}, headers=two.a).json()["reminder_fee"] == "60.00"
    for bad in ("60.01", "61", None, "-1"):
        assert client.patch(ORG, json={"reminder_fee": bad}, headers=two.a).status_code == 422, bad


def test_the_date_starts_from_the_organizations_reminder_days(client: TestClient, db_session: Session):
    two = Two(db_session)
    assert client.get(ORG, headers=two.a).json()["reminder_days"] == 10
    assert client.patch(ORG, json={"reminder_days": 30}, headers=two.a).json()["reminder_days"] == 30
    for bad in (0, 91, None):
        assert client.patch(ORG, json={"reminder_days": bad}, headers=two.a).status_code == 422, bad
    invoice = issued(db_session, client, two.a, two.a_org, customer=two.a_customer)
    draft = client.get(f"{INVOICES}/{invoice['id']}/reminder-draft", headers=two.a).json()
    assert draft["due_date"] == str(today_in(None) + timedelta(days=30))


def test_a_reminder_is_the_same_invoice_with_the_new_date_and_the_fee(client: TestClient, db_session: Session, monkeypatch):
    two = Two(db_session)
    client.patch(ORG, json={"reminder_fee": "60"}, headers=two.a)
    invoice = issued(db_session, client, two.a, two.a_org, customer=two.a_customer)
    provider = FakeProvider(monkeypatch)

    draft = client.get(f"{INVOICES}/{invoice['id']}/reminder-draft", headers=two.a).json()
    assert draft["fee"] == "60.00" and draft["max_fee"] == "60.00" and draft["outstanding"] == invoice["gross_amount"]

    response = remind(client, two.a, invoice, reminder_fee="40.00")

    assert response.status_code == 201, response.text
    assert response.json()["reminder_due_date"] == tomorrow() and response.json()["reminder_fee"] == "40.00"
    (_, _, body) = provider.sent[0]
    assert body["subject"] in (f"Påminnelse för faktura {invoice['number_text']}", f"Reminder for invoice {invoice['number_text']}")
    assert tomorrow() in body["text"] and ("40,00" in body["text"] or "40.00" in body["text"])
    for original in (invoice["number_text"], invoice["invoice_date"], invoice["due_date"], invoice["gross_amount"].split(".")[0]):
        if original is None:  # an invoice with no due date prints "-"
            continue
        assert original in body["text"].replace(" ", ""), original  # the original invoice data
    assert str(today_in(None)) in body["text"]  # and the day it was sent
    [attachment] = body["attachments"]
    assert attachment["filename"].startswith("reminder-") and attachment["type"] == "application/pdf"
    sent_pdf = base64.b64decode(attachment["content"])
    text = " ".join(pdf_text(sent_pdf).split())
    # A NEW document: the reminder, with the invoice's own data, the fee, the total and the new date
    assert "Payment reminder" in text or "Påminnelse" in text
    assert f"{today_in(None)}" in text and tomorrow() in text and invoice["number_text"] in text
    assert "40.00" in text or "40,00" in text
    assert invoice["gross_amount"].split(".")[0].replace(" ", "") in text.replace(" ", "")
    # The invoice's own PDF is untouched: it is still the plain invoice
    original = client.get(f"{INVOICES}/{invoice['id']}/pdf", headers=two.a).content
    assert original != sent_pdf and "reminder" not in pdf_text(original).lower() and "påminnelse" not in pdf_text(original).lower()
    row = db_session.scalars(select(InvoiceEmail).where(InvoiceEmail.invoice_id == invoice["id"])).one()
    assert str(row.reminder_due_date) == tomorrow() and str(row.reminder_fee) == "40.00"


def test_every_reminder_pdf_is_kept_and_downloads_as_sent_while_others_cannot_read_it(client: TestClient, db_session: Session, monkeypatch):
    two = Two(db_session)
    invoice = issued(db_session, client, two.a, two.a_org, customer=two.a_customer)
    provider = FakeProvider(monkeypatch)

    sent = remind(client, two.a, invoice, reminder_fee="0").json()
    plain = client.post(f"{INVOICES}/{invoice['id']}/email", json={"to": "kund@example.test"}, headers=two.a).json()
    listed = {row["id"]: row for row in client.get(f"{INVOICES}/{invoice['id']}/emails", headers=two.a).json()}
    assert listed[sent["id"]]["has_pdf"] is True and listed[plain["id"]]["has_pdf"] is False

    download = client.get(f"{INVOICES}/{invoice['id']}/emails/{sent['id']}/pdf", headers=two.a)
    assert download.status_code == 200 and download.headers["content-type"] == "application/pdf"
    assert 'filename="reminder-' in download.headers["content-disposition"]
    assert download.content == base64.b64decode(provider.sent[0][2]["attachments"][0]["content"])  # exactly what was sent
    assert "Payment reminder" in pdf_text(download.content) or "Påminnelse" in pdf_text(download.content)

    # An ordinary invoice email has no reminder PDF; another organization and a random id see the same 404.
    assert client.get(f"{INVOICES}/{invoice['id']}/emails/{plain['id']}/pdf", headers=two.a).status_code == 404
    assert client.get(f"{INVOICES}/{invoice['id']}/emails/{sent['id']}/pdf", headers=two.b).status_code == 404
    assert client.get(f"{INVOICES}/{invoice['id']}/emails/00000000-0000-4000-8000-000000000000/pdf", headers=two.a).status_code == 404


def test_a_stored_reminder_pdf_can_never_be_changed_or_deleted(client: TestClient, db_session: Session, monkeypatch):
    from sqlalchemy import text
    from sqlalchemy.exc import DBAPIError

    two = Two(db_session)
    invoice = issued(db_session, client, two.a, two.a_org, customer=two.a_customer)
    FakeProvider(monkeypatch)
    assert remind(client, two.a, invoice).status_code == 201
    assert db_session.execute(text("SELECT count(*) FROM invoice_reminder_pdfs")).scalar() == 1
    for statement in ("UPDATE invoice_reminder_pdfs SET renderer = 'x'", "DELETE FROM invoice_reminder_pdfs"):
        with pytest.raises(DBAPIError, match="never changed or deleted"), db_session.begin_nested():
            db_session.execute(text(statement))


def test_the_fee_starts_at_the_organizations_but_may_be_anything_up_to_the_legal_maximum(client: TestClient, db_session: Session, monkeypatch):
    two = Two(db_session)
    client.patch(ORG, json={"reminder_fee": "50"}, headers=two.a)
    invoice = issued(db_session, client, two.a, two.a_org, customer=two.a_customer)
    FakeProvider(monkeypatch)

    assert remind(client, two.a, invoice, reminder_fee="60.01").status_code == 422
    assert remind(client, two.a, invoice).json()["reminder_fee"] == "50.00"
    assert remind(client, two.a, invoice, reminder_fee="60").json()["reminder_fee"] == "60.00"  # above the setting, within the law
    assert remind(client, two.a, invoice, reminder_fee="0").json()["reminder_fee"] == "0.00"  # waived


def test_a_reminder_needs_a_date_today_or_later_and_a_fee_needs_a_date(client: TestClient, db_session: Session, monkeypatch):
    two = Two(db_session)
    invoice = issued(db_session, client, two.a, two.a_org, customer=two.a_customer)
    provider = FakeProvider(monkeypatch)

    assert remind(client, two.a, invoice, reminder_due_date=str(today_in(None) - timedelta(days=1))).status_code == 422
    assert client.post(f"{INVOICES}/{invoice['id']}/email", json={"to": "kund@example.test", "reminder_fee": "10"}, headers=two.a).status_code == 422
    assert provider.sent == []


def test_nothing_is_reminded_once_it_is_paid(client: TestClient, db_session: Session, monkeypatch):
    two = Two(db_session)
    invoice = issued(db_session, client, two.a, two.a_org, customer=two.a_customer)
    provider = FakeProvider(monkeypatch)
    paid = client.post(f"{INVOICES}/{invoice['id']}/payments", json={"amount": invoice["gross_amount"], "paid_on": str(today_in(None)), "method": "bankgiro"}, headers=two.a)
    assert paid.status_code == 201, paid.text

    assert remind(client, two.a, invoice).status_code == 409
    assert provider.sent == []


def test_another_organization_cannot_remind_or_read_the_draft(client: TestClient, db_session: Session, monkeypatch):
    two = Two(db_session)
    invoice = issued(db_session, client, two.a, two.a_org, customer=two.a_customer)
    provider = FakeProvider(monkeypatch)

    assert remind(client, two.b, invoice).status_code == 404
    assert client.get(f"{INVOICES}/{invoice['id']}/reminder-draft", headers=two.b).status_code == 404
    assert provider.sent == []
