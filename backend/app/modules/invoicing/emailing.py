"""Emailing an issued invoice to a customer.

The PDF that is attached is the invoice's own frozen PDF (the very bytes a download gives, never a fresh rendering), and the text
is built from the stored invoice and its issuer snapshot only, so what the customer receives is what the invoice says whatever the
live customer or organization records say today.

  * Only an ISSUED invoice, only by the people who do the books (owner, admin, accountant); another organization's invoice is a 404.
  * From "<organization>@<invoice_email_domain>" with the organization's name as the sender name, so the receiver sees who it is
    from; the domain is a sending subdomain onboarded for the platform. Replies go to the organization's own email (the one frozen
    on the invoice), else to the person who pressed send.
  * Every attempt is logged (to whom, when, by whom, the hash of the attachment, what the provider said) and recorded in the
    invoice's history; a failed attempt is kept and counts against the organization's daily limit.
  * The email is sent inside the request with a short timeout; a provider that is down or not set up is reported to the person, who
    can press send again. Nothing is queued behind their back.
"""

import hashlib
import re
import unicodedata
import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, ConfigDict, StringConstraints
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from typing import Annotated

from app.core import audit, clock, message_templates, rate_limit
from app.core import email as mail
from app.core.authz import roles_required
from app.core.config import settings
from app.core.db import get_db
from app.core.tenant import TenantContext, get_tenant_context
from app.core.tenant_scope import create_scoped, get_scoped_or_404, scoped_select
from app.models import Organization, Role, User
from app.core.org_time import organization_today
from app.modules.invoicing import ocr, payments
from app.modules.invoicing.credits import credited_amounts
from app.modules.invoicing import sent as sent_mod
from app.modules.invoicing.models import Invoice, InvoiceEmail, InvoiceReminderPdf, InvoiceStatus
from app.modules.invoicing.pdf import render
from app.modules.invoicing.pdf import service as pdf_service
from app.modules.invoicing.pdf.filename import content_disposition, safe_filename
from app.schemas.money import MoneyIn, MoneyOut
from app.schemas.organization import MAX_REMINDER_FEE

router = APIRouter(tags=["invoices"])  # included into the invoices router, which carries the /api/invoices prefix

# Reading the log is open to every member who can read the invoice; sending is for the people who do the books.
senders = roles_required(Role.OWNER, Role.ADMIN, Role.ACCOUNTANT)
MAX_ATTACHMENT_BYTES = mail.MAX_MESSAGE_BYTES - 512 * 1024  # base64 grows the file by a third: leave room for it and the text


class InvoiceEmailSend(BaseModel):
    model_config = ConfigDict(extra="forbid")

    to: Annotated[str, StringConstraints(strip_whitespace=True, max_length=254)]
    # The subject and the message as the person saw them in the form (pre-filled from the organization's templates); none: the built-in subject.
    subject: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] | None = None
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)] | None = None
    # A payment reminder: the same invoice again, with the date it should now be paid by and the fee asked for (0 to waive it).
    reminder_due_date: date | None = None
    reminder_fee: MoneyIn | None = None


class InvoiceEmailDraft(BaseModel):
    """What the send form starts with: the customer's address and the subject and message from the organization's templates, filled in."""

    to: str
    subject: str
    message: str


class ReminderDraft(InvoiceEmailDraft):
    """The reminder form's starting point: the date to pay by and the fee (the organization's), and what is still owed."""

    due_date: date
    fee: MoneyOut
    max_fee: MoneyOut  # the legal maximum; the organization's fee setting is only where the form starts
    outstanding: MoneyOut
    original_due_date: date | None


class InvoiceEmailRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    to_email: str
    subject: str
    note: str | None
    status: str
    error: str | None
    created_at: datetime
    sent_by_name: str | None = None
    reminder_due_date: date | None = None
    reminder_fee: MoneyOut | None = None
    has_pdf: bool = False  # a reminder's own PDF is kept and can be downloaded


def sender_local_part(organization_name: str) -> str:
    """The part before the @: the organization's name as a plain lower-case address ("Umeå Häst & Rehab" -> "umea-hast-rehab")."""
    ascii_name = unicodedata.normalize("NFKD", organization_name).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_name.lower()).strip("-")[:40].strip("-")
    return slug or "invoices"


def _money(amount: Decimal, currency: str, language: str) -> str:
    whole, _, cents = format(amount, "f").partition(".")
    sign, digits = ("-", whole[1:]) if whole.startswith("-") else ("", whole)
    groups: list[str] = []
    while digits:
        groups.insert(0, digits[-3:])
        digits = digits[:-3]
    grouped = " ".join(groups) or "0"
    separator = "," if language == "sv" else "."
    return f"{sign}{grouped}{separator}{(cents or '00').ljust(2, '0')} {currency}"


def _day(value: date | None) -> str:
    return value.isoformat() if value else "-"


def _language(invoice: Invoice) -> str:
    return "sv" if invoice.issuer_snapshot.get("document_language") != "en" else "en"


def default_subject(invoice: Invoice) -> str:
    """Just the document and its number: the organization is already the sender's name at the top of the mail, so it is not repeated."""
    return f"Faktura {invoice.number_text}" if _language(invoice) == "sv" else f"Invoice {invoice.number_text}"


def placeholder_values(invoice: Invoice) -> dict[str, str]:
    """The facts a template can use, all from the stored invoice (never from today's customer or organization records)."""
    return {
        "customer": invoice.customer_name,
        "invoice_number": str(invoice.number_text or ""),
        "amount": _money(invoice.gross_amount, invoice.currency, _language(invoice)),
        "due_date": _day(invoice.due_date),  # "-" when the invoice has none, as in the built-in text
        "payment_reference": ocr.ocr_reference(invoice.number) if invoice.number is not None else "",
        "organization": str(invoice.issuer_snapshot.get("name") or ""),
    }


def compose(invoice: Invoice, *, note: str | None, language: str, subject: str | None = None) -> tuple[str, str]:
    """The subject and the text, from the stored invoice and its issuer snapshot only."""
    issuer = invoice.issuer_snapshot
    organization = str(issuer.get("name") or "")
    sv = language == "sv"
    amount = _money(invoice.gross_amount, invoice.currency, language)
    subject = subject or default_subject(invoice)
    lines = [
        "Hej," if sv else "Hello,",
        "",
        f"Här kommer faktura {invoice.number_text} från {organization}." if sv else f"Here is invoice {invoice.number_text} from {organization}.",
        "",
        f"Belopp att betala: {amount}" if sv else f"Amount to pay: {amount}",
        f"Förfallodatum: {_day(invoice.due_date)}" if sv else f"Due date: {_day(invoice.due_date)}",
    ]
    if invoice.number is not None:
        lines.append(f"Betalningsreferens (OCR): {ocr.ocr_reference(invoice.number)}" if sv else f"Payment reference (OCR): {ocr.ocr_reference(invoice.number)}")
    for key, label in (("bankgiro", "Bankgiro"), ("plusgiro", "Plusgiro"), ("iban", "IBAN"), ("bic", "BIC")):
        if issuer.get(key):
            lines.append(f"{label}: {issuer[key]}")
    if note:
        lines += ["", note]
    lines += ["", "Fakturan finns som PDF i bilagan." if sv else "The invoice is attached as a PDF."]
    contact = " · ".join(str(issuer[key]) for key in ("email", "phone") if issuer.get(key))
    lines += [
        "",
        (f"Frågor om fakturan? Kontakta {organization}" if sv else f"Questions about the invoice? Contact {organization}") + (f": {contact}" if contact else "."),
        "",
        "Med vänlig hälsning" if sv else "Kind regards",
        organization,
    ]
    return subject, "\n".join(lines)


def default_reminder_subject(invoice: Invoice) -> str:
    return f"Påminnelse för faktura {invoice.number_text}" if _language(invoice) == "sv" else f"Reminder for invoice {invoice.number_text}"


def compose_reminder(invoice: Invoice, *, today: date, outstanding: Decimal, new_due_date: date, fee: Decimal, note: str | None, language: str, subject: str | None = None) -> tuple[str, str]:
    """A reminder about the SAME invoice (its PDF is attached unchanged): what is still owed, the fee, the total and the new date to pay by."""
    issuer = invoice.issuer_snapshot
    organization = str(issuer.get("name") or "")
    sv = language == "sv"
    money = lambda value: _money(value, invoice.currency, language)  # noqa: E731
    subject = subject or default_reminder_subject(invoice)
    lines = [
        "Hej," if sv else "Hello,",
        "",
        (f"Vi har inte registrerat någon betalning av faktura {invoice.number_text} från {organization}. Fakturan förföll {_day(invoice.due_date)}.")
        if sv
        else (f"We have not registered a payment of invoice {invoice.number_text} from {organization}. It was due on {_day(invoice.due_date)}."),
        "",
        # The original invoice as issued (never today's records) and the day this reminder is sent.
        f"Påminnelse skickad: {_day(today)}" if sv else f"Reminder sent: {_day(today)}",
        f"Faktura: {invoice.number_text}" if sv else f"Invoice: {invoice.number_text}",
        f"Fakturadatum: {_day(invoice.invoice_date)}" if sv else f"Invoice date: {_day(invoice.invoice_date)}",
        f"Ursprungligt förfallodatum: {_day(invoice.due_date)}" if sv else f"Original due date: {_day(invoice.due_date)}",
        f"Fakturabelopp: {money(invoice.gross_amount)}" if sv else f"Invoice amount: {money(invoice.gross_amount)}",
        "",
        f"Kvarstående belopp: {money(outstanding)}" if sv else f"Amount outstanding: {money(outstanding)}",
    ]
    if fee > 0:
        lines.append(f"Påminnelseavgift: {money(fee)}" if sv else f"Reminder fee: {money(fee)}")
    lines += [
        f"Att betala: {money(outstanding + fee)}" if sv else f"Amount to pay: {money(outstanding + fee)}",
        f"Betala senast: {_day(new_due_date)}" if sv else f"Pay by: {_day(new_due_date)}",
    ]
    if invoice.number is not None:
        lines.append(f"Betalningsreferens (OCR): {ocr.ocr_reference(invoice.number)}" if sv else f"Payment reference (OCR): {ocr.ocr_reference(invoice.number)}")
    for key, label in (("bankgiro", "Bankgiro"), ("plusgiro", "Plusgiro"), ("iban", "IBAN"), ("bic", "BIC")):
        if issuer.get(key):
            lines.append(f"{label}: {issuer[key]}")
    if note:
        lines += ["", note]
    lines += ["", "Påminnelsen finns som PDF i bilagan. Har du redan betalat kan du bortse från detta meddelande." if sv else "The reminder is attached as a PDF, with the invoice. If you have already paid, please disregard this message."]
    contact = " · ".join(str(issuer[key]) for key in ("email", "phone") if issuer.get(key))
    lines += [
        "",
        (f"Frågor? Kontakta {organization}" if sv else f"Questions? Contact {organization}") + (f": {contact}" if contact else "."),
        "",
        "Med vänlig hälsning" if sv else "Kind regards",
        organization,
    ]
    return subject, "\n".join(lines)


def _outstanding(db: Session, invoice: Invoice) -> Decimal:
    """What is still owed: the gross less credit notes less payments (never negative)."""
    paid = payments.paid_amounts(db, invoice.organization_id, [invoice.id]).get(invoice.id, payments.ZERO)
    credited = credited_amounts(db, invoice.organization_id, [invoice.id]).get(invoice.id, payments.ZERO)
    return payments.payment_fields(invoice, paid, credited)["outstanding_amount"]


def _sent_by(db: Session, rows: list[InvoiceEmail]) -> list[InvoiceEmailRead]:
    people = {row.created_by for row in rows}
    people.discard(None)
    names = dict(db.execute(select(User.id, User.name).where(User.id.in_(people))).all()) if people else {}
    ids = [row.id for row in rows]
    with_pdf = set(db.scalars(select(InvoiceReminderPdf.invoice_email_id).where(InvoiceReminderPdf.invoice_email_id.in_(ids)))) if ids else set()
    return [InvoiceEmailRead.model_validate(row).model_copy(update={"sent_by_name": names.get(row.created_by), "has_pdf": row.id in with_pdf}) for row in rows]


def _issued_invoice(db: Session, ctx: TenantContext, invoice_id: uuid.UUID) -> Invoice:
    invoice = get_scoped_or_404(db, ctx, Invoice, invoice_id)  # another organization's invoice is a 404
    if invoice.status != InvoiceStatus.ISSUED:
        raise HTTPException(status.HTTP_409_CONFLICT, detail={"code": "invoice_not_issued", "message": "Only an issued invoice can be emailed. Issue the invoice first."})
    return invoice


@router.get("/{invoice_id}/emails", response_model=list[InvoiceEmailRead])
def list_invoice_emails(invoice_id: uuid.UUID, ctx: TenantContext = Depends(get_tenant_context), db: Session = Depends(get_db)) -> list[InvoiceEmailRead]:
    """Every attempt to email this invoice, newest first."""
    get_scoped_or_404(db, ctx, Invoice, invoice_id)
    rows = list(db.scalars(scoped_select(InvoiceEmail, ctx).where(InvoiceEmail.invoice_id == invoice_id).order_by(InvoiceEmail.created_at.desc(), InvoiceEmail.id).limit(100)))
    return _sent_by(db, rows)


@router.get(
    "/{invoice_id}/emails/{email_id}/pdf",
    response_class=Response,
    dependencies=[Depends(rate_limit.heavy)],
    responses={200: {"content": {"application/pdf": {}}, "description": "The PDF that went with a payment reminder email"}},
)
def download_reminder_pdf(invoice_id: uuid.UUID, email_id: uuid.UUID, ctx: TenantContext = Depends(get_tenant_context), db: Session = Depends(get_db)) -> Response:
    """The reminder PDF exactly as it was sent. Another organization's invoice or email, an email that was no reminder, or a random id: all one 404."""
    invoice = get_scoped_or_404(db, ctx, Invoice, invoice_id)
    stored = db.scalar(
        scoped_select(InvoiceReminderPdf, ctx).where(InvoiceReminderPdf.invoice_id == invoice.id, InvoiceReminderPdf.invoice_email_id == email_id)
    )
    if stored is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Not found")
    return Response(
        content=stored.content,
        media_type="application/pdf",
        headers={
            "Content-Disposition": content_disposition(safe_filename(invoice.number_text, "reminder")),
            "Content-Length": str(len(stored.content)),
            "ETag": f'"{stored.sha256}"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
        },
    )


@router.get("/{invoice_id}/email-draft", response_model=InvoiceEmailDraft)
def invoice_email_draft(invoice_id: uuid.UUID, ctx: TenantContext = Depends(get_tenant_context), db: Session = Depends(get_db)) -> InvoiceEmailDraft:
    """The send form's starting point: the customer's address, and the subject and message from the organization's templates with this
    invoice's facts filled in (or the built-in subject and an empty message when it has none)."""
    invoice = _issued_invoice(db, ctx, invoice_id)
    organization = db.execute(select(Organization).where(Organization.id == ctx.organization_id)).scalar_one()
    values = placeholder_values(invoice)
    customer_email = invoice.customer_snapshot.get("email")
    return InvoiceEmailDraft(
        to=customer_email if isinstance(customer_email, str) else "",
        subject=message_templates.render(organization.invoice_email_subject, values) if organization.invoice_email_subject else default_subject(invoice),
        message=message_templates.render(organization.invoice_email_message, values) if organization.invoice_email_message else "",
    )


@router.get("/{invoice_id}/reminder-draft", response_model=ReminderDraft)
def invoice_reminder_draft(invoice_id: uuid.UUID, ctx: TenantContext = Depends(get_tenant_context), db: Session = Depends(get_db)) -> ReminderDraft:
    """The reminder form's starting point: new date = today + the organization's reminder days, fee = the organization's reminder fee (both can be changed per reminder)."""
    invoice = _issued_invoice(db, ctx, invoice_id)
    organization = db.execute(select(Organization).where(Organization.id == ctx.organization_id)).scalar_one()
    customer_email = invoice.customer_snapshot.get("email")
    return ReminderDraft(
        to=customer_email if isinstance(customer_email, str) else "",
        subject=default_reminder_subject(invoice),
        message="",
        due_date=organization_today(db, ctx.organization_id) + timedelta(days=organization.reminder_days),
        fee=organization.reminder_fee,
        max_fee=Decimal(MAX_REMINDER_FEE),
        outstanding=_outstanding(db, invoice),
        original_due_date=invoice.due_date,
    )


@router.post("/{invoice_id}/email", response_model=InvoiceEmailRead, status_code=status.HTTP_201_CREATED)
def email_invoice(
    invoice_id: uuid.UUID,
    payload: InvoiceEmailSend,
    ctx: TenantContext = Depends(senders),
    _heavy: None = Depends(rate_limit.heavy),
    db: Session = Depends(get_db),
) -> InvoiceEmailRead:
    if not mail.looks_like_address(payload.to):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=[{"loc": ["body", "to"], "msg": "Enter an email address the invoice can be sent to, like name@example.com.", "type": "value_error"}],
        )
    invoice = _issued_invoice(db, ctx, invoice_id)

    reminder = payload.reminder_due_date is not None
    outstanding = _outstanding(db, invoice) if reminder else None
    fee = None
    if reminder:
        organization_row = db.execute(select(Organization).where(Organization.id == ctx.organization_id)).scalar_one()
        fee = payload.reminder_fee if payload.reminder_fee is not None else organization_row.reminder_fee
        if outstanding <= 0:
            raise HTTPException(status.HTTP_409_CONFLICT, detail={"code": "invoice_not_owed", "message": "Nothing is owed on this invoice, so there is nothing to remind about."})
        if payload.reminder_due_date < organization_today(db, ctx.organization_id):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=[{"loc": ["body", "reminder_due_date"], "msg": "The new date to pay by cannot be in the past.", "type": "value_error"}])
        if fee > MAX_REMINDER_FEE:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=[{"loc": ["body", "reminder_fee"], "msg": f"The fee cannot be higher than {MAX_REMINDER_FEE}, the legal maximum for a reminder fee.", "type": "value_error"}])
    elif payload.reminder_fee is not None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=[{"loc": ["body", "reminder_due_date"], "msg": "A reminder fee needs a new date to pay by.", "type": "value_error"}])

    sent_mod.lock_allowance(db, ctx.organization_id)  # held until the email row is committed below
    sent_today = sent_mod.emails_since(db, ctx.organization_id, clock.utcnow() - timedelta(days=1))  # invoices and receipts share the allowance
    if sent_today >= settings.invoice_emails_per_day:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            detail={"code": "rate_limited", "message": "This organization has sent as many invoice emails as are allowed in a day. Try again tomorrow."},
            headers={"Retry-After": "3600"},
        )

    if reminder:
        # A new document: the invoice as stored, with what is owed, the fee and the new date to pay by (the invoice's own PDF is untouched).
        stored = pdf_service.render_reminder_pdf(
            db, ctx, invoice.id,
            sent_on=organization_today(db, ctx.organization_id).isoformat(),
            paid_or_credited=f"{invoice.gross_amount - outstanding:.2f}",
            outstanding=f"{outstanding:.2f}",
            fee=f"{fee:.2f}",
            total=f"{outstanding + fee:.2f}",
            new_due_date=payload.reminder_due_date.isoformat(),
        )
    else:
        stored = pdf_service.get_or_create_pdf(db, ctx, invoice.id)  # the frozen bytes, the same as a download
    if len(stored.content) > MAX_ATTACHMENT_BYTES:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"code": "invoice_pdf_too_large", "message": "The invoice PDF is too large to send by email. Download it and send it another way."},
        )
    issuer = invoice.issuer_snapshot
    organization = str(issuer.get("name") or "")
    language = "sv" if issuer.get("document_language") != "en" else "en"
    if reminder:
        subject, text = compose_reminder(invoice, today=organization_today(db, ctx.organization_id), outstanding=outstanding, new_due_date=payload.reminder_due_date, fee=fee, note=payload.note or None, language=language, subject=payload.subject or None)
    else:
        subject, text = compose(invoice, note=payload.note or None, language=language, subject=payload.subject or None)
    sender = f"{sender_local_part(organization)}@{settings.invoice_email_domain}"
    reply_to = issuer.get("email") if isinstance(issuer.get("email"), str) and mail.looks_like_address(issuer["email"]) else ctx.user.email

    outcome = mail.send(
        mail.EmailMessage(
            to=[payload.to],
            subject=subject,
            text=text,
            reply_to=reply_to,
            from_address=sender,
            from_name=organization or None,
            attachments=[mail.Attachment(filename=stored.filename, content=stored.content, type="application/pdf")],
        )
    )
    row = create_scoped(
        db,
        ctx,
        InvoiceEmail,
        invoice_id=invoice.id,
        to_email=payload.to,
        reply_to=reply_to,
        sender_address=sender,
        subject=subject[:200],
        note=payload.note or None,
        pdf_sha256=hashlib.sha256(stored.content).hexdigest(),
        reminder_due_date=payload.reminder_due_date,
        reminder_fee=fee,
        status=(outcome.code if outcome.ok else "failed"),
        error=None if outcome.ok else outcome.code,
    )
    audit.stamp(row, ctx, created=True)
    if reminder:  # keep exactly what was sent, so it can be downloaded again
        create_scoped(
            db,
            ctx,
            InvoiceReminderPdf,
            invoice_id=invoice.id,
            invoice_email_id=row.id,
            content=stored.content,
            byte_size=len(stored.content),
            sha256=stored.sha256,
            renderer=render.renderer_identity(),
            template_version=render.TEMPLATE_VERSION,
            source_sha256=stored.source_sha256,
        )
    audit.record(
        db,
        ctx,
        entity_type="invoice",
        entity_id=invoice.id,
        action=("reminded" if reminder else "emailed") if outcome.ok else "email_failed",
        changes={"to": {"from": None, "to": payload.to}, **({"pay_by": {"from": None, "to": payload.reminder_due_date.isoformat()}} if reminder else {}), **({} if outcome.ok else {"error": {"from": None, "to": outcome.code}})},
    )
    db.commit()
    db.refresh(row)
    return _sent_by(db, [row])[0]
