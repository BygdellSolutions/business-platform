"""Which invoices have been emailed to the customer (an email that was sent, or that the mail service has taken and will deliver).

A tiny read of the invoice-email log, kept apart from the emailing code so that reading invoices needs no PDF or mail machinery. An attempt
that failed does not count: the customer did not get it.
"""

import uuid
from collections.abc import Sequence

from datetime import datetime

from sqlalchemy import exists, func, select, text
from sqlalchemy.orm import Session

from app.modules.invoicing.models import Invoice, InvoiceEmail, ReceiptEmail


def emailed_invoice_ids(db: Session, organization_id: uuid.UUID, invoice_ids: Sequence[uuid.UUID]) -> set[uuid.UUID]:
    if not invoice_ids:
        return set()
    return set(
        db.scalars(
            select(InvoiceEmail.invoice_id)
            .where(InvoiceEmail.organization_id == organization_id, InvoiceEmail.invoice_id.in_(list(invoice_ids)), InvoiceEmail.status.in_(("sent", "queued")))
            .distinct()
        )
    )


def emailed_expression():
    """True for an invoice of the surrounding query that has been emailed (for filtering a list by it)."""
    return exists().where(InvoiceEmail.organization_id == Invoice.organization_id, InvoiceEmail.invoice_id == Invoice.id, InvoiceEmail.status.in_(("sent", "queued")))


def lock_allowance(db: Session, organization_id: uuid.UUID) -> None:
    """Take the organization's email-allowance lock until the surrounding transaction ends. Call it BEFORE `emails_since`: the sender
    then counts only after the previous sender's row is committed, so parallel sends cannot all pass the daily cap together.
    (An advisory lock, not a row lock: there is no row to lock before the first email.)"""
    db.execute(text("select pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": f"email-allowance:{organization_id}"})


def emails_since(db: Session, organization_id: uuid.UUID, since: datetime) -> int:
    """Every email attempt of the organization since `since`, invoices and receipts together, failed ones included (its daily allowance)."""
    total = 0
    for model in (InvoiceEmail, ReceiptEmail):
        total += db.scalar(select(func.count()).select_from(model).where(model.organization_id == organization_id, model.created_at >= since)) or 0
    return total
