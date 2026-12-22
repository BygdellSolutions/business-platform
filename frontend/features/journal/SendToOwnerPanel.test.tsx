import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { OrgScope } from "@/components/shell/org-context";
import { normalizeError, type ApiResult } from "@/lib/api/errors";
import type { JournalEmailDraft, JournalEmailLog } from "@/lib/api/types";
import { SendToOwnerPanel } from "./SendToOwnerPanel";

vi.mock("@/lib/api/client", () => ({ apiFetch: vi.fn() }));
import { apiFetch } from "@/lib/api/client";

const ORG = "00000000-0000-4000-8000-0000000000a1";
const HORSE = "99999999-9999-4999-8999-999999999999";
const ENTRY = "88888888-8888-4888-8888-888888888888";
const BASE = `/horses/${HORSE}/journal/${ENTRY}`;
const mocked = vi.mocked(apiFetch);

const ok = <T,>(data: T): ApiResult<T> => ({ ok: true, status: 200, data });
const draft = (overrides: Partial<JournalEmailDraft> = {}): JournalEmailDraft => ({ to: "anna@example.test", subject: "Journal entry no. 12 for Kalle", owner_name: "Anna Andersson", ...overrides });
const log = (overrides: Partial<JournalEmailLog> = {}): JournalEmailLog => ({ id: "e1", to_email: "anna@example.test", subject: "x", note: null, status: "sent", error: null, created_at: "2026-12-20T13:00:00Z", sent_by_name: "Tina Therapist", ...overrides });

function backend(options: { draft?: JournalEmailDraft; emails?: JournalEmailLog[]; send?: ApiResult<JournalEmailLog> } = {}) {
  mocked.mockImplementation((async (_org: string, path: string, init?: { method?: string }) => {
    if (path === `${BASE}/email-draft`) return ok(options.draft ?? draft());
    if (path === `${BASE}/emails`) return ok(options.emails ?? []);
    if (path === `${BASE}/email` && init?.method === "POST") return options.send ?? ok(log());
    throw new Error(`unexpected ${path}`);
  }) as never);
}

const mount = () =>
  render(
    <OrgScope orgId={ORG}>
      <SendToOwnerPanel horseId={HORSE} entryId={ENTRY} timeZone="Europe/Stockholm" />
    </OrgScope>,
  );

beforeEach(() => {
  mocked.mockReset();
}); // braces: a function returned from beforeEach would be called as a cleanup

describe("send to owner", () => {
  it("shows nothing but a button until asked, then the owner's address, a plain notice and the log", async () => {
    backend({ emails: [log({ status: "failed", error: "unavailable", to_email: "old@example.test" })] });
    mount();
    expect(mocked).not.toHaveBeenCalled();
    await userEvent.click(screen.getByTestId("open-send-to-owner"));
    expect(await screen.findByRole("heading", { name: "Send this entry to Anna Andersson" })).toBeTruthy();
    expect((screen.getByLabelText("Send to") as HTMLInputElement).value).toBe("anna@example.test");
    expect((screen.getByLabelText("Subject") as HTMLInputElement).value).toBe("Journal entry no. 12 for Kalle");
    expect(screen.getByTestId("send-notice").textContent).toContain("Customers cannot see the journal otherwise");
    const row = within(screen.getByTestId("entry-email"));
    expect(row.getByText("Not sent")).toBeTruthy();
    expect(row.getByText("old@example.test")).toBeTruthy();
  });

  it("posts the address, subject and message, says it was sent and adds the attempt to the log", async () => {
    backend();
    mount();
    await userEvent.click(screen.getByTestId("open-send-to-owner"));
    await screen.findByTestId("send-entry-email");
    await userEvent.type(screen.getByLabelText("Message (optional)"), "Ring om hon haltar.");
    await userEvent.click(screen.getByTestId("send-entry-email"));
    expect((await screen.findByTestId("email-sent")).textContent).toContain("Sent to anna@example.test");
    const post = mocked.mock.calls.find(([, , init]) => (init as { method?: string } | undefined)?.method === "POST")!;
    expect(post[1]).toBe(`${BASE}/email`);
    expect((post[2] as { body: unknown }).body).toEqual({ to: "anna@example.test", subject: "Journal entry no. 12 for Kalle", note: "Ring om hon haltar." });
    expect(screen.getAllByTestId("entry-email")).toHaveLength(1);
    expect((screen.getByLabelText("Message (optional)") as HTMLTextAreaElement).value).toBe(""); // ready for the next one
  });

  it("tells the person a failed attempt did not go, in plain words, and keeps their message", async () => {
    backend({ send: ok(log({ status: "failed", error: "not_configured" })) });
    mount();
    await userEvent.click(screen.getByTestId("open-send-to-owner"));
    await screen.findByTestId("send-entry-email");
    await userEvent.type(screen.getByLabelText("Message (optional)"), "Hej");
    await userEvent.click(screen.getByTestId("send-entry-email"));
    expect((await screen.findByTestId("email-failed")).textContent).toContain("not working right now");
    expect((screen.getByLabelText("Message (optional)") as HTMLTextAreaElement).value).toBe("Hej");
    expect(screen.getAllByTestId("entry-email")[0].textContent).toContain("Not sent");
  });

  it("asks for an address when the owner has none, and cannot send without one", async () => {
    backend({ draft: draft({ to: "" }) });
    mount();
    await userEvent.click(screen.getByTestId("open-send-to-owner"));
    expect(await screen.findByTestId("no-owner-email")).toBeTruthy();
    expect((screen.getByTestId("send-entry-email") as HTMLButtonElement).disabled).toBe(true);
    await userEvent.type(screen.getByLabelText("Send to"), "ny@example.test");
    expect((screen.getByTestId("send-entry-email") as HTMLButtonElement).disabled).toBe(false);
  });

  it("shows a refusal (a daily limit, a bad address) next to the form", async () => {
    backend({ send: { ok: false, error: normalizeError(429, { detail: { code: "rate_limited", message: "This organization has sent as many emails as are allowed in a day. Try again tomorrow." } }) } });
    mount();
    await userEvent.click(screen.getByTestId("open-send-to-owner"));
    await screen.findByTestId("send-entry-email");
    await userEvent.click(screen.getByTestId("send-entry-email"));
    expect(await screen.findByText(/as many emails as are allowed in a day/)).toBeTruthy();
  });

  it("says so when the entry cannot be opened for sending", async () => {
    mocked.mockResolvedValue({ ok: false, error: normalizeError(409, { detail: { code: "journal_entry_not_final", message: "Only a finalized entry can be emailed" } }) } as never);
    mount();
    await userEvent.click(screen.getByTestId("open-send-to-owner"));
    expect(await screen.findByText("Only a finalized entry can be emailed")).toBeTruthy();
    expect(screen.queryByTestId("send-entry-email")).toBeNull();
  });
});
