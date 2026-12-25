"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";

import { useOrgId } from "@/components/shell/org-context";
import { Button } from "@/components/ui/Button";
import { ErrorSummary } from "@/components/ui/ErrorSummary";
import { TextAreaField, TextField } from "@/components/ui/Field";
import { Notice } from "@/components/ui/Notice";
import { failureText } from "@/features/invoices/EmailInvoicePanel";
import { apiFetch } from "@/lib/api/client";
import type { JournalEmailDraft, JournalEmailLog } from "@/lib/api/types";
import { problemsFrom, useMutation } from "@/lib/forms";
import { TONE } from "@/lib/status";
import { formatDay } from "@/lib/timestamps";

const CONTROLS = ["subject", "note"] as const;
// "queued" is the mail service accepting the email to deliver it; the app never hears the final delivery, so for the person it is simply Sent.
// "sending" left in the log means the request died before the mail service answered, so nobody knows.
const STATUS_TEXT: Record<string, string> = { sending: "Unknown: may have been sent", sent: "Sent", queued: "Sent", failed: "Not sent" };

/**
 * Email a FINALIZED entry's PDF to the horse's owner. Customers have no access to the journal; this is the practitioner's own decision,
 * entry by entry, and the form says plainly that the whole entry (its notes and corrections) goes to that person. It goes to the owner's
 * address on file and nowhere else: the address is shown, not asked for (the backend uses the owner's own, whatever the request says).
 * Shown when the page's "Send to owner" button is pressed; every attempt, including a failed one, is listed.
 */
export function SendToOwnerPanel({ horseId, entryId, timeZone }: { horseId: string; entryId: string; timeZone: string | null }) {
  const orgId = useOrgId();
  const base = `/horses/${horseId}/journal/${entryId}`;
  const { pending, error, run } = useMutation();
  const [draft, setDraft] = useState<JournalEmailDraft | null>(null);
  const [emails, setEmails] = useState<JournalEmailLog[]>([]);
  const [subject, setSubject] = useState("");
  const [note, setNote] = useState("");
  const [result, setResult] = useState<JournalEmailLog | null>(null);
  const problems = problemsFrom(error, CONTROLS);
  const general = error !== null && error.kind !== "validation" ? [error.message] : problems.general;

  const started = useRef(false);

  useEffect(() => {
    if (started.current) return; // opened once per mount (the strict-mode double effect must not fetch twice)
    started.current = true;
    void (async () => {
      const loaded = await run(() => apiFetch<JournalEmailDraft>(orgId, `${base}/email-draft`));
      if (loaded === null) return;
      const log = await run(() => apiFetch<JournalEmailLog[]>(orgId, `${base}/emails`));
      setEmails(log ?? []);
      setSubject(loaded.subject);
      setDraft(loaded);
    })();
  }, [orgId, base, run]);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setResult(null);
    const sent = await run(() => apiFetch<JournalEmailLog>(orgId, `${base}/email`, { method: "POST", body: { subject: subject.trim() === "" ? null : subject, note: note.trim() === "" ? null : note } }));
    if (sent === null) {
      // The email can be on record even though the request failed. Not through run(): that would clear the error shown.
      const log = await apiFetch<JournalEmailLog[]>(orgId, `${base}/emails`);
      if (log.ok) setEmails(log.data);
      return;
    }
    setResult(sent);
    setEmails((before) => [sent, ...before]);
    if (sent.status !== "failed") setNote("");
  }

  if (draft === null) {
    return (
      <div className="panel flex flex-col gap-2 text-sm" data-testid="send-to-owner">
        {error === null ? <p className="text-secondary">Opening…</p> : <ErrorSummary messages={general} />}
      </div>
    );
  }

  return (
    <section aria-label="Send the entry to the owner" data-testid="send-to-owner" className="panel flex flex-col gap-3">
      <h3 className="text-sm font-medium">Send this entry to {draft.owner_name}</h3>
      <p className="text-xs text-secondary" data-testid="send-notice">
        The whole entry goes to the owner as a PDF: the diagrams, your notes and any corrections. Customers cannot see the journal otherwise, so send it only when you mean the owner to have it.
      </p>
      <form onSubmit={submit} noValidate aria-label="Send the entry by email" className="flex flex-col gap-3">
        {draft.to === "" ? (
          <Notice tone="warning" testId="no-owner-email">
            {draft.owner_name} has no email address on file. Add one to the customer, then come back to send the entry.
          </Notice>
        ) : (
          <p className="text-sm" data-testid="send-to">
            <strong>To:</strong> {draft.owner_name} &lt;{draft.to}&gt;
          </p>
        )}
        <TextField label="Subject" name="subject" value={subject} onChange={setSubject} autoComplete="off" error={problems.byField.subject} />
        <TextAreaField label="Message (optional)" name="note" value={note} onChange={setNote} rows={4} error={problems.byField.note} />
        <ErrorSummary messages={general} />
        {result !== null &&
          (result.status === "failed" ? (
            <Notice tone="warning" testId="email-failed">
              {failureText(result.error)}
            </Notice>
          ) : (
            <Notice testId="email-sent">Sent to {result.to_email}.</Notice>
          ))}
        <div>
          <Button type="submit" disabled={pending || draft.to === ""} data-testid="send-entry-email">
            {pending ? "Sending…" : "Send email"}
          </Button>
        </div>
      </form>
      {emails.length === 0 ? (
        <p className="text-sm text-secondary" data-testid="no-entry-emails">
          Not emailed yet.
        </p>
      ) : (
        <ul className="flex flex-col gap-1 text-sm" data-testid="entry-emails">
          {emails.map((email) => (
            <li key={email.id} data-testid="entry-email" className="flex flex-wrap gap-x-3">
              <span className={email.status === "sending" ? `font-medium tone-text ${TONE.warning}` : "font-medium"}>{STATUS_TEXT[email.status] ?? email.status}</span>
              <span>{email.to_email}</span>
              <span className="text-secondary">
                {formatDay(email.created_at, timeZone)} · {email.sent_by_name ?? "not recorded"}
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
