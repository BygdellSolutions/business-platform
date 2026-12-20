"use client";

import { useState, type FormEvent } from "react";

import { Button } from "@/components/ui/Button";

/**
 * The password prompt for the owner-level actions (making, changing, removing or inviting an owner). FastAPI decides
 * whether it is needed and whether it is right; this only collects it, as the danger zone does.
 */
export function PasswordConfirm({ question, busy, onConfirm, onCancel }: { question: string; busy: boolean; onConfirm: (password: string) => void; onCancel: () => void }) {
  const [password, setPassword] = useState("");
  function submit(event: FormEvent) {
    event.preventDefault();
    onConfirm(password);
  }
  return (
    <form onSubmit={submit} className="flex flex-wrap items-end gap-3 rounded border border-zinc-300 p-3 dark:border-zinc-700" aria-label="Confirm with your password" data-testid="password-confirm">
      <p className="w-full text-sm">{question}</p>
      <label className="flex flex-col gap-1 text-sm font-medium">
        Your password
        <input
          type="password"
          name="confirm_password"
          autoComplete="current-password"
          autoFocus
          value={password}
          onChange={(event) => setPassword(event.target.value)}
          className="rounded border border-zinc-400 px-2 py-1 font-normal dark:bg-zinc-900"
        />
      </label>
      <Button type="submit" disabled={busy} data-testid="password-confirm-submit">
        Confirm
      </Button>
      <Button type="button" variant="secondary" disabled={busy} onClick={onCancel} data-testid="password-confirm-cancel">
        Cancel
      </Button>
    </form>
  );
}
