"use client";

import { useRouter } from "next/navigation";

import { useOrgId } from "@/components/shell/org-context";
import { ConfirmButton } from "@/components/ui/ConfirmButton";
import { ErrorSummary } from "@/components/ui/ErrorSummary";
import { apiFetch } from "@/lib/api/client";
import type { JournalEntry } from "@/lib/api/types";
import { useMutation } from "@/lib/forms";

/** Ticks a follow-up off without a journal entry. There is no undo, so it asks first. */
export function FollowUpDone({ horseId, entryId }: { horseId: string; entryId: string }) {
  const orgId = useOrgId();
  const router = useRouter();
  const { pending, error, run } = useMutation();

  async function done() {
    const entry = await run(() => apiFetch<JournalEntry>(orgId, `/horses/${horseId}/journal/${entryId}/follow-up-done`, { method: "POST", body: {} }));
    if (entry !== null) router.refresh();
  }

  return (
    <>
      <ConfirmButton label="Done" question="Take off the list?" confirmLabel="Yes, done" disabled={pending} onConfirm={() => void done()} oneLine testId="follow-up-done" />
      {error && <ErrorSummary messages={[error.message]} />}
    </>
  );
}
