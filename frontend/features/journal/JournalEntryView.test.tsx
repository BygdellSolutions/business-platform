import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { OrgScope } from "@/components/shell/org-context";
import type { ApiResult } from "@/lib/api/errors";
import type { JournalEntry } from "@/lib/api/types";
import { JournalEntryView } from "./JournalEntryView";

const router = { push: vi.fn(), refresh: vi.fn() };
vi.mock("next/navigation", () => ({ useRouter: () => router }));
vi.mock("@/lib/api/client", () => ({ apiFetch: vi.fn(), apiDownloadPdf: vi.fn() }));
import { apiDownloadPdf, apiFetch } from "@/lib/api/client";

const ORG = "00000000-0000-4000-8000-0000000000a1";
const HORSE = "99999999-9999-4999-8999-999999999999";
const ENTRY = "88888888-8888-4888-8888-888888888888";
const mocked = vi.mocked(apiFetch);
const ok = <T,>(data: T): ApiResult<T> => ({ ok: true, status: 201, data });

function entry(overrides: Partial<JournalEntry> = {}): JournalEntry {
  return {
    id: ENTRY, number: 12, horse_id: HORSE, visit_at: "2026-10-15T12:30:00Z", practitioner_user_id: null, practitioner_name: "Tina Therapist", body: "Treated the poll.", follow_up_on: "2026-10-29", order_id: null, order_number: null,
    marks: [{ id: "11111111-1111-4111-8111-111111111111", side: "right", tool: "o", points: [[0.5, 0.5]] }], diagram_version: 1, next_mark_number: 2, status: "final", version: 3,
    finalized_at: "2026-10-15T13:00:00Z", finalized_by: null, created_at: "", updated_at: "", created_by: null, updated_by: null, created_by_name: "Tina Therapist",
    finalized_by_name: "Tina Therapist", can_change: false, can_correct: true, corrections: [], ...overrides,
  };
}

beforeEach(() => {
  vi.mocked(apiDownloadPdf).mockReset();
  mocked.mockReset();
  router.refresh.mockReset();
});

const mount = (value: JournalEntry) =>
  render(
    <OrgScope orgId={ORG}>
      <JournalEntryView entry={value} timeZone="Europe/Stockholm" />
    </OrgScope>,
  );

describe("a finalized entry", () => {
  it("lists a mark's note after its number", () => {
    mount(entry({ marks: [{ id: "11111111-1111-4111-8111-111111111111", number: 1, side: "right", tool: "o", points: [[0.5, 0.5]], note: "Sore, warm to the touch" }] }));
    expect(screen.getByText("1. O: Sore, warm to the touch")).toBeTruthy();
  });

  it("shows what was frozen, who finalized it and when, with the marks of each side in words", () => {
    mount(entry());
    expect(screen.getByTestId("entry-body").textContent).toBe("Treated the poll.");
    expect(screen.getByTestId("entry-final").textContent).toContain("by Tina Therapist");
    expect(screen.getByTestId("entry-follow-up").textContent).toContain("2026-10-29");
    expect(screen.getByText("1. O")).toBeTruthy(); // numbered like the notes refer to it
    expect(screen.getByTestId("no-corrections")).toBeTruthy();
  });

  it("links the order the visit was billed on, and says plainly when that order no longer exists", () => {
    const { unmount } = mount(entry({ order_id: "00000005-0000-4000-8000-000000000000", order_number: 1005 }));
    const link = within(screen.getByTestId("entry-order")).getByRole("link", { name: "Order 1005" });
    expect(link.getAttribute("href")).toBe(`/o/${ORG}/transactions/00000005-0000-4000-8000-000000000000`);
    unmount();
    mount(entry({ order_id: "00000005-0000-4000-8000-000000000000", order_number: null }));
    expect(screen.getByTestId("entry-order").textContent).toContain("the linked order no longer exists");
    expect(within(screen.getByTestId("entry-order")).queryByRole("link")).toBeNull();
  });

  it("shows no order line for an entry that is not linked", () => {
    mount(entry());
    expect(screen.queryByTestId("entry-order")).toBeNull();
  });

  it("adds a correction as a dated addition and offers no way to edit what was written", async () => {
    mocked.mockResolvedValueOnce(ok(entry()));
    mount(entry());
    expect(screen.queryByTestId("save-draft")).toBeNull();
    await userEvent.type(screen.getByLabelText(/Add a correction/), "It was the other side.");
    await userEvent.click(screen.getByTestId("add-correction"));
    expect(mocked).toHaveBeenCalledWith(ORG, `/horses/${HORSE}/journal/${ENTRY}/corrections`, { method: "POST", body: { body: "It was the other side." } });
    await waitFor(() => expect(router.refresh).toHaveBeenCalled());
  });

  it("lists the corrections with their author, and offers the form only to whoever may correct", () => {
    const corrected = entry({ can_correct: false, corrections: [{ id: "c1", entry_id: ENTRY, body: "Left, not right.", created_at: "2026-10-16T08:00:00Z", created_by: null, created_by_name: "Admin Person" }] });
    mount(corrected);
    expect(screen.getByTestId("correction").textContent).toContain("Admin Person");
    expect(screen.getByTestId("correction").textContent).toContain("Left, not right.");
    expect(screen.queryByTestId("add-correction")).toBeNull();
  });

  it("offers the PDF of a finalized entry, asked for from the entry's own address", async () => {
    vi.mocked(apiDownloadPdf).mockResolvedValue({ ok: true, status: 200, data: { blob: new Blob(["%PDF-"], { type: "application/pdf" }), filename: "Journal entry no. 12 - Kalle.pdf" } });
    vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: () => "blob:test/1", revokeObjectURL: () => undefined }));
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
    mount(entry());
    await userEvent.click(screen.getByRole("button", { name: "Download PDF" }));
    expect(vi.mocked(apiDownloadPdf).mock.calls[0].slice(0, 2)).toEqual([ORG, `/horses/${HORSE}/journal/${ENTRY}/pdf`]);
    expect((await screen.findByTestId("pdf-done")).textContent).toContain("Journal entry no. 12 - Kalle.pdf");
  });

  it("offers no PDF and no sending for a draft, and sending for a finalized entry", () => {
    const { unmount } = mount(entry({ status: "draft", finalized_at: null, finalized_by_name: null, can_correct: false }));
    expect(screen.queryByRole("button", { name: "Download PDF" })).toBeNull();
    expect(screen.queryByTestId("open-send-to-owner")).toBeNull();
    unmount();
    mount(entry());
    expect(screen.getByRole("button", { name: "Send to owner" })).toBeTruthy();
  });

  it("opens the send form below the entry, as its own box, when Send to owner is pressed", async () => {
    vi.mocked(apiFetch).mockImplementation((async (_org: string, path: string) => ({ ok: true, status: 200, data: path.endsWith("/email-draft") ? { to: "anna@example.test", subject: "S", owner_name: "Anna Andersson" } : [] })) as never);
    mount(entry());
    expect(screen.queryByTestId("send-to-owner")).toBeNull();
    await userEvent.click(screen.getByTestId("open-send-to-owner"));
    expect(await screen.findByRole("heading", { name: "Send this entry to Anna Andersson" })).toBeTruthy();
    expect(screen.getByTestId("entry-visit").closest(".panel")).not.toBe(screen.getByTestId("send-to-owner")); // not inside the facts box
  });

  it("says plainly that a draft someone else is writing is not finalized", () => {
    mount(entry({ status: "draft", finalized_at: null, finalized_by_name: null, can_correct: false }));
    expect(screen.getByTestId("entry-draft")).toBeTruthy();
    expect(screen.queryByTestId("entry-final")).toBeNull();
  });
});
