# Journal entry PDF: download and email to the horse's owner

Status: approved 2026-12-22. Slices 1 (PDF) and 2 (email) built; the organization export and hard delete cover `journal_emails` (the export lists the tables of the delete list). Not deployed. Changes while building: both pictures are always drawn (owner), and the PDF fonts moved to `app/core/pdf` (owner).

## Intent

On a finalized journal entry, a member can download it as a PDF and email that PDF to the horse's owner, so the owner gets a written record of the visit.

## Decided by the owner (2026-12-22)

- Scope is ONE entry (a visit), not a horse's whole journal.
- Only FINALIZED entries. A draft has no PDF and cannot be sent.
- The recipient is the horse's OWNER customer. The form shows that customer's email and it CANNOT be changed (owner decision 2026-12-22; the request carries no address, an owner with none gets 409 `owner_has_no_email`). (The stable customer is not offered.)
- The PDF is made fresh on each request, not stored. Corrections added later therefore appear on the next download.
- The 2026-10-14 rule STANDS: customers have no default access to the journal, and owning a horse confers none. A send is the practitioner's own active decision, made per entry when they judge the owner should have it. Nothing is sent automatically, in bulk or on a schedule, and the owner gets one PDF, no login and no read access. The log records who decided and when.

## Goals / non-goals

Goals: a clear one-entry PDF with both horse pictures and the numbered marks, the notes and the dated corrections; a download button and a "Send to owner" form on the entry page; every send logged.

Non-goals (not built): a PDF of a whole horse journal or a date range, stored/frozen PDF artifacts, sending to the stable, scheduled or automatic sending, reminders, a new message-template setting, the organization logo, a customer-facing page, queueing sends behind the request (like invoice mail, the send happens in the request and a failure is shown at once).

## Constraints

- Tenant isolation in every step: the entry is read with the horse id AND the organization id; a foreign or random id is the one 404. The owner customer is resolved inside the organization.
- Roles: the journal's own roles (owner, admin, employee). Accountant and viewer get 403, judged before anything is looked up, as the rest of the journal does.
- Reuse, do not invent: ReportLab and the shared PDF fonts in `app/core/pdf` (moved there from the invoice module on 2026-12-22 at the owner's request, so the horse module does not depend on invoicing) (unsupported characters fail clearly with 422, long text paginates, nothing is truncated), `app/core/email.py` for sending, the invoice mail's send flow (log, daily limit, history event, subject/message form).
- The PDF is built from the stored entry only and does no calculation.

## Approaches for the horse pictures (the one real technical choice)

The pictures are one 877 KB SVG (a single path) with the marks drawn over it in the browser, as fractions of the picture.

1. **A bundled PNG per side, marks drawn as vectors (chosen).** Convert the engraving once to a PNG (the right side is the mirror, as in the browser) and commit it as a backend asset. ReportLab places it and draws the O, X, line and arrow on top, plus the number badges. Small, fast, deterministic, no new dependency. Cost: a one-off conversion step, and a new picture version means a new PNG.
2. **svglib at request time.** Draws the SVG as vectors. Adds a dependency and re-parses an 877 KB path on every PDF. Rejected.
3. **Convert the path into ReportLab drawing code.** Sharp at any zoom, but a huge generated file. Rejected as more than needed.

The entry stores `diagram_version`; the PDF picks the matching asset. A version with no asset fails with a clear error, never a wrong picture.

## Design

**Backend** (`backend/app/modules/equine/`):
- `journal_pdf.py`: builds the document from the entry, its horse, owner name, practitioner, corrections and the organization's name/document language, and renders it. Layout: header (organization, "Journal entry no. N"), a facts block (horse, owner, visit date and time, practitioner, follow-up date), the left and right pictures with numbered marks and a short list ("1. X", "2. Arrow"), the notes, the dated corrections, "finalized by ... on ...", page numbers. The linked order is not printed.
- `GET /api/horses/{horse_id}/journal/{entry_id}/pdf`: returns the PDF. Draft: refused with a clear error. 422 for characters the fonts cannot draw.
- `GET .../email-draft`: the owner's email, a default subject and message (Swedish or English by the organization's document language).
- `POST .../email`: sends the PDF as an attachment, from the same sender setup as invoice mail, replies to the organization's email else the sender. Logged and counted against the daily limit; a failed attempt is kept.
- New table `journal_emails` (migration): organization, entry, to, subject, status, error word, sha256 of the attachment, sender, time. Tenant-owned with a composite same-organization key to the entry. History event on the entry. Must be removed on organization hard delete and included in the organization export (checked against the existing deletion/export lists).

**Frontend** (`frontend/features/journal/`): on a finalized entry, "Download PDF" and "Send to owner". The send panel mirrors the invoice one (to, subject, message, a plain notice that the whole entry text goes to the owner (the decision is theirs to make), result and the send log). The PDF is fetched through the existing backend-for-frontend route.

## Slices

1. PDF build + download endpoint + button (tests: content, both sides, marks position mapping, corrections, draft refused, roles, cross-tenant 404, unsupported characters, long text).
2. Email: table + migration, draft and send endpoints, log, limit, history, panel (tests: owner without email, edited address, provider down, daily limit, cross-tenant, role, log has hash and no text).
3. Organization export and hard-delete coverage, architecture doc, TODO and CHANGELOG.

## Calls I made (change any of them)

- All three journal roles may send, including an employee for an entry written by someone else.
- Document language follows the organization's setting; one layout for both languages.
- No logo and no stable name in V1.
- Subject default "Journal entry no. N for <horse>" (Swedish equivalent).

## Open for the builder

Exact layout and fonts sizes; the PNG resolution (about 1600 px wide is expected to be enough); whether the mirror uses the same coordinates as the browser (verify against the editor with a test before drawing marks).
