"""Emailing a finalized journal entry's PDF to the horse's owner: a deliberate, logged send of one entry, with who may do it and that nothing
reaches another organization or leaves a draft.
"""

import base64
import hashlib
import urllib.error
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import rate_limit
from app.core.config import settings
from app.models import AuditEvent, Role
from app.modules.equine.models import JournalEmail
from tests.factories import add_member, make_customer, make_horse, make_org, make_user
from tests.pdf_support import pdf_text
from tests.test_invoice_email import RECORDED_THEN_SENT, FakeProvider, dies_while_sending
from tests.test_journal_pdf import LEFT, _entry, _person, _url

GOOD = {"note": "Ring om hon haltar igen."}


@pytest.fixture(autouse=True)
def fresh_limits():
    rate_limit.reset()
    yield
    rate_limit.reset()


@pytest.fixture
def world(db_session: Session):
    org = make_org(db_session, name="Kalle Hästterapi", timezone="Europe/Stockholm")
    anna = make_customer(db_session, org, "Anna Andersson", email="anna@example.test")
    horse = make_horse(db_session, org, "Kalle", owner=anna)
    people = {role.value: _person(db_session, org, role, f"{role.value.title()} Person") for role in Role}
    return org, horse, people


def _send(client: TestClient, horse, entry, headers, body=None):
    return client.post(_url(horse, entry, "/email"), json=GOOD if body is None else body, headers=headers)


def _final(client: TestClient, horse, people, **body):
    return _entry(client, horse, people["employee"], **{"body": "Stel i vänster bog.", "marks": [LEFT], "visit_at": "2026-12-20T13:30:00Z", **body})


def test_the_pdf_goes_as_an_attachment_from_the_organization_without_the_journal_text_in_the_mail(client: TestClient, db_session: Session, world, monkeypatch):
    org, horse, people = world
    entry = _final(client, horse, people)
    provider = FakeProvider(monkeypatch)

    response = _send(client, horse, entry, people["owner"])  # anyone who uses the journal may send any finalized entry

    assert response.status_code == 201, response.text
    (_, headers, body) = provider.sent[0]
    assert headers["Authorization"] == "Bearer secret-token-value"
    assert body["from"] == {"address": "kalle-hastterapi@journal.bygdell.solutions", "name": "Kalle Hästterapi"}
    assert body["to"] == ["anna@example.test"] and body["subject"] == f"Journalanteckning nr {entry['number']} för Kalle"
    [attachment] = body["attachments"]
    assert attachment["type"] == "application/pdf" and attachment["filename"] == f"Journalanteckning nr {entry['number']} - Kalle.pdf"
    pdf = base64.b64decode(attachment["content"])
    assert "Stel i vänster bog." in pdf_text(pdf) and "Kalle" in pdf_text(pdf)  # the journal text is in the PDF ...
    text = body["text"]
    assert "Stel i vänster bog." not in text  # ... and not in the mail
    assert "Ring om hon haltar igen." in text and "2026-12-20" in text and "Kalle Hästterapi" in text

    row = db_session.scalars(select(JournalEmail)).one()
    assert (row.status, row.to_email, row.entry_id.hex) == ("sent", "anna@example.test", entry["id"].replace("-", ""))
    assert row.pdf_sha256 == hashlib.sha256(pdf).hexdigest()  # the log keeps the hash of what was attached, never the text
    assert response.json()["sent_by_name"] == "Owner Person" and response.json()["status"] == "sent"
    event = db_session.scalars(select(AuditEvent).where(AuditEvent.entity_id == row.entry_id, AuditEvent.action == "emailed_to_owner")).one()
    assert event.changes["to"]["to"] == "anna@example.test" and "Stel i vänster bog." not in str(event.changes)


def test_the_text_is_in_the_documents_language(client: TestClient, db_session: Session, world, monkeypatch):
    org, horse, people = world
    entry = _final(client, horse, people)
    provider = FakeProvider(monkeypatch)
    client.patch("/api/organization", json={"document_language": "en"}, headers=people["owner"])
    _send(client, horse, entry, people["owner"])
    english = provider.sent[0][2]
    assert english["subject"] == f"Journal entry no. {entry['number']} for Kalle" and "Here is journal entry" in english["text"]


def test_replies_go_to_the_organization_else_to_the_person_who_sent_it(client: TestClient, db_session: Session, world, monkeypatch):
    org, horse, people = world
    entry = _final(client, horse, people)
    provider = FakeProvider(monkeypatch)
    _send(client, horse, entry, people["owner"])
    assert provider.sent[0][2]["reply_to"].endswith("@tests.invalid")
    client.patch("/api/organization", json={"email": "kontor@kalle.example"}, headers=people["owner"])
    _send(client, horse, entry, people["owner"])
    assert provider.sent[1][2]["reply_to"] == "kontor@kalle.example"


def test_the_draft_has_the_owners_address_and_none_when_the_owner_has_none(client: TestClient, db_session: Session, world):
    org, horse, people = world
    entry = _final(client, horse, people)
    draft = client.get(_url(horse, entry, "/email-draft"), headers=people["employee"]).json()
    assert draft == {"to": "anna@example.test", "subject": f"Journalanteckning nr {entry['number']} för Kalle", "owner_name": "Anna Andersson"}
    nobody = make_customer(db_session, org, "Umeå HK", email=None)
    other = make_horse(db_session, org, "Pelle", owner=nobody)
    pelle = _entry(client, other, people["employee"], body="x")
    assert client.get(_url(other, pelle, "/email-draft"), headers=people["employee"]).json()["to"] == ""


def test_the_log_lists_every_attempt_newest_first(client: TestClient, db_session: Session, world, monkeypatch):
    org, horse, people = world
    entry = _final(client, horse, people)
    FakeProvider(monkeypatch)
    _send(client, horse, entry, people["owner"], {"subject": "first"})
    _send(client, horse, entry, people["admin"], {"subject": "second"})
    first = db_session.scalars(select(JournalEmail).where(JournalEmail.subject == "first")).one()
    first.created_at = first.created_at - timedelta(minutes=1)  # the test's one transaction gives both rows the same now()
    db_session.flush()
    rows = client.get(_url(horse, entry, "/emails"), headers=people["employee"]).json()
    assert [row["subject"] for row in rows] == ["second", "first"]
    assert [row["sent_by_name"] for row in rows] == ["Admin Person", "Owner Person"]
    assert set(rows[0]) == {"id", "to_email", "subject", "note", "status", "error", "created_at", "sent_by_name"}  # no PDF, no text


@pytest.mark.parametrize(
    "outcome, code",
    [(urllib.error.HTTPError("u", 401, "no", {}, None), "unauthorized"), (urllib.error.URLError("down"), "unavailable")],
)
def test_a_failed_send_is_kept_and_reported(client: TestClient, db_session: Session, world, monkeypatch, outcome, code):
    org, horse, people = world
    entry = _final(client, horse, people)
    FakeProvider(monkeypatch, outcome)
    response = _send(client, horse, entry, people["owner"])
    assert response.status_code == 201 and (response.json()["status"], response.json()["error"]) == ("failed", code)
    assert "secret-token-value" not in response.text
    assert db_session.scalars(select(AuditEvent).where(AuditEvent.action == "email_failed", AuditEvent.entity_id == db_session.scalars(select(JournalEmail)).one().entry_id)).one()


def test_with_no_provider_the_person_is_told_it_was_not_sent(client: TestClient, db_session: Session, world):
    org, horse, people = world
    response = _send(client, horse, _final(client, horse, people), people["owner"])
    assert (response.json()["status"], response.json()["error"]) == ("failed", "not_configured")


# --- what is refused ---------------------------------------------------------------------------------------------------------------


def test_a_draft_cannot_be_emailed(client: TestClient, db_session: Session, world, monkeypatch):
    org, horse, people = world
    draft = _entry(client, horse, people["owner"], final=False, body="Not finished.")
    provider = FakeProvider(monkeypatch)
    for call in (_send(client, horse, draft, people["owner"]), client.get(_url(horse, draft, "/email-draft"), headers=people["owner"])):
        assert call.status_code == 409 and call.json()["detail"]["code"] == "journal_entry_not_final"
    assert provider.sent == [] and db_session.scalars(select(JournalEmail)).all() == []


@pytest.mark.parametrize("role", ["accountant", "viewer"])
def test_roles_without_the_journal_cannot_send_see_the_draft_or_read_the_log(client: TestClient, db_session: Session, world, monkeypatch, role):
    org, horse, people = world
    entry = _final(client, horse, people)
    provider = FakeProvider(monkeypatch)
    assert _send(client, horse, entry, people[role]).status_code == 403
    assert client.get(_url(horse, entry, "/email-draft"), headers=people[role]).status_code == 403
    assert client.get(_url(horse, entry, "/emails"), headers=people[role]).status_code == 403
    assert provider.sent == []


def test_another_organization_can_neither_send_nor_read_nor_see_the_draft(client: TestClient, db_session: Session, world, monkeypatch):
    org, horse, people = world
    entry = _final(client, horse, people)
    other = make_org(db_session, name="Other Org")
    outsider = _person(db_session, other, Role.OWNER, "Outsider")
    their_horse = make_horse(db_session, other, "Kalle", owner=make_customer(db_session, other, "Anna Andersson", email="anna@example.test"))
    provider = FakeProvider(monkeypatch)
    for horse_id in (horse.id, their_horse.id):  # the entry's horse, and a horse of the outsider's own organization (the wrong horse)
        url = f"/api/horses/{horse_id}/journal/{entry['id']}"
        assert client.post(f"{url}/email", json=GOOD, headers=outsider).status_code == 404
        assert client.get(f"{url}/emails", headers=outsider).status_code == 404
        assert client.get(f"{url}/email-draft", headers=outsider).status_code == 404
    assert provider.sent == [] and db_session.scalars(select(JournalEmail)).all() == []


def test_the_entry_only_ever_goes_to_the_owners_own_address(client: TestClient, db_session: Session, world, monkeypatch):
    org, horse, people = world
    entry = _final(client, horse, people)
    provider = FakeProvider(monkeypatch)
    assert _send(client, horse, entry, people["owner"], {"to": "someone.else@example.test"}).status_code == 422  # the request cannot name a recipient
    assert provider.sent == []
    assert _send(client, horse, entry, people["owner"]).status_code == 201
    assert provider.sent[0][2]["to"] == ["anna@example.test"]


def test_an_owner_without_an_email_address_cannot_be_sent_to(client: TestClient, db_session: Session, world, monkeypatch):
    org, horse, people = world
    nobody = make_customer(db_session, org, "Umeå HK", email=None)
    other = make_horse(db_session, org, "Pelle", owner=nobody)
    entry = _final(client, other, people)
    provider = FakeProvider(monkeypatch)
    response = _send(client, other, entry, people["owner"])
    assert response.status_code == 409 and response.json()["detail"]["code"] == "owner_has_no_email"
    assert provider.sent == [] and db_session.scalars(select(JournalEmail)).all() == []


def test_a_line_break_in_the_subject_cannot_become_a_header(client: TestClient, db_session: Session, world, monkeypatch):
    org, horse, people = world
    entry = _final(client, horse, people)
    provider = FakeProvider(monkeypatch)
    _send(client, horse, entry, people["owner"], {"subject": "Hej\r\nBcc: victim@example.test"})
    body = provider.sent[0][2]
    assert "\n" not in body["subject"] and "\r" not in body["subject"] and "bcc" not in {key.lower() for key in body}


def test_journal_invoice_and_receipt_mail_share_one_daily_allowance_that_failures_count_against(client: TestClient, db_session: Session, world, monkeypatch):
    org, horse, people = world
    entry = _final(client, horse, people)
    FakeProvider(monkeypatch, urllib.error.HTTPError("u", 401, "no", {}, None))
    monkeypatch.setattr(settings, "invoice_emails_per_day", 2)
    assert [_send(client, horse, entry, people["owner"]).status_code for _ in range(2)] == [201, 201]
    third = _send(client, horse, entry, people["owner"])
    assert third.status_code == 429 and third.json()["detail"]["code"] == "rate_limited"


def test_deleting_the_organization_removes_its_journal_email_log(client: TestClient, db_session: Session, world, monkeypatch):
    from datetime import datetime, timezone

    from sqlalchemy import text

    from app.core.organization_deletion import delete_organization

    org, horse, people = world
    entry = _final(client, horse, people)
    FakeProvider(monkeypatch)
    assert _send(client, horse, entry, people["owner"]).status_code == 201
    owner_id = db_session.scalar(text("SELECT u.id FROM users u JOIN organization_users m ON m.user_id = u.id WHERE m.organization_id = :o AND m.role = 'owner'"), {"o": org.id})

    delete_organization(db_session, organization_id=org.id, actor_user_id=owner_id, confirm_name=org.name, now=datetime.now(timezone.utc), source=None)

    assert db_session.scalar(text("SELECT count(*) FROM journal_emails WHERE organization_id = :o"), {"o": org.id}) == 0


def test_the_journal_email_is_on_record_before_the_mail_service_is_called(client: TestClient, db_session: Session, world, monkeypatch):
    org, horse, people = world
    entry = _final(client, horse, people)
    events = dies_while_sending(db_session, monkeypatch, JournalEmail)

    with pytest.raises(RuntimeError):
        _send(client, horse, entry, people["owner"])

    assert events[-3:] == RECORDED_THEN_SENT
    listed = client.get(_url(horse, entry, "/emails"), headers=people["owner"]).json()
    assert [row["status"] for row in listed] == ["sending"]
