"""Emailing a finalized journal entry's PDF to the horse's owner.

Customers have no default access to the journal, and owning a horse gives none. A send is the practitioner's own, active decision, made
entry by entry: nothing is sent automatically, in bulk or on a schedule, and the owner receives one PDF (no login, no read access).

The same rules as emailing an invoice (see invoicing/emailing.py): the PDF attached is the very one a download gives, the mail comes from
"<organization>@<journal_email_domain>" with the organization's name as sender, replies go to the organization's email (else to the person
who sent it), every attempt is logged (`journal_emails`: to whom, when, by whom, the hash of the attachment, what the provider said, never
the text) and recorded in the horse's history, and the organization's daily email allowance is shared with invoice and receipt mail. The
send happens inside the request; a provider that is down is reported to the person, who can press send again.

Who may send: the people who use the journal (owner, admin, employee), any finalized entry of the organization (owner decision 2026-12-22).
"""

import hashlib
import uuid
from datetime import date, datetime, timedelta

from pydantic import BaseModel, ConfigDict, StringConstraints
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import audit, clock, email_allowance, rate_limit
from app.core import email as mail
from app.core.config import settings
from app.core.db import get_db
from app.core.email import sender_local_part
from app.core.org_time import organization_zone
from app.core.tenant import TenantContext
from app.core.tenant_scope import create_scoped, get_scoped_or_404, scoped_select
from app.models import Customer, Organization, User
from app.modules.equine import journal
from app.modules.equine.models import JOURNAL_FINAL, Horse, HorseJournalEntry, JournalEmail

router = APIRouter(prefix="/{horse_id}/journal", tags=["horse journal"])  # included into the horses router
MAX_ATTACHMENT_BYTES = mail.MAX_MESSAGE_BYTES - 512 * 1024  # base64 grows the file by a third: leave room for it and the text
email_allowance.register(JournalEmail)


class JournalEmailSend(BaseModel):
    model_config = ConfigDict(extra="forbid")

    subject: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] | None = None
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)] | None = None  # added to the built-in text, as the person typed it


class JournalEmailDraft(BaseModel):
    """What the send form shows: the owner's address (empty when the owner has none; it is the only address the entry can go to) and the built-in subject."""

    to: str
    subject: str
    owner_name: str


class JournalEmailRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    to_email: str
    subject: str
    note: str | None
    status: str
    error: str | None
    created_at: datetime
    sent_by_name: str | None = None


class _Facts:
    def __init__(self, entry: HorseJournalEntry, horse: Horse, owner: Customer, organization: Organization):
        self.entry, self.horse, self.owner, self.organization = entry, horse, owner, organization
        self.language = "en" if organization.document_language == "en" else "sv"  # an organization that chose none writes Swedish, as its invoice mail does


def _facts(db: Session, ctx: TenantContext, horse_id: uuid.UUID, entry_id: uuid.UUID) -> _Facts:
    entry = journal._entry_or_404(db, ctx, horse_id, entry_id)  # another organization's entry, or the wrong horse, is a 404
    if entry.status != JOURNAL_FINAL:
        raise HTTPException(status.HTTP_409_CONFLICT, detail={"code": "journal_entry_not_final", "message": "Only a finalized entry can be emailed"})
    horse = get_scoped_or_404(db, ctx, Horse, entry.horse_id)
    owner = get_scoped_or_404(db, ctx, Customer, horse.owner_customer_id)
    organization = db.execute(select(Organization).where(Organization.id == ctx.organization_id)).scalar_one()
    return _Facts(entry, horse, owner, organization)


def default_subject(facts: _Facts) -> str:
    number, horse = facts.entry.horse_number, facts.horse.name
    return f"Journalanteckning nr {number} för {horse}" if facts.language == "sv" else f"Journal entry no. {number} for {horse}"


def compose(facts: _Facts, *, visit: date, note: str | None, subject: str | None) -> tuple[str, str]:
    """The subject and the text, from the entry's own facts and the organization's contact details (never the journal text itself: that is in the PDF)."""
    sv = facts.language == "sv"
    organization = facts.organization.name
    horse = facts.horse.name
    lines = [
        "Hej," if sv else "Hello,",
        "",
        (f"Här kommer journalanteckning nr {facts.entry.horse_number} för {horse} från besöket den {visit.isoformat()}, från {organization}.")
        if sv
        else (f"Here is journal entry no. {facts.entry.horse_number} for {horse} from the visit on {visit.isoformat()}, from {organization}."),
    ]
    if note:
        lines += ["", note]
    lines += ["", "Anteckningen finns som PDF i bilagan." if sv else "The entry is attached as a PDF."]
    contact = " · ".join(str(value) for value in (facts.organization.email, facts.organization.phone) if value)
    lines += [
        "",
        (f"Frågor? Kontakta {organization}" if sv else f"Questions? Contact {organization}") + (f": {contact}" if contact else "."),
        "",
        "Med vänlig hälsning" if sv else "Kind regards",
        organization,
    ]
    return subject or default_subject(facts), "\n".join(lines)


def _read(db: Session, rows: list[JournalEmail]) -> list[JournalEmailRead]:
    people = {row.created_by for row in rows}
    people.discard(None)
    names = dict(db.execute(select(User.id, User.name).where(User.id.in_(people))).all()) if people else {}
    return [JournalEmailRead.model_validate(row).model_copy(update={"sent_by_name": names.get(row.created_by)}) for row in rows]


@router.get("/{entry_id}/emails", response_model=list[JournalEmailRead])
def list_emails(horse_id: uuid.UUID, entry_id: uuid.UUID, ctx: TenantContext = Depends(journal.journal_access), db: Session = Depends(get_db)) -> list[JournalEmailRead]:
    """Every attempt to email this entry, newest first."""
    journal._entry_or_404(db, ctx, horse_id, entry_id)
    rows = list(db.scalars(scoped_select(JournalEmail, ctx).where(JournalEmail.entry_id == entry_id).order_by(JournalEmail.created_at.desc(), JournalEmail.id).limit(100)))
    return _read(db, rows)


@router.get("/{entry_id}/email-draft", response_model=JournalEmailDraft)
def email_draft(horse_id: uuid.UUID, entry_id: uuid.UUID, ctx: TenantContext = Depends(journal.journal_access), db: Session = Depends(get_db)) -> JournalEmailDraft:
    """The send form's starting point: the horse owner's address and the built-in subject."""
    facts = _facts(db, ctx, horse_id, entry_id)
    return JournalEmailDraft(to=facts.owner.email or "", subject=default_subject(facts), owner_name=facts.owner.name)


@router.post("/{entry_id}/email", response_model=JournalEmailRead, status_code=status.HTTP_201_CREATED)
def email_entry(
    horse_id: uuid.UUID,
    entry_id: uuid.UUID,
    payload: JournalEmailSend,
    ctx: TenantContext = Depends(journal.journal_access),
    _heavy: None = Depends(rate_limit.heavy),
    db: Session = Depends(get_db),
) -> JournalEmailRead:
    facts = _facts(db, ctx, horse_id, entry_id)
    recipient = (facts.owner.email or "").strip()  # always the horse owner's own address: the form cannot name another (owner decision 2026-12-22)
    if not mail.looks_like_address(recipient):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail={"code": "owner_has_no_email", "message": f"{facts.owner.name} has no email address on file. Add one to the customer, then send the entry."},
        )
    content, filename = journal.render_entry_pdf(db, ctx, horse_id, entry_id)  # the PDF as a download makes it (ends the read transaction)
    if len(content) > MAX_ATTACHMENT_BYTES:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"code": "journal_pdf_too_large", "message": "The entry's PDF is too large to send by email. Download it and send it another way."},
        )
    email_allowance.lock(db, ctx.organization_id)  # held until the email row is committed below
    if email_allowance.count_since(db, ctx.organization_id, clock.utcnow() - timedelta(days=1)) >= settings.invoice_emails_per_day:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            detail={"code": "rate_limited", "message": "This organization has sent as many emails as are allowed in a day. Try again tomorrow."},
            headers={"Retry-After": "3600"},
        )
    visit = facts.entry.visit_at.astimezone(organization_zone(db, ctx.organization_id)).date()
    subject, text = compose(facts, visit=visit, note=payload.note or None, subject=payload.subject or None)
    organization = facts.organization
    sender = f"{sender_local_part(organization.name)}@{settings.journal_email_domain}"
    reply_to = organization.email if organization.email and mail.looks_like_address(organization.email) else ctx.user.email

    message = mail.EmailMessage(
        to=[recipient],
        subject=subject,
        text=text,
        reply_to=reply_to,
        from_address=sender,
        from_name=organization.name or None,
        attachments=[mail.Attachment(filename=filename, content=content, type="application/pdf")],
    )
    row = create_scoped(
        db,
        ctx,
        JournalEmail,
        entry_id=facts.entry.id,
        to_email=recipient,
        reply_to=reply_to,
        sender_address=sender,
        subject=subject[:200],
        note=payload.note or None,
        pdf_sha256=hashlib.sha256(content).hexdigest(),
        status="sending",
    )
    audit.stamp(row, ctx, created=True)
    db.commit()  # on record before it leaves: if this request dies while sending, the person can see it may have gone out
    outcome = mail.send(message)
    row.status = outcome.code if outcome.ok else "failed"
    row.error = None if outcome.ok else outcome.code
    audit.record(
        db,
        ctx,
        entity_type="horse_journal_entry",
        entity_id=facts.entry.id,
        context=("horse", horse_id),
        action="emailed_to_owner" if outcome.ok else "email_failed",
        changes={"to": {"from": None, "to": recipient}, **({} if outcome.ok else {"error": {"from": None, "to": outcome.code}})},
    )
    db.commit()
    db.refresh(row)
    return _read(db, [row])[0]
