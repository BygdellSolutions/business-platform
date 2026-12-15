"use client";

import { useState, type FormEvent } from "react";

import { Button } from "@/components/ui/Button";
import { Notice } from "@/components/ui/Notice";
import { usePreAuth } from "@/features/auth/use-pre-auth";
import { PRE_AUTH_HEADER } from "@/lib/auth/cookies";

/** Ask for a reset link by email. The confirmation never says whether the address has an account. */
export function ForgotPasswordForm() {
  const preAuth = usePreAuth();
  const [working, setWorking] = useState(false);
  const [sent, setSent] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const secret = preAuth.current();
    if (secret === null) return;
    const form = new FormData(event.currentTarget);
    setWorking(true);
    setMessage(null);
    try {
      const response = await fetch("/api/auth/password-reset", {
        method: "POST",
        headers: { "content-type": "application/json", [PRE_AUTH_HEADER]: secret },
        body: JSON.stringify({ email: String(form.get("email") ?? "") }),
        credentials: "same-origin",
        cache: "no-store",
      });
      if (response.ok) setSent(true);
      else if (response.status === 429) setMessage("Too many attempts. Try again later.");
      else if (response.status === 403) {
        setMessage("This page has expired. Try again.");
        await preAuth.refresh();
      } else setMessage("Password recovery is unavailable right now.");
    } catch {
      setMessage("Could not reach the server. Check your connection and try again.");
    }
    setWorking(false);
  }

  if (sent) {
    return (
      <Notice testId="forgot-sent">
        If that address has an account, we have sent it a link to choose a new password. It works for a short while. Check your spam folder too.
      </Notice>
    );
  }
  return (
    <form onSubmit={(event) => void submit(event)} className="flex flex-col gap-3" data-testid="forgot-form" data-ready={preAuth.ready || undefined}>
      {message && <Notice tone="error" testId="forgot-error">{message}</Notice>}
      {preAuth.failed && <Notice tone="error" testId="forgot-unavailable">This page could not be prepared. Reload it.</Notice>}
      <label className="flex flex-col gap-1 text-sm">
        Email
        <input name="email" type="email" autoComplete="username" required maxLength={320} className="rounded border border-zinc-400 px-2 py-1 dark:bg-zinc-900" />
      </label>
      <div>
        <Button type="submit" disabled={working || !preAuth.ready} data-testid="forgot-submit">
          {working ? "Sending…" : "Send reset link"}
        </Button>
      </div>
    </form>
  );
}
