# Audit fixes (2026-12-25) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fix the seven findings of the 2026-12-25 whole-repository audit.

**Architecture:** Seven independent slices, one commit each. Tasks 1-4 need no migration; tasks 5 and 6 add one each; task 7 needs an outside service.

**Tech Stack:** FastAPI, SQLAlchemy, Alembic, PostgreSQL, Next.js. No new dependency.

**Spec:** the audit findings, restated under each task's "Problem".

## Global Constraints

- Branch `fix/audit-2026-12-25` from `main`. Stage files by name.
- Every query filters on `organization_id` taken from the tenant context.
- Tests: only the affected files, never the full backend suite. One database test run at a time. Start the database with `docker compose up -d postgres-test`; run from `backend/` with `uv run pytest tests/<file> -q`.
- Status colours only through `frontend/lib/status.ts` and `docs/status-colours.md`.
- Each task: failing test, code, passing test, `TODO.md` and `CHANGELOG.md`, commit.
- Frontend changes: `npm run typecheck`, `npm run lint`, and the affected Vitest files.
- Nothing is merged or deployed without the owner asking. Tasks 5 and 6 carry migrations.

## Review Focus

1. Invoice fully credited after a reminder: no fee is offered or accepted (task 6).
2. Two reminders on one invoice: only the latest fee can be paid, once (task 6).
3. An email stuck as "sending": shown as "may have been sent", still counted in the daily allowance (task 5).
4. Browser closes during an export: the export slot is freed (task 2).
5. Heartbeat address unreachable: the job still succeeds (task 7).

---

### Task 1: Put the organization's own settings in the export

**Problem:** the "complete copy" has no row from `organizations` (legal name, address, bank details, payment terms, email texts).

**Files:** Modify `backend/app/core/organization_export.py` (`stream_export`, `README`). Test `backend/tests/test_organization_export.py`.

**Interfaces:** Produces `organization.json` at the ZIP root: one JSON object, the whole `organizations` row.

- [ ] Test `test_export_holds_the_organizations_own_settings`: set `bankgiro` and `invoice_email_message`; assert `organization.json` has both values and `id` of this organization, and that the other organization's name appears nowhere in it.
- [ ] Run it: fails, no `organization.json`.
- [ ] Write the entry with `SELECT to_jsonb(o)::text FROM organizations o WHERE o.id = :org`, inside the same snapshot; add its line to `README`.
- [ ] Run the file: passes. Commit `fix: include the organization's settings in its export`.

### Task 2: Cap running exports

**Problem:** each export holds one of 12 request slots until the download ends.

**Files:** Modify `backend/app/core/admission.py`. Test `backend/tests/test_admission.py`.

**Interfaces:** Produces `MAX_RUNNING_EXPORTS = 2` for path `/api/organization/export`; a third gets 429, code `export_busy`, message "Other copies are being prepared. Try again in a few minutes.", `Retry-After: 60`.

- [ ] Test `test_a_third_export_is_refused_while_two_run_and_others_still_get_in`: two held export requests, third is 429, an ordinary request is served.
- [ ] Test `test_an_export_that_fails_or_is_cancelled_frees_its_place` (Review Focus 4).
- [ ] Run: both fail.
- [ ] Count in the middleware: increment before any `await`, decrement in `finally`. 429 rather than 503, because the web proxy replaces every 5xx with a generic message.
- [ ] Run the file: passes. Commit `fix: exports can no longer use up the request slots`.

### Task 3: Record who assigned currencies

**Problem:** `assign_currency` changes many orders with no history entry.

**Files:** Modify `backend/app/modules/sales/api.py` (`assign_currency`), `frontend/lib/history-labels.ts`. Test `backend/tests/test_transaction_currency.py`.

- [ ] Test: after assigning, the history holds one event: entity `organization`, action `currency_assigned`, changes `{"orders": {"from": None, "to": "<n> orders set to <CUR>"}}`. Assigning with nothing to assign adds no event.
- [ ] Run: fails.
- [ ] `audit.record(...)` in the same transaction, only when `assigned > 0`; label "Currency assigned to earlier orders".
- [ ] Run the file and the history-label Vitest: pass. Commit `fix: assigning a currency to earlier orders is recorded in the history`.

### Task 4: Move the shared sales rules out of the web file

**Problem:** `sales/booking.py` imports private functions from `sales/api.py`.

**Files:** Create `backend/app/modules/sales/service.py`. Modify `sales/api.py`, `sales/booking.py`.

**Interfaces:** Produces `lock_transaction(db, ctx, transaction_id)`, `require_draft(tx, what="changed")`, `new_line_values(db, ctx, line, path=(), *, customer_id, on_date)`. Signatures unchanged apart from the names. Their helpers move with them.

- [ ] Pure move: no behaviour change, no new test.
- [ ] Run `test_appointment_orders.py`, `test_appointments.py`, `test_counter_sales.py`, `test_completion_validation.py`, `test_custom_field_references.py` and the sales tests that use `/api/transactions`: pass before and after.
- [ ] Commit `refactor: shared order rules live in sales/service.py`.

### Task 5: Record an email before sending it (migration)

**Problem:** invoice, receipt and journal emails are sent first and saved afterwards. A failed save leaves no trace, and the person sends again.

**Files:**
- New migration: status check of `invoice_emails`, `receipt_emails`, `journal_emails` also allows `sending`.
- Modify `invoicing/models.py`, `equine/models.py`, `invoicing/emailing.py`, `invoicing/receipt_emailing.py`, `equine/journal_emailing.py`.
- Modify `frontend/features/invoices/EmailInvoicePanel.tsx`, `frontend/features/journal/SendToOwnerPanel.tsx`, `frontend/lib/status.ts`, `docs/status-colours.md`.
- Test `test_invoice_email.py`, `test_receipt_email.py`, `test_journal_email.py`.

**Interfaces:** All three senders: take the allowance lock, count, save the row (and reminder PDF) with status `sending`, commit, send, update status and write the history, commit. Label for `sending`: "Unknown: may have been sent", warning tone.

- [ ] Test per sender: `mail.send` raises; the row is still listed with status `sending`.
- [ ] Test `test_an_email_stuck_as_sending_counts_toward_the_days_allowance` (Review Focus 3).
- [ ] Run: fail.
- [ ] Migration on the current head (`uv run alembic heads`), then the three senders and the two screens.
- [ ] `emailed_invoice_ids` stays `("sent", "queued")`.
- [ ] Run the three files and the two panels' tests: pass. Commit `fix: an email is recorded before it is sent`.

### Task 6: Let a reminder fee be paid (migration)

**Problem:** a reminder PDF asks for outstanding + fee, but a payment above the outstanding amount is refused.

**Files:**
- New migration: `invoice_payments.fee_amount NUMERIC(12,2) NOT NULL DEFAULT 0`; check becomes `amount <> 0 OR fee_amount <> 0`.
- Modify `invoicing/models.py`, `invoicing/schemas.py`, `invoicing/payments.py`, the invoice detail read, `frontend/features/invoices/PaymentsPanel.tsx`.
- Test `test_invoice_payments.py`.

**Interfaces:**
- `unpaid_reminder_fee(db, organization_id, invoice_id) -> Decimal`: the fee of the latest reminder with status `sent`, `queued` or `sending`, less the sum of `fee_amount` paid; never below 0; 0 when credit notes leave nothing owed.
- `PaymentCreate.amount` may be 0 when `fee_amount` > 0; new field `fee_amount`, default 0.
- Invoice detail gains `reminder_fee_unpaid`; a payment read gains `fee_amount`.
- `amount` still means money toward the invoice, so paid, outstanding and refund due are unchanged.

- [ ] Test: 1 000 invoice, 60 reminder fee: `amount=1000, fee_amount=60` is accepted; status paid, refund due 0.
- [ ] Test: fee above the unpaid fee is refused (`payment.fee_too_much`); a fee-only payment on a paid invoice is accepted.
- [ ] Test: reversing a payment gives the fee back as unpaid.
- [ ] Tests for Review Focus 1 and 2.
- [ ] Run: fail.
- [ ] Migration, service (reversal copies `-fee_amount`; history text names the fee), then a "Reminder fee" field shown and prefilled only when a fee is unpaid.
- [ ] Run the file and the payments panel tests: pass. Commit `fix: a reminder fee can be recorded as paid`.

### Task 7: Be told when background jobs stop working

**Deferred by the owner on 2026-12-25: not part of this run.**

**Problem:** a job that fails for good only writes a log line.

**Files:** Modify `backend/app/core/config.py`, `backend/app/worker/tasks.py`, `.env.example`, `deploy/coolify/worker.yml`, `docs/deployment.md`. Test in a new `backend/tests/test_worker_heartbeat.py`.

**Interfaces:** Setting `heartbeat_url: str | None = None`. `report_failed_jobs` (every 10 minutes) requests it only when there are no failed jobs.

- [ ] Tests: pinged when nothing failed; not pinged when a job failed; unreachable address does not raise (Review Focus 5); no address, no request.
- [ ] Run: fail.
- [ ] `urllib.request.urlopen(url, timeout=8)`, failures logged without the address.
- [ ] Run: pass. Commit `feat: the worker reports a heartbeat while no job has failed`.
- [ ] Owner: create a check at a heartbeat service (for example healthchecks.io), alerting `support@bygdell.solutions`, and set `HEARTBEAT_URL` in Coolify. Missing pings then mean a failed job or a dead worker.
