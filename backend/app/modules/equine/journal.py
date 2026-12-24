"""The horse journal: one entry per visit, written as a draft and then finalized.

A therapy/self-evaluation journal of the practitioner (not a formal veterinary record). Who may do what (owner decision
2026-10-14, explicit journal permissions and NOT the broad horse-note rule):

  owner, admin, employee   read every entry of the organization's horses and write entries;
  employee                 changes and finalizes only the entries they wrote; an admin or an owner may change any draft;
  accountant, viewer       no access at all, not even to read (403);
  customers                never, and owning a horse confers nothing.

The role is judged before anything is looked up (so a foreign horse or entry is a 404 to those who may use the journal, and a 403 to
those who may not, whatever the id). A draft changes only with the version the caller last saw (If-Match, 409 `stale_record`
otherwise); a finalized entry never changes through this API.
"""

import hashlib
import uuid
from datetime import date, datetime, time, timedelta, timezone

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response, status
from sqlalchemy import exists, func, or_, select, tuple_
from sqlalchemy.orm import Session, aliased

from app.api.deps import Pagination, Sorting, pagination, sorted_by, sorting
from app.core import audit
from app.core.authz import roles_required
from app.core.db import get_db
from app.core.entity_registry import registry
from app.core.org_time import FALLBACK_ZONE, organization_today, organization_zone
from app.core.query import commit_and_refresh, contains_pattern, number_matches
from app.core import history_access, rate_limit
from app.core.tenant import TenantContext
from app.core.tenant_scope import create_scoped, get_scoped_or_404, reference_error, scoped_select
from app.core.versioning import ensure_current
from app.models import Customer, Organization, OrganizationUser, Role, User
from app.modules.equine import journal_pdf
from app.modules.equine.journal_schemas import CorrectionRead, CorrectionWrite, DraftOverview, JournalCreate, JournalRead, JournalSummary, JournalUpdate
from app.core.pdf.errors import DocumentTooLarge
from app.core.pdf.filename import content_disposition, display_filename
from app.core.pdf.fonts import UnsupportedCharacters
from app.modules.equine.models import DIAGRAM_VERSION, JOURNAL_DRAFT, JOURNAL_FINAL, Horse, HorseJournalCorrection, HorseJournalEntry, HorseJournalFollowUpDone

router = APIRouter(prefix="/{horse_id}/journal", tags=["horse journal"])

JOURNAL_ROLES = (Role.OWNER, Role.ADMIN, Role.EMPLOYEE)
journal_access = roles_required(*JOURNAL_ROLES)
history_access.restrict("horse_journal", JOURNAL_ROLES)  # the horse's history must not show the journal to roles that cannot open it
CHANGE_ANY = (Role.OWNER, Role.ADMIN)
PREVIEW_LENGTH = 160
# What the horse's history records of an entry. The text and the marks are the journal's own content and are not copied into the
# history; the entry itself is the record of them (frozen at finalization).
AUDITED = ("visit_at", "practitioner_user_id", "practitioner_name", "follow_up_on", "order_id", "status", "finalized_at")


def _practitioner(db: Session, ctx: TenantContext, user_id: uuid.UUID) -> User:
    """The chosen practitioner: a member of THIS organization who works with the journal (owner, admin or employee: an accountant or
    a viewer has no journal), anyone else or a made-up id being refused alike."""
    member = db.scalar(
        select(User)
        .join(OrganizationUser, OrganizationUser.user_id == User.id)
        .where(OrganizationUser.organization_id == ctx.organization_id, OrganizationUser.role.in_([role.value for role in JOURNAL_ROLES]), User.id == user_id)
    )
    if member is None:
        reference_error("practitioner_user_id", "Choose a member of this organization", "reference.not_found")
    return member


def _numbered(marks: list[dict]) -> tuple[list[dict], int]:
    """The marks numbered 1, 2, 3... in the order they are listed, whatever numbers the browser sent: the numbers only count the marks that
    are there (owner decision 2026-12-22), so deleting a mark renumbers the ones after it. Only a draft is numbered; a finalized entry is frozen.
    Returns the marks and the number the next one would get.
    shortcut: `next_mark_number` is now always the number of marks + 1; drop the column and the field in a later migration."""
    return [{**mark, "number": position} for position, mark in enumerate(marks, start=1)], len(marks) + 1


def _order_numbers(db: Session, ctx: TenantContext, ids: set[uuid.UUID]) -> dict[uuid.UUID, int]:
    """The numbers of these orders of THIS organization, from Sales through the registry (an order that is gone is simply missing)."""
    found: dict[uuid.UUID, int] = {}
    for answer in registry.call_hooks("order.numbers", db, ctx.organization_id, ids) if ids else []:
        found.update(answer)
    return found


def _check_order(db: Session, ctx: TenantContext, order_id: uuid.UUID) -> None:
    if order_id not in _order_numbers(db, ctx, {order_id}):  # a foreign or made-up id is refused alike
        reference_error("order_id", "Choose an order of this organization", "reference.not_found")


def _matches(q: str):
    """Entries whose text or practitioner contains `q`, or whose number is `q`."""
    pattern = contains_pattern(q)
    return or_(HorseJournalEntry.body.ilike(pattern, escape="\\"), HorseJournalEntry.practitioner_name.ilike(pattern, escape="\\"), number_matches(HorseJournalEntry.horse_number, q))


def _may_change(ctx: TenantContext, entry: HorseJournalEntry) -> bool:
    return ctx.role in CHANGE_ANY or entry.created_by == ctx.user.id


def _names(db: Session, entries: list[HorseJournalEntry]) -> dict[uuid.UUID, str]:
    people = {e.created_by for e in entries} | {e.finalized_by for e in entries}
    people.discard(None)
    return dict(db.execute(select(User.id, User.name).where(User.id.in_(people))).all()) if people else {}


def _read(db: Session, ctx: TenantContext, entry: HorseJournalEntry) -> JournalRead:
    corrections = list(
        db.scalars(scoped_select(HorseJournalCorrection, ctx).where(HorseJournalCorrection.entry_id == entry.id).order_by(HorseJournalCorrection.created_at, HorseJournalCorrection.id))
    )
    names = _names(db, [entry])
    author_names = dict(db.execute(select(User.id, User.name).where(User.id.in_({c.created_by for c in corrections} - {None}))).all()) if corrections else {}
    return JournalRead.model_validate(entry).model_copy(
        update={
            "number": entry.horse_number,  # the entry's number for its horse; the organization-wide record number is not shown
            "created_by_name": names.get(entry.created_by),
            "finalized_by_name": names.get(entry.finalized_by),
            "can_change": entry.status == JOURNAL_DRAFT and _may_change(ctx, entry),
            "can_correct": entry.status == JOURNAL_FINAL and _may_change(ctx, entry),
            "order_number": _order_numbers(db, ctx, {entry.order_id}).get(entry.order_id) if entry.order_id else None,
            "corrections": [CorrectionRead.model_validate(c).model_copy(update={"created_by_name": author_names.get(c.created_by)}) for c in corrections],
        }
    )


def _entry_or_404(db: Session, ctx: TenantContext, horse_id: uuid.UUID, entry_id: uuid.UUID, *, lock: bool = False) -> HorseJournalEntry:
    query = scoped_select(HorseJournalEntry, ctx).where(HorseJournalEntry.horse_id == horse_id, HorseJournalEntry.id == entry_id)
    entry = db.scalar(query.with_for_update() if lock else query)
    if entry is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Not found")
    return entry


def _require_own_draft(ctx: TenantContext, entry: HorseJournalEntry) -> None:
    if entry.status != JOURNAL_DRAFT:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail={"code": "journal_entry_final", "message": "This entry is finalized and can no longer be changed"},
        )
    if not _may_change(ctx, entry):
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Only the author, an admin or an owner may change this entry")


@router.get("", response_model=list[JournalSummary])
def list_entries(
    horse_id: uuid.UUID,
    q: str | None = Query(default=None, max_length=255, description="The text, who did it, or the entry number contains"),
    date_from: date | None = Query(default=None, description="Visits on or after this day"),
    date_to: date | None = Query(default=None, description="Visits on or before this day"),
    page: Pagination = Depends(pagination),
    sort: Sorting = Depends(sorting),
    ctx: TenantContext = Depends(journal_access),
    db: Session = Depends(get_db),
) -> list[JournalSummary]:
    """The horse's entries, newest visit first unless sorted (number, visit, by, status, marks, follow_up); each row is a summary (open an entry
for its text and marks)."""
    get_scoped_or_404(db, ctx, Horse, horse_id)
    query = scoped_select(HorseJournalEntry, ctx).where(HorseJournalEntry.horse_id == horse_id)
    if q:
        query = query.where(_matches(q))
    if date_from is not None:
        query = query.where(HorseJournalEntry.visit_at >= datetime.combine(date_from, time.min, tzinfo=timezone.utc))
    if date_to is not None:
        query = query.where(HorseJournalEntry.visit_at < datetime.combine(date_to, time.min, tzinfo=timezone.utc) + timedelta(days=1))
    columns = {
        "number": HorseJournalEntry.horse_number,
        "visit": HorseJournalEntry.visit_at,
        "by": func.lower(HorseJournalEntry.practitioner_name),
        "status": HorseJournalEntry.status,
        "marks": func.jsonb_array_length(HorseJournalEntry.marks),
        "follow_up": HorseJournalEntry.follow_up_on,
    }
    ordered = sorted_by(query, sort, columns, (HorseJournalEntry.visit_at.desc(), HorseJournalEntry.number.desc()))
    entries = list(db.scalars(ordered.limit(page.limit).offset(page.offset)))
    names = _names(db, entries)
    return [
        JournalSummary(
            id=e.id, number=e.horse_number, horse_id=e.horse_id, visit_at=e.visit_at, practitioner_name=e.practitioner_name, status=e.status,
            follow_up_on=e.follow_up_on, mark_count=len(e.marks), preview=e.body.strip()[:PREVIEW_LENGTH], version=e.version,
            created_by=e.created_by, created_by_name=names.get(e.created_by),
        )
        for e in entries
    ]


@router.post("", response_model=JournalRead, status_code=status.HTTP_201_CREATED)
def create_entry(horse_id: uuid.UUID, payload: JournalCreate, ctx: TenantContext = Depends(journal_access), db: Session = Depends(get_db)) -> JournalRead:
    get_scoped_or_404(db, ctx, Horse, horse_id, for_update=True)  # one writer at a time per horse: two new entries never get the same number
    if payload.order_id is not None:
        _check_order(db, ctx, payload.order_id)
    # One past the horse's highest: a deleted draft's number may be handed out again (a draft has never been sent or printed), a finalized entry's never.
    horse_number = (db.scalar(select(func.max(HorseJournalEntry.horse_number)).where(HorseJournalEntry.organization_id == ctx.organization_id, HorseJournalEntry.horse_id == horse_id)) or 0) + 1
    practitioner = _practitioner(db, ctx, payload.practitioner_user_id) if payload.practitioner_user_id is not None else ctx.user
    marks, next_mark_number = _numbered([mark.model_dump(mode="json", exclude_none=False) for mark in payload.marks])
    entry = create_scoped(
        db,
        ctx,
        HorseJournalEntry,
        horse_id=horse_id,
        horse_number=horse_number,
        visit_at=payload.visit_at or datetime.now(timezone.utc),
        practitioner_user_id=practitioner.id,
        practitioner_name=practitioner.name,
        body=payload.body,
        follow_up_on=payload.follow_up_on,
        order_id=payload.order_id,
        marks=marks,
        next_mark_number=next_mark_number,
        diagram_version=DIAGRAM_VERSION,
        status=JOURNAL_DRAFT,
    )
    audit.created(db, ctx, entry, "horse_journal_entry", context=("horse", horse_id), fields=AUDITED)
    commit_and_refresh(db, entry)
    return _read(db, ctx, entry)


@router.get("/{entry_id}", response_model=JournalRead)
def read_entry(horse_id: uuid.UUID, entry_id: uuid.UUID, ctx: TenantContext = Depends(journal_access), db: Session = Depends(get_db)) -> JournalRead:
    return _read(db, ctx, _entry_or_404(db, ctx, horse_id, entry_id))


@router.patch("/{entry_id}", response_model=JournalRead)
def update_entry(
    horse_id: uuid.UUID,
    entry_id: uuid.UUID,
    payload: JournalUpdate,
    if_match: str | None = Header(default=None),
    ctx: TenantContext = Depends(journal_access),
    db: Session = Depends(get_db),
) -> JournalRead:
    entry = _entry_or_404(db, ctx, horse_id, entry_id, lock=True)
    _require_own_draft(ctx, entry)
    ensure_current(if_match, entry.version, "horse_journal_entry", entry.id)
    values = {field: getattr(payload, field) for field in payload.model_fields_set}
    if "marks" in values:
        values["marks"], values["next_mark_number"] = _numbered([mark.model_dump(mode="json") for mark in values["marks"]])
    if values.get("order_id") is not None:
        _check_order(db, ctx, values["order_id"])
    if "practitioner_user_id" in values:
        chosen = _practitioner(db, ctx, values["practitioner_user_id"])
        values["practitioner_name"] = chosen.name  # the name as it is now, kept with the entry
    if any(getattr(entry, field) != value for field, value in values.items()):  # a save that changes nothing moves no version
        values["version"] = entry.version + 1
    audit.apply_audited_update(db, ctx, entry, "horse_journal_entry", values, context=("horse", horse_id), fields=AUDITED)
    return _read(db, ctx, entry)


@router.post("/{entry_id}/follow-up-done", response_model=JournalRead)
def follow_up_done(horse_id: uuid.UUID, entry_id: uuid.UUID, ctx: TenantContext = Depends(journal_access), db: Session = Depends(get_db)) -> JournalRead:
    """Tick off an open follow-up without writing an entry: anyone with the journal may (as they may clear it by writing one)."""
    entry = _entry_or_404(db, ctx, horse_id, entry_id, lock=True)
    if db.scalar(_open_follow_ups(ctx).where(HorseJournalEntry.id == entry.id)) is None:
        raise HTTPException(status.HTTP_409_CONFLICT, detail={"code": "follow_up_not_open", "message": "This follow-up is no longer open"})
    done = create_scoped(db, ctx, HorseJournalFollowUpDone, entry_id=entry.id, follow_up_on=entry.follow_up_on)
    audit.created(db, ctx, done, "horse_journal_follow_up", context=("horse", horse_id), fields=("follow_up_on",))
    commit_and_refresh(db, done)
    return _read(db, ctx, entry)


@router.post("/{entry_id}/finalize", response_model=JournalRead)
def finalize_entry(
    horse_id: uuid.UUID,
    entry_id: uuid.UUID,
    if_match: str | None = Header(default=None),
    ctx: TenantContext = Depends(journal_access),
    db: Session = Depends(get_db),
) -> JournalRead:
    """Freeze the entry: its text and marks never change again (a later correction is a separate dated addition)."""
    entry = _entry_or_404(db, ctx, horse_id, entry_id, lock=True)
    _require_own_draft(ctx, entry)
    ensure_current(if_match, entry.version, "horse_journal_entry", entry.id)
    if not entry.body.strip() and not entry.marks:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail="An entry needs some text or at least one mark before it is finalized")
    values = {"status": JOURNAL_FINAL, "finalized_at": datetime.now(timezone.utc), "finalized_by": ctx.user.id, "version": entry.version + 1}
    values["updated_by"] = ctx.user.id  # in the same write: once final, the database refuses a second one
    audit.apply_audited_update(db, ctx, entry, "horse_journal_entry", values, context=("horse", horse_id), fields=AUDITED)
    return _read(db, ctx, entry)


@router.post("/{entry_id}/corrections", response_model=JournalRead, status_code=status.HTTP_201_CREATED)
def add_correction(
    horse_id: uuid.UUID,
    entry_id: uuid.UUID,
    payload: CorrectionWrite,
    ctx: TenantContext = Depends(journal_access),
    db: Session = Depends(get_db),
) -> JournalRead:
    """A dated addition to a FINALIZED entry, by its author, an admin or an owner. The entry itself stays exactly as finalized."""
    entry = _entry_or_404(db, ctx, horse_id, entry_id, lock=True)
    if entry.status != JOURNAL_FINAL:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail={"code": "journal_entry_not_final", "message": "A draft is edited directly; corrections are added to finalized entries"},
        )
    if not _may_change(ctx, entry):
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Only the author, an admin or an owner may add a correction to this entry")
    # Capped at the size the PDF can hold (the entry is locked, so two requests cannot both pass): a larger entry could never be printed or emailed.
    count, characters = db.execute(
        select(func.count(), func.coalesce(func.sum(func.length(HorseJournalCorrection.body)), 0)).where(HorseJournalCorrection.entry_id == entry.id)
    ).one()
    if count >= journal_pdf.MAX_CORRECTIONS or characters + len(payload.body) > journal_pdf.MAX_CORRECTION_CHARACTERS:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail={"code": "journal_corrections_full", "message": "This entry has as many corrections as the PDF can hold. Add a new journal entry instead."},
        )
    # Authors are set on the INSERT: the table is append-only, so a later stamping UPDATE would be refused.
    correction = create_scoped(db, ctx, HorseJournalCorrection, entry_id=entry.id, body=payload.body, created_by=ctx.user.id, updated_by=ctx.user.id, created_at=datetime.now(timezone.utc))
    audit.created(db, ctx, correction, "horse_journal_correction", context=("horse", horse_id), fields=())
    commit_and_refresh(db, correction)
    return _read(db, ctx, entry)


@router.delete("/{entry_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_draft(
    horse_id: uuid.UUID,
    entry_id: uuid.UUID,
    if_match: str | None = Header(default=None),
    ctx: TenantContext = Depends(journal_access),
    db: Session = Depends(get_db),
) -> Response:
    """Delete an entry that is still a DRAFT (its author, an admin or an owner). A finalized entry is never deleted: 409, and the
    database refuses it too. It is gone for good; the horse's history records that it was deleted, not what it said."""
    entry = _entry_or_404(db, ctx, horse_id, entry_id, lock=True)
    _require_own_draft(ctx, entry)
    ensure_current(if_match, entry.version, "horse_journal_entry", entry.id)
    audit.deleted(db, ctx, entry, "horse_journal_entry", context=("horse", horse_id), fields=AUDITED)
    db.delete(entry)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)



# --- the entry as a PDF ----------------------------------------------------------------------------------------------------------

MAX_LISTED_CHARACTERS = 20


def _pdf_document(db: Session, ctx: TenantContext, entry: HorseJournalEntry) -> journal_pdf.JournalPdfDocument:
    """The finalized entry as the PDF layer wants it: strings and numbers read from this organization's records only."""
    horse = get_scoped_or_404(db, ctx, Horse, entry.horse_id)
    owner = get_scoped_or_404(db, ctx, Customer, horse.owner_customer_id)
    organization = db.get(Organization, ctx.organization_id)
    zone = organization_zone(db, ctx.organization_id)
    read = _read(db, ctx, entry)
    marks = tuple(
        journal_pdf.PdfMark(number=mark.number or position, side=mark.side, tool=mark.tool, points=tuple((float(x), float(y)) for x, y in mark.points), note=mark.note, thick=mark.thick)
        for position, mark in enumerate(read.marks, start=1)
    )
    return journal_pdf.JournalPdfDocument(
        language=organization.document_language or "sv",  # an organization that has chosen none prints Swedish, as its invoice mail does
        organization_name=organization.name,
        number=entry.horse_number,
        horse_name=horse.name,
        owner_name=owner.name,
        visit=entry.visit_at.astimezone(zone).strftime("%Y-%m-%d"),  # the date only, as the owner wants it; the day in the organization's time zone
        practitioner=entry.practitioner_name,
        follow_up_on=entry.follow_up_on.isoformat() if entry.follow_up_on else None,
        body=entry.body,
        diagram_version=entry.diagram_version,
        marks=marks,
        finalized_by=read.finalized_by_name or "-",
        finalized_on=entry.finalized_at.astimezone(zone).strftime("%Y-%m-%d"),
        corrections=tuple(journal_pdf.PdfCorrection(date=c.created_at.astimezone(zone).strftime("%Y-%m-%d"), author=c.created_by_name or "-", body=c.body) for c in read.corrections),
        logo=organization.logo.content if organization.logo is not None else None,
    )


def _download_name(document: "journal_pdf.JournalPdfDocument") -> str:
    """"Journal entry no. 2 - Blixten": the number and the horse tell the files apart in a downloads folder or an inbox."""
    return f"Journalanteckning nr {document.number} - {document.horse_name}" if document.language == "sv" else f"Journal entry no. {document.number} - {document.horse_name}"


def render_entry_pdf(db: Session, ctx: TenantContext, horse_id: uuid.UUID, entry_id: uuid.UUID) -> tuple[bytes, str]:
    """The PDF of a FINALIZED entry of this organization and its download name. A draft has none (409): it can still change."""
    entry = _entry_or_404(db, ctx, horse_id, entry_id)
    if entry.status != JOURNAL_FINAL:
        raise HTTPException(status.HTTP_409_CONFLICT, detail={"code": "journal_entry_not_final", "message": "Only a finalized entry has a PDF"})
    document = _pdf_document(db, ctx, entry)
    db.commit()  # no transaction is open while rendering (this request only read)
    try:
        return journal_pdf.render_pdf(document), display_filename(_download_name(document))
    except UnsupportedCharacters as error:
        listed = [{"character": f"U+{ord(char):04X}", "reason": why} for char, why in list(error.found.items())[:MAX_LISTED_CHARACTERS]]
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "code": error.code,
                "message": "This entry contains characters the PDF renderer cannot draw correctly, so no PDF was created. This is a limitation of the renderer, not of the entry.",
                "characters": listed,
                "total": len(error.found),
            },
        ) from error
    except (DocumentTooLarge, journal_pdf.NoPicture) as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail={"code": error.code, "message": getattr(error, "message", str(error))}) from error


@router.get(
    "/{entry_id}/pdf",
    response_class=Response,
    dependencies=[Depends(rate_limit.heavy)],
    responses={200: {"content": {"application/pdf": {}}, "description": "The PDF of a finalized journal entry"}},
)
def download_pdf(horse_id: uuid.UUID, entry_id: uuid.UUID, ctx: TenantContext = Depends(journal_access), db: Session = Depends(get_db)) -> Response:
    """The PDF of a finalized entry, made from the stored entry on each request (nothing is stored; a later correction shows on the next one)."""
    content, filename = render_entry_pdf(db, ctx, horse_id, entry_id)
    return Response(
        content=content,
        media_type="application/pdf",
        headers={"Content-Disposition": content_disposition(filename), "Content-Length": str(len(content)), "ETag": f'"{hashlib.sha256(content).hexdigest()}"', "X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"},
    )


# --- the whole organization: drafts to finish and follow-ups to do, for the dashboard -------------------------------------------

overview = APIRouter(prefix="/api/journal", tags=["horse journal"])


def _my_drafts(ctx: TenantContext):
    """Drafts this person can finish: an owner or an admin any draft of the organization, an employee their own."""
    query = scoped_select(HorseJournalEntry, ctx).where(HorseJournalEntry.status == JOURNAL_DRAFT)
    if ctx.role not in CHANGE_ANY:
        query = query.where(HorseJournalEntry.created_by == ctx.user.id)
    return query


def _open_follow_ups(ctx: TenantContext):
    """Entries whose follow-up is still to do: not ticked off, and not replaced by a later entry of the same horse (draft or
    finalized, but not an untouched empty one) that sets a follow-up date of its own, or whose visit is on or after the date (so a
    second note the same day does not). That leaves at most one per horse. Inactive horses are left out. Everyone with the journal sees all of them (they may read every entry)."""
    later = aliased(HorseJournalEntry)
    zone = select(func.coalesce(Organization.timezone, FALLBACK_ZONE)).where(Organization.id == ctx.organization_id).scalar_subquery()
    return (
        scoped_select(HorseJournalEntry, ctx)
        .join(Horse, (Horse.organization_id == HorseJournalEntry.organization_id) & (Horse.id == HorseJournalEntry.horse_id))
        .where(
            Horse.active,
            HorseJournalEntry.follow_up_on.is_not(None),
            ~exists().where(
                HorseJournalFollowUpDone.organization_id == HorseJournalEntry.organization_id,
                HorseJournalFollowUpDone.entry_id == HorseJournalEntry.id,
                HorseJournalFollowUpDone.follow_up_on == HorseJournalEntry.follow_up_on,
            ),
            ~exists().where(
                later.organization_id == HorseJournalEntry.organization_id,
                later.horse_id == HorseJournalEntry.horse_id,
                tuple_(later.visit_at, later.number) > tuple_(HorseJournalEntry.visit_at, HorseJournalEntry.number),
                # "New entry" saves an empty draft at once: opening one and leaving must not lose the follow-up.
                or_(later.status == JOURNAL_FINAL, func.btrim(later.body) != "", func.jsonb_array_length(later.marks) > 0, later.follow_up_on.is_not(None)),
                or_(later.follow_up_on.is_not(None), func.date(func.timezone(zone, later.visit_at)) >= HorseJournalEntry.follow_up_on),
            ),
        )
    )


@overview.get("/follow-ups", response_model=list[JournalSummary])
def list_follow_ups(
    q: str | None = Query(default=None, max_length=255, description="The text, who did it, the entry number, the horse or its owner contains"),
    page: Pagination = Depends(pagination),
    sort: Sorting = Depends(sorting),
    ctx: TenantContext = Depends(journal_access),
    db: Session = Depends(get_db),
) -> list[JournalSummary]:
    """Every horse waiting for a follow-up, the earliest date first (so what has passed comes on top)."""
    columns = {
        "follow_up": HorseJournalEntry.follow_up_on,
        "horse": func.lower(Horse.name),
        "owner": func.lower(Customer.name),
        "visit": HorseJournalEntry.visit_at,
        "by": func.lower(HorseJournalEntry.practitioner_name),
    }
    query = (
        _open_follow_ups(ctx)
        .add_columns(Horse.name, Customer.name)
        .join(Customer, (Customer.organization_id == Horse.organization_id) & (Customer.id == Horse.owner_customer_id))
    )
    if q:
        pattern = contains_pattern(q)
        query = query.where(or_(_matches(q), Horse.name.ilike(pattern, escape="\\"), Customer.name.ilike(pattern, escape="\\")))
    ordered = sorted_by(query, sort, columns, (HorseJournalEntry.follow_up_on.asc(), HorseJournalEntry.number.asc()))
    rows = db.execute(ordered.limit(page.limit).offset(page.offset)).all()
    names = _names(db, [entry for entry, _, _ in rows])
    return [
        JournalSummary(
            id=e.id, number=e.horse_number, horse_id=e.horse_id, horse_name=horse_name, owner_name=owner_name, visit_at=e.visit_at,
            practitioner_name=e.practitioner_name, status=e.status, follow_up_on=e.follow_up_on, mark_count=len(e.marks),
            preview=e.body.strip()[:PREVIEW_LENGTH], version=e.version, created_by=e.created_by, created_by_name=names.get(e.created_by),
        )
        for e, horse_name, owner_name in rows
    ]


@overview.get("/summary", response_model=DraftOverview)
def draft_summary(ctx: TenantContext = Depends(journal_access), db: Session = Depends(get_db)) -> DraftOverview:
    due = _open_follow_ups(ctx).where(HorseJournalEntry.follow_up_on <= organization_today(db, ctx.organization_id))
    drafts, follow_ups_due = db.execute(
        select(*(select(func.count()).select_from(query.subquery()).scalar_subquery() for query in (_my_drafts(ctx), due)))
    ).one()
    return DraftOverview(drafts=drafts, follow_ups_due=follow_ups_due)


@overview.get("/drafts", response_model=list[JournalSummary])
def list_drafts(
    q: str | None = Query(default=None, max_length=255, description="The text, who did it, or the entry number contains"),
    page: Pagination = Depends(pagination),
    sort: Sorting = Depends(sorting),
    ctx: TenantContext = Depends(journal_access),
    db: Session = Depends(get_db),
) -> list[JournalSummary]:
    """The drafts this person can finish, oldest visit first (what has waited longest), across all horses of the organization."""
    columns = {
        "number": HorseJournalEntry.horse_number,
        "horse": func.lower(Horse.name),
        "visit": HorseJournalEntry.visit_at,
        "by": func.lower(HorseJournalEntry.practitioner_name),
        "marks": func.jsonb_array_length(HorseJournalEntry.marks),
        "follow_up": HorseJournalEntry.follow_up_on,
    }
    query = (
        _my_drafts(ctx)
        .add_columns(Horse.name)
        .join(Horse, (Horse.organization_id == HorseJournalEntry.organization_id) & (Horse.id == HorseJournalEntry.horse_id))
    )
    if q:
        query = query.where(_matches(q))
    rows = db.execute(sorted_by(query, sort, columns, (HorseJournalEntry.visit_at.asc(), HorseJournalEntry.number.asc())).limit(page.limit).offset(page.offset)).all()
    names = _names(db, [entry for entry, _ in rows])
    return [
        JournalSummary(
            id=e.id, number=e.horse_number, horse_id=e.horse_id, horse_name=horse_name, visit_at=e.visit_at, practitioner_name=e.practitioner_name,
            status=e.status, follow_up_on=e.follow_up_on, mark_count=len(e.marks), preview=e.body.strip()[:PREVIEW_LENGTH], version=e.version,
            created_by=e.created_by, created_by_name=names.get(e.created_by),
        )
        for e, horse_name in rows
    ]
