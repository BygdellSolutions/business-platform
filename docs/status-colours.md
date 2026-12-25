# Status colours — one meaning per colour

Every status, badge, notice and status text in the app takes its colour from a **tone**. A tone means the same thing on every
screen. Tones live in `frontend/app/globals.css` (`tone-*`, `badge`, `tint`, `tone-text`) and are named in `frontend/lib/status.ts` (`TONE`).

## Rules for new work

1. Pick the tone by what the status MEANS (table below), not by what looks nice.
2. A status label is `<span className="badge tone-…">`; a notice is `<Notice>` (or `tint tone-…`); inline status text is `tone-… tone-text`.
3. A date someone must act on (follow-up, due date, expiry) uses `dueState(day, today)` from `lib/status.ts`: red once passed,
   amber today and within 7 days, green after. Never compare dates and choose a colour by hand. The words are "overdue" (past) and "due" (today).
4. Never write a raw colour class (`text-red-700`, `bg-amber-100`, …). `lib/status-colours.test.ts` fails the build if you do.
   For a border or ring use the variable: `border-(--danger)`, `ring-(--danger)`.
5. A yes/no value shown for reading (list column, detail page, history, a custom field) is `<YesNo yes={…} />`: a badge, green for Yes, grey for No, the same look as Active / Inactive. Form inputs (a Yes/No select) and the printed invoice document stay plain text.
6. A row or card shows ONE box: its state (Open, Requested, Draft …). A follow-up or due date is plain text after it (`Open · follow up 16 Oct`).
   Urgency is the tone: on the state box when its own tone is free (invoice list, Return column: the box itself says Overdue, Due or Open), otherwise on the date text (`tone-… tone-text`) with "(overdue)" / "(due)".
   Never add a second box such as "Follow-up overdue 16 Oct" or "Open [overdue]". A list of due items (the Follow-ups page) gets its own Status column holding the `dueState` badge; the date column stays a plain date.
7. The same state has the same tone everywhere it appears (list, detail page, dashboard). A new state goes into the table below in the same change.

## Tones

| Tone | Colour | Means |
|---|---|---|
| `tone-danger` | red | overdue, failed, out of stock, a problem to fix, destructive |
| `tone-warning` | amber | needs action soon: draft, due today / within 7 days, low stock, money to pay back, unsaved |
| `tone-success` | green | done or healthy: paid, completed, finalized, in stock, upcoming / on track, ready |
| `tone-info` | blue | in flight, informational: issued, unpaid, incoming |
| `tone-primary` | strong blue | waiting on someone else: waiting for stock / delivery, invoiced, links |
| `tone-purple` | purple | partway: partially paid, partially fulfilled, partly invoiced |
| `tone-neutral` | grey | finished or inactive: cancelled, credited, fulfilled, inactive |
| `tone-orange` | orange | an open case to handle: open return, not invoiced |
| `tone-teal` | teal | communication: sent |

## Every status today

| Where | State | Tone |
|---|---|---|
| Invoice | Draft | warning |
| Invoice | Issued / Unpaid | info |
| Invoice | Partially paid | purple |
| Invoice | Paid | success |
| Invoice | Credited, Partly credited | neutral |
| Invoice | Sent | teal |
| Email log (invoice, receipt, journal) | Unknown: may have been sent | warning |
| Invoice | Return open | orange |
| Invoice | Overdue (due date passed, still owing) | danger |
| Invoice list, Return column | Overdue (date passed) / Due (today) / Open (later) | danger / warning / orange (the box says which; date is plain text) |
| Invoice list / payments | Refund due | warning |
| Return case | Requested, Goods received / Approved / Credited / Rejected | warning / info / success / neutral |
| Return case | follow-up overdue / due | danger / warning (`dueState`) |
| Journal follow-ups | Overdue / Today, Within 7 days / Upcoming | danger / warning / success (`dueState`) |
| Journal entry | Draft / Finalized | warning / success |
| Journal editor | unsaved changes; entry changed elsewhere | warning |
| Transaction | Draft | warning |
| Transaction | Completed, Paid | success |
| Transaction | Cancelled | neutral |
| Transaction (invoicing) | Not invoiced | orange |
| Transaction (invoicing) | Waiting for delivery | primary |
| Transaction (invoicing) | Invoice draft | warning (same as an invoice Draft) |
| Transaction (invoicing) | Partly invoiced / Invoiced | purple / primary |
| Delivery (incoming stock) | Expected / Partly received / Received / Cancelled | info / purple / success / neutral |
| Appointment | Scheduled / Cancelled | info / neutral |
| Appointment's order | Draft / Completed / Cancelled | as a transaction |
| Invitation | Expired | danger |
| Stock | Out of stock / Low stock / Incoming / In stock | danger / warning / info / success |
| Backorder | Waiting for stock / Partially fulfilled / Ready to fulfill / Fulfilled, Cancelled | primary / purple / success / neutral |
| Any Yes / No shown for reading (Tracks stock, F-tax, a custom yes/no field, history) | Yes / No | success / neutral (`YesNo`, same look as Active / Inactive) |
| Active flag | Active / Inactive | success / neutral |
| Price | a discount on an item | success |
| Forms | validation error, required marker | danger |
| Notices | info / warning / error | neutral / warning / danger |
| Calendar | appointment colour = the practitioner (not a status); clash ring, "now" line | danger |

Exceptions the test allows: diagram drawing colours (hex), which are artwork, not status.
