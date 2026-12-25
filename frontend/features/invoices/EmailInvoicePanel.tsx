"use client";

import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";

import { useOrgId } from "@/components/shell/org-context";
import { Button } from "@/components/ui/Button";
import { ErrorSummary } from "@/components/ui/ErrorSummary";
import { Notice } from "@/components/ui/Notice";
import { DecimalField, TextAreaField, TextField } from "@/components/ui/Field";
import { apiFetch } from "@/lib/api/client";
import type { InvoiceEmailDraft, InvoiceEmailLog, ReminderDraft } from "@/lib/api/types";
import { problemsFrom, useMutation } from "@/lib/forms";
import { TONE } from "@/lib/status";
import { formatDay } from "@/lib/timestamps";

import { DownloadPdf } from "./DownloadPdf";

const CONTROLS = ["to", "subject", "note", "reminder_due_date", "reminder_fee"] as const;
const DATE = "rounded border border-zinc-400 px-2 py-1 font-normal dark:bg-zinc-900";

/** What a failed attempt means to the person, in plain words (the code is the backend's short word, never the provider's text). */
export function failureText(code: string | null): string {
  switch (code) {
    case "rejected":
      return "The email address was refused. Check it and try again.";
    case "rate_limited":
    case "unavailable":
      return "The email service did not accept it just now. Try again in a moment.";
    default:
      return "Email sending is not working right now. Download the PDF and send it yourself, or try again later.";
  }
}

// "queued" is the mail service accepting the email to deliver it; the app never hears the final delivery, so for the person it is simply Sent.
// "sending" left in the log means the request died before the mail service answered, so nobody knows.
const STATUS_TEXT: Record<string, string> = { sending: "Unknown: may have been sent", sent: "Sent", queued: "Sent", failed: "Not sent" };

/**
 * Email an ISSUED invoice to the customer: the invoice's own PDF is attached, the email comes from the organization's name and replies go
 * to the organization. The address, the subject and the message start from the draft (the customer's address and the organization's
 * pre-made text from Settings, filled in with this invoice's facts) and can be changed before sending; every attempt, including the ones that failed, is listed
 * below. Only the people who do the books see the form; anyone who can read the invoice sees the list.
 */
export function EmailInvoicePanel({
  invoiceId,
  kind = "invoice",
  draft,
  canSend,
  emails,
  timeZone,
  bare = false,
  reminder,
  currency,
  today,
}: {
  /** The invoice's id, or (for a receipt) the id of the order that was paid at the counter. */
  invoiceId: string;
  kind?: "invoice" | "receipt";
  draft: InvoiceEmailDraft;
  canSend: boolean;
  emails: InvoiceEmailLog[];
  timeZone: string | null;
  /** Shown inside a pop-up window, which has the title and the frame already. */
  bare?: boolean;
  /** A payment reminder (the same invoice again, with a new date to pay by and a fee) instead of the first email. */
  reminder?: ReminderDraft;
  currency?: string;
  today?: string;
}) {
  const orgId = useOrgId();
  const router = useRouter();
  const receipt = kind === "receipt";
  const noun = receipt ? "receipt" : "invoice";
  const { pending, error, run } = useMutation();
  const [to, setTo] = useState(draft.to);
  const [subject, setSubject] = useState(draft.subject);
  const [note, setNote] = useState(draft.message);
  const [asReminder, setAsReminder] = useState(false);
  const isReminder = asReminder && reminder !== undefined;
  const [dueDate, setDueDate] = useState(reminder?.due_date ?? "");
  const [fee, setFee] = useState(reminder?.fee ?? "0.00");
  const [result, setResult] = useState<InvoiceEmailLog | null>(null);
  const problems = problemsFrom(error, CONTROLS);
  // A structured refusal ({code, message}) carries its own wording (an invoice that is not issued, the daily limit).
  const general = error !== null && error.kind !== "validation" ? [error.message] : problems.general;

  /** The reminder has its own subject (and shows its date and fee); the person's message is kept. */
  function switchMode(reminderOn: boolean) {
    setAsReminder(reminderOn);
    setResult(null);
    if (reminder) setSubject(reminderOn ? reminder.subject : draft.subject);
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    setResult(null);
    const sent = await run(() => apiFetch<InvoiceEmailLog>(orgId, receipt ? `/invoices/receipts/${invoiceId}/email` : `/invoices/${invoiceId}/email`, { method: "POST", body: { to, subject: subject.trim() === "" ? null : subject, note: note.trim() === "" ? null : note, ...(isReminder ? { reminder_due_date: dueDate, reminder_fee: fee.trim() } : {}) } }));
    if (sent === null) {
      router.refresh(); // the email can be on record even though the request failed
      return;
    }
    setResult(sent);
    if (sent.status !== "failed") setNote(draft.message); // ready for the next one: the pre-made text again
    router.refresh(); // the list below is read again from the server
  }

  return (
    <section aria-label={`Email the ${noun}`} data-testid={`email-${noun}`} className={bare ? "flex flex-col gap-3" : "panel flex max-w-3xl flex-col gap-3"}>
      {!bare && <h2 className="text-lg font-semibold">Email the invoice</h2>}
      {canSend ? (
        <form onSubmit={submit} noValidate aria-label={`Send ${noun} by email`} className="flex flex-col gap-3">
          <TextField label="Send to" name="to" value={to} onChange={setTo} inputMode="email" autoComplete="off" error={problems.byField.to} />
          {draft.to === "" && (
            <p className="text-xs text-secondary" data-testid="no-customer-email">
              This customer has no email address on the invoice. Type one above.
            </p>
          )}
          <TextField label="Subject" name="subject" value={subject} onChange={setSubject} autoComplete="off" error={problems.byField.subject} />
          {isReminder && reminder && (
            <div className="flex flex-col gap-3" data-testid="reminder-fields">
              <p className="text-sm" data-testid="reminder-owed">
                Still owed: <strong>{reminder.outstanding} {currency}</strong>
                {reminder.original_due_date ? ` (was due ${reminder.original_due_date})` : ""}. A reminder PDF with the invoice&apos;s own details is attached.
              </p>
              <label className="flex flex-col gap-1 text-sm font-medium">
                New date to pay by
                <input type="date" name="reminder_due_date" value={dueDate} min={today} onChange={(event) => setDueDate(event.target.value)} className={DATE} />
                {problems.byField.reminder_due_date && (
                  <span className="text-sm font-normal tone-danger tone-text" data-testid="error-reminder_due_date">
                    {problems.byField.reminder_due_date.join(" ")}
                  </span>
                )}
              </label>
              <DecimalField label={`Reminder fee (${currency}, 0 – ${reminder.max_fee.replace(/\.00$/, "")})`} name="reminder_fee" value={fee} onChange={setFee} error={problems.byField.reminder_fee} />
            </div>
          )}
          <TextAreaField label="Message (optional)" name="note" value={note} onChange={setNote} rows={6} error={problems.byField.note} />
          <p className="text-xs text-secondary">
            {receipt
              ? "The receipt is attached as a PDF, after what was paid and how. "
              : isReminder
                ? "A reminder PDF is attached: the invoice again, with what is still owed, the fee and the new date to pay by. "
                : "The invoice is attached as a PDF, after the invoice number, amount, due date and payment details. "}
            The email comes from your organization&apos;s name and replies go to your organization.
          </p>
          <ErrorSummary messages={general} />
          {result !== null &&
            (result.status === "failed" ? (
              <Notice tone="warning" testId="email-failed">
                {failureText(result.error)}
              </Notice>
            ) : (
              <Notice testId="email-sent">{receipt ? "Receipt" : isReminder ? "Reminder" : "Invoice"} sent to {result.to_email}.</Notice>
            ))}
          <div className="flex flex-wrap gap-2">
            <Button type="submit" disabled={pending || to.trim() === ""} data-testid="send-invoice-email">
              {pending ? "Sending…" : isReminder ? "Send reminder" : receipt ? "Send receipt by email" : "Send email"}
            </Button>
            {reminder && (
              <Button type="button" variant="tonal" disabled={pending} onClick={() => switchMode(!asReminder)} data-testid="toggle-reminder">
                {asReminder ? "Back to the invoice email" : "Send reminder"}
              </Button>
            )}
          </div>
        </form>
      ) : (
        <p className="text-sm text-secondary">{receipt ? "Only people who can change records can email receipts." : "Only owners, admins and accountants can email invoices."}</p>
      )}
      {emails.length === 0 ? (
        <p className="text-sm text-secondary" data-testid="no-invoice-emails">
          Not emailed yet.
        </p>
      ) : (
        <ul className="flex flex-col gap-1 text-sm" data-testid="invoice-emails">
          {emails.map((email) => (
            <li key={email.id} data-testid="invoice-email" className="flex flex-wrap gap-x-3">
              <span className={email.status === "sending" ? `font-medium tone-text ${TONE.warning}` : "font-medium"}>{email.reminder_due_date ? "Reminder · " : ""}{STATUS_TEXT[email.status] ?? email.status}</span>
              <span>{email.to_email}</span>
              <span className="text-secondary">
                {formatDay(email.created_at, timeZone)} · {email.sent_by_name ?? "not recorded"}
                {email.reminder_due_date ? ` · pay by ${email.reminder_due_date}${email.reminder_fee && email.reminder_fee !== "0.00" ? `, fee ${email.reminder_fee}` : ""}` : ""}
              </span>
              {email.has_pdf && email.status !== "failed" && (
                <DownloadPdf invoice={{ id: invoiceId, status: "issued" }} path={`/invoices/${invoiceId}/emails/${email.id}/pdf`} label="Download PDF" />
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
