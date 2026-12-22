"use client";

import { useState, type FormEvent } from "react";

import { useOrgId } from "@/components/shell/org-context";
import { Button } from "@/components/ui/Button";
import { ErrorSummary } from "@/components/ui/ErrorSummary";
import { TextAreaField, TextField } from "@/components/ui/Field";
import { Notice } from "@/components/ui/Notice";
import { failureText } from "@/features/invoices/EmailInvoicePanel";
import { apiFetch } from "@/lib/api/client";
import type { JournalEmailDraft, JournalEmailLog } from "@/lib/api/types";
import { problemsFrom, useMutation } from "@/lib/forms";
import { formatDay } from "@/lib/timestamps";

const CONTROLS = ["to", "subject", "note"] as const;
// "queued" is the mail service accepting the email to deliver it; the app never hears the final delivery, so for the person it is simply Sent.
const STATUS_TEXT: Record<string, string> = { sent: "Sent", queued: "Sent", failed: "Not sent" };

/**
 * Email a FINALIZED entry's PDF to the horse's owner. Customers have no access to the journal; this is the practitioner's own decision,
 * entry by entry, and the form says plainly that the whole entry (its notes and corrections) goes to that person. The address starts as the
 * owner's and can be changed. Every attempt, including a failed one, is listed.
 */
export function SendToOwnerPanel({ horseId, entryId, timeZone }: { horseId: string; entryId: string; timeZone: string | null }) {
  const orgId = useOrgId();
  const base = `/horses/${horseId}/journal/${entryId}`;
  const { pending, error, run } = useMutation();
  const [draft, setDraft] = useState<JournalEmailDraft | null>(null);
  const [emails, setEmails] = useState<JournalEmailLog[]>([]);
  const [to, setTo] = useState("");
  const [subject, setSubject] = useState("");
  const [note, setNote] = useState("");
  const [result, setResult] = useState<JournalEmailLog | null>(null);
  const problems = problemsFrom(error, CONTROLS);
  const general = error !== null && error.kind !== "validation" ? [error.message] : problems.general;

  async function open() {
    const loaded = await run(() => apiFetch<JournalEmailDraft>(orgId, `${base}/email-draft`));
    if (loaded === null) return;
    const log = await run(() => apiFetch<JournalEmailLog[]>(orgId, `${base}/emails`));
    setEmails(log ?? []);
    setTo(loaded.to);
    setSubject(loaded.subject);
    setDraft(loaded);
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    setResult(null);
    const sent = await run(() => apiFetch<JournalEmailLog>(orgId, `${base}/email`, { method: "POST", body: { to, subject: subject.trim() === "" ? null : subject, note: note.trim() === "" ? null : note } }));
    if (sent === null) return;
    setResult(sent);
    setEmails((before) => [sent, ...before]);
    if (sent.status !== "failed") setNote("");
  }

  if (draft === null) {
    return (
      <div className="flex flex-col gap-2" data-testid="send-to-owner">
        <div>
          <Button type="button" variant="tonal" disabled={pending} onClick={() => void open()} data-testid="open-send-to-owner">
            {pending ? "Opening…" : "Send to owner"}
          </Button>
        </div>
        <ErrorSummary messages={general} />
      </div>
    );
  }

  return (
    <section aria-label="Send the entry to the owner" data-testid="send-to-owner" className="flex flex-col gap-3 border-t border-zinc-200 pt-3 dark:border-zinc-700">
      <h3 className="text-sm font-medium">Send this entry to {draft.owner_name}</h3>
      <p className="text-xs text-secondary" data-testid="send-notice">
        The whole entry goes to the owner as a PDF: the diagrams, your notes and any corrections. Customers cannot see the journal otherwise, so send it only when you mean the owner to have it.
      </p>
      <form onSubmit={submit} noValidate aria-label="Send the entry by email" className="flex flex-col gap-3">
        <TextField label="Send to" name="to" value={to} onChange={setTo} inputMode="email" autoComplete="off" error={problems.byField.to} />
        {draft.to === "" && (
          <p className="text-xs text-secondary" data-testid="no-owner-email">
            This owner has no email address on file. Type one above.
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
          <Button type="submit" disabled={pending || to.trim() === ""} data-testid="send-entry-email">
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
              <span className="font-medium">{STATUS_TEXT[email.status] ?? email.status}</span>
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
