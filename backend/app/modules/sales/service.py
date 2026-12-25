"""The rules for an order and its lines that more than one caller follows: the endpoints in api.py and the orders made from a
booking (booking.py). Nothing here commits."""

import uuid
from datetime import date
from decimal import Decimal

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import clock, discounts, subjects
from app.core.org_time import as_instant
from app.core.tenant import TenantContext
from app.core.tenant_scope import get_scoped_or_404, reference_error, resolve_reference
from app.models import Item, OrganizationUser
from app.modules.sales.models import Transaction, TransactionStatus
from app.modules.sales.pricing import AmountTooLarge, LineAmounts, calculate_line, discounted_unit_price
from app.modules.sales.schemas import LineCreate

DRAFT = TransactionStatus.DRAFT
COMPLETED = TransactionStatus.COMPLETED


def service_values(
    db: Session, ctx: TenantContext, path: tuple[str | int, ...], *, performed_at, performed_by_user_id, subject: tuple[str, uuid.UUID] | None
) -> dict:
    """Validate the service details that are being set (each one only when given) and return them as columns."""
    values: dict = {}
    if subject is not None:
        subjects.resolve_subject(db, ctx, subject[0], subject[1], field="subject_id")
        values.update(subject_type=subject[0], subject_id=subject[1])
    if performed_by_user_id is not None:
        member = db.scalar(
            select(OrganizationUser.id).where(OrganizationUser.organization_id == ctx.organization_id, OrganizationUser.user_id == performed_by_user_id)
        )
        if member is None:
            reference_error((*path, "performed_by_user_id"), "Choose a member of this organization", "reference.not_found")
        values["performed_by"] = performed_by_user_id
    if performed_at is not None:
        values["performed_at"] = as_instant(db, ctx.organization_id, performed_at)
    return values


def require_service_item(item: Item, path: tuple[str | int, ...]) -> None:
    if item.type != "service":
        reference_error((*path, "item_id"), "Choose a service from the catalog", "service.not_a_service")


def lock_transaction(db: Session, ctx: TenantContext, transaction_id: uuid.UUID) -> Transaction:
    """The transaction, row-locked so a status change and a line edit cannot interleave."""
    return get_scoped_or_404(db, ctx, Transaction, transaction_id, for_update=True)


def require_draft(tx: Transaction, what: str = "changed") -> None:
    if tx.status == DRAFT:
        return
    hint = "; reopen it first" if tx.status == COMPLETED else ""
    raise HTTPException(
        status.HTTP_409_CONFLICT,
        detail=f"A {tx.status} order cannot be {what}{hint}",
    )


def calculate(
    quantity: Decimal, price: Decimal, vat_rate: Decimal, path: tuple[str | int, ...] = ()
) -> LineAmounts:
    try:
        return calculate_line(quantity, price, vat_rate)
    except AmountTooLarge:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=[
                {
                    "loc": ["body", *path, "quantity"],
                    "msg": "The line amount is too large",
                    "type": "amount.too_large",
                }
            ],
        )


def catalog_price(
    db: Session, ctx: TenantContext, item: Item, customer_id: uuid.UUID, on_date: date, line_percent: Decimal | None = None
) -> dict:
    """The price of a catalog line: the item's price, then the temporary catalog discount active on the sale's date,
    then the billing customer's permanent discount, then the line's own discount (each layer rounded before the next).
    All of them are stored."""
    catalog = discounts.catalog_percent(db, ctx.organization_id, item.id, on_date)
    customer = discounts.customer_percent(db, ctx.organization_id, customer_id)
    return dict(
        list_unit_price=item.price_ex_vat,
        catalog_discount_percent=catalog,
        customer_discount_percent=customer,
        line_discount_percent=line_percent,
        priced_by_hand=False,
        unit_price_ex_vat=discounted_unit_price(item.price_ex_vat, catalog, customer, line_percent),
    )


def hand_price(price: Decimal | None, line_percent: Decimal | None) -> dict:
    """A price typed by a person: no catalog or customer layer. With a line discount the typed price is the list price
    it applies to (so the step stays visible); without one there are no layers at all."""
    if line_percent is None or price is None:
        return dict(
            list_unit_price=None, catalog_discount_percent=None, customer_discount_percent=None, line_discount_percent=None,
            priced_by_hand=True, unit_price_ex_vat=price,
        )
    return dict(
        list_unit_price=price, catalog_discount_percent=None, customer_discount_percent=None, line_discount_percent=line_percent,
        priced_by_hand=True, unit_price_ex_vat=discounted_unit_price(price, None, None, line_percent),
    )


# What a catalog (or service) line takes from its item and a person cannot type: the same rule when adding a line as
# when changing it. The line's price is changed through its discount.
CATALOG_VALUES = ("description", "unit", "unit_price_ex_vat", "vat_rate")


def refuse_catalog_values(values: dict | set, path: tuple[str | int, ...] = ()) -> None:
    for field in CATALOG_VALUES:
        if field in values:
            reference_error(
                (*path, field),
                "A catalog line takes its description, unit, price and VAT from the item; change the discount instead",
                "line.catalog_value",
            )


def new_line_values(
    db: Session, ctx: TenantContext, line: LineCreate, path: tuple[str | int, ...] = (), *, customer_id: uuid.UUID, on_date: date
) -> dict:
    """Snapshot values for a new line: request values win, the Item fills the gaps. A catalog line whose price was not
    typed is priced with the discount layers; a typed price (or an ad-hoc line) carries no discounts."""
    item = None
    if line.item_id is not None:
        refuse_catalog_values({field for field in CATALOG_VALUES if getattr(line, field) is not None}, path)
        item = resolve_reference(db, ctx, Item, line.item_id, (*path, "item_id"))

    def pick(requested, from_item):
        return requested if requested is not None else from_item

    description = pick(line.description, item.name if item else None)
    unit = pick(line.unit, item.unit if item else "pcs")
    if item is not None and line.unit_price_ex_vat is None:
        pricing_values = catalog_price(db, ctx, item, customer_id, on_date, line.line_discount_percent)
    else:
        pricing_values = hand_price(line.unit_price_ex_vat, line.line_discount_percent)
    vat_rate = pick(line.vat_rate, item.vat_rate if item else None)
    amounts = calculate(line.quantity, pricing_values["unit_price_ex_vat"], vat_rate, path)
    service: dict = {"kind": "standard"}
    if line.kind == "service":
        require_service_item(item, path)
        service = {
            "kind": "service",
            "performed_at": clock.utcnow(),  # now, unless the request says when
            **service_values(
                db, ctx, path, performed_at=line.performed_at, performed_by_user_id=line.performed_by_user_id,
                subject=(line.subject_type, line.subject_id),
            ),
        }
    return dict(
        **service,
        notes=line.notes,
        item_id=line.item_id,
        description=description,
        unit=unit,
        quantity=line.quantity,
        vat_rate=vat_rate,
        net_amount=amounts.net,
        vat_amount=amounts.vat,
        gross_amount=amounts.gross,
        **pricing_values,
    )
