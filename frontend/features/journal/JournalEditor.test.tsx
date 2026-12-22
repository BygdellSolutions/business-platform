import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { OrgScope } from "@/components/shell/org-context";
import { normalizeError, type ApiResult } from "@/lib/api/errors";
import type { JournalEntry } from "@/lib/api/types";
import { JournalEditor } from "./JournalEditor";

const router = { push: vi.fn(), refresh: vi.fn() };
vi.mock("next/navigation", () => ({ useRouter: () => router }));
vi.mock("@/lib/api/client", () => ({ apiFetch: vi.fn() }));
import { apiFetch } from "@/lib/api/client";

const ORG = "00000000-0000-4000-8000-0000000000a1";
const HORSE = "99999999-9999-4999-8999-999999999999";
const ENTRY = "88888888-8888-4888-8888-888888888888";
const mocked = vi.mocked(apiFetch);
const ok = <T,>(data: T): ApiResult<T> => ({ ok: true, status: 200, data });
const fail = <T,>(status: number, body: unknown): ApiResult<T> => ({ ok: false, error: normalizeError(status, body) });

function entry(overrides: Partial<JournalEntry> = {}): JournalEntry {
  return {
    id: ENTRY, number: 12, horse_id: HORSE, visit_at: "2026-10-15T12:30:00Z", practitioner_user_id: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", practitioner_name: "Tina Therapist", body: "", follow_up_on: null, order_id: null, order_number: null, marks: [],
    diagram_version: 1, next_mark_number: 1, status: "draft", version: 1, finalized_at: null, finalized_by: null, created_at: "", updated_at: "", created_by: null, updated_by: null,
    created_by_name: "Tina Therapist", finalized_by_name: null, can_change: true, can_correct: false, corrections: [], ...overrides,
  };
}

const COLLEAGUES = [
  { user_id: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", name: "Tina Therapist" },
  { user_id: "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", name: "Erik Employee" },
];
const answers: ApiResult<unknown>[] = [];
/** The orders the horse has had services on (what the editor offers to link), answered to its own request. */
let services: unknown[] = [];
const SERVICE = (number: number, description: string, day: string) => ({
  transaction_id: `0000000${number}-0000-4000-8000-000000000000`, transaction_number: number, transaction_date: day, status: "completed", currency: "SEK", line_id: `line-${number}`,
  description, quantity: "1.000", gross_amount: "850.00", performed_at: `${day}T10:00:00Z`, performed_by_name: "Tina Therapist", subject_type: "horse", subject_id: HORSE, subject_label: "Kalle", notes: null,
});
/** The calls the editor made about the entry itself (not the lists of colleagues and orders it loads). */
const calls = () => mocked.mock.calls.filter((call) => !String(call[1]).startsWith("/members/people") && !String(call[1]).startsWith("/transactions/services"));

beforeEach(() => {
  mocked.mockReset();
  answers.length = 0;
  services = [];
  mocked.mockImplementation((async (_org: string, path: string) =>
    path.startsWith("/members/people") ? ok(COLLEAGUES) : path.startsWith("/transactions/services") ? ok(services) : (answers.shift() ?? fail(500, {}))) as never);
  router.refresh.mockReset();
  router.push.mockReset();
  vi.spyOn(Element.prototype, "getBoundingClientRect").mockReturnValue({ left: 0, top: 0, width: 400, height: 300, right: 400, bottom: 300, x: 0, y: 0, toJSON: () => ({}) });
});
afterEach(() => vi.restoreAllMocks());

// Saving by itself is off in these tests (they decide when a save happens); the tests of it below turn it on.
const mount = (value = entry(), autosaveMs: number | null = null) =>
  render(
    <OrgScope orgId={ORG}>
      <JournalEditor entry={value} autosaveMs={autosaveMs} />
    </OrgScope>,
  );
const saves = () => calls().filter((call) => (call[2] as { method?: string } | undefined)?.method === "PATCH");
const status = () => screen.getByTestId("save-status").textContent;
const tap = (x: number, y: number) => fireEvent.pointerDown(screen.getByTestId("diagram-left"), { clientX: x, clientY: y, pointerId: 1 });

describe("writing an entry", () => {
  it("says there are no unsaved changes until something changes, and then says so", async () => {
    mount();
    expect(status()).toBe("All changes saved");
    expect((screen.getByTestId("save-draft") as HTMLButtonElement).disabled).toBe(true);
    await userEvent.type(screen.getByLabelText(/Observations/), "Stiff left shoulder");
    expect(status()).toBe("Unsaved changes");
    expect((screen.getByTestId("save-draft") as HTMLButtonElement).disabled).toBe(false);
  });

  it("saves only what changed, against the version the draft was opened on, and then shows it saved", async () => {
    answers.push(ok(entry({ body: "Stiff", version: 2 })));
    mount();
    await userEvent.type(screen.getByLabelText(/Observations/), "Stiff");
    await userEvent.click(screen.getByTestId("save-draft"));
    expect(calls()).toEqual([[ORG, `/horses/${HORSE}/journal/${ENTRY}`, { method: "PATCH", body: { body: "Stiff" }, ifMatch: 1 }]]);
    await waitFor(() => expect(status()).toBe("All changes saved"));
    expect(screen.getByTestId("saved").textContent).toBe("Draft saved.");
  });

  it("draws a mark with a tool, lists it in words, and can undo, redo and delete it", async () => {
    mount();
    await userEvent.click(screen.getByTestId("tool-x"));
    tap(100, 75);
    expect(screen.getByTestId("marks-list").textContent).toContain("1. X");
    expect(status()).toBe("Unsaved changes");

    await userEvent.click(screen.getByTestId("undo"));
    expect(screen.getByTestId("no-marks")).toBeTruthy();
    expect(status()).toBe("All changes saved"); // back to what is saved
    await userEvent.click(screen.getByTestId("redo"));
    expect(screen.getAllByTestId("mark")).toHaveLength(1);
    await userEvent.click(screen.getByTestId("delete-listed-mark"));
    expect(screen.queryByTestId("marks-list")).toBeNull();
  });

  it("puts the cursor in a new mark's note, saves the note with the marks, and shows it in the mark's list line", async () => {
    mount();
    await userEvent.click(screen.getByTestId("tool-x"));
    tap(100, 75);
    tap(200, 150);
    await waitFor(() => expect(document.activeElement).toBe(screen.getAllByTestId("mark-note")[1])); // the latest mark is ready to be described
    await userEvent.type(document.activeElement as HTMLElement, "Sore");
    await userEvent.click(screen.getAllByTestId("mark-note")[0]); // a mark placed earlier is written to by clicking its line
    await userEvent.type(document.activeElement as HTMLElement, "Warm");
    expect(screen.getAllByTestId("mark-note").map((field) => (field as HTMLInputElement).value)).toEqual(["Warm", "Sore"]);
    expect(status()).toBe("Unsaved changes");

    answers.push(ok(entry({ version: 2, marks: [], next_mark_number: 3 })));
    await userEvent.click(screen.getByTestId("save-draft"));
    const sent = calls()[0][2] as { body: { marks: { number: number; note: string }[] } };
    expect(sent.body.marks.map((m) => [m.number, m.note])).toEqual([[1, "Warm"], [2, "Sore"]]);
  });

  it("makes a mark thick or thin from its line in the list, as one undoable step, and saves the choice with the marks", async () => {
    mount();
    await userEvent.click(screen.getByTestId("tool-x"));
    tap(100, 75);
    const box = screen.getByTestId("mark-thick") as HTMLInputElement;
    expect(box.checked).toBe(false); // thin by default
    await userEvent.click(box);
    expect((screen.getByTestId("mark-thick") as HTMLInputElement).checked).toBe(true);
    expect(status()).toBe("Unsaved changes");
    await userEvent.click(screen.getByTestId("undo"));
    expect((screen.getByTestId("mark-thick") as HTMLInputElement).checked).toBe(false);
    await userEvent.click(screen.getByTestId("redo"));

    answers.push(ok(entry({ version: 2, marks: [], next_mark_number: 2 })));
    await userEvent.click(screen.getByTestId("save-draft"));
    const sent = calls()[0][2] as { body: { marks: { thick: boolean }[] } };
    expect(sent.body.marks.map((m) => m.thick)).toEqual([true]);
  });

  it("only counts the marks that are there: delete one and the rest are renumbered, delete all and the next is mark 1", async () => {
    mount();
    await userEvent.click(screen.getByTestId("tool-x"));
    tap(100, 75);
    tap(200, 150);
    tap(300, 225);
    const listed = () => screen.queryAllByTestId("marks-list").flatMap((list) => [...list.querySelectorAll("li button:first-child")].map((button) => button.textContent?.trim()));
    expect(listed()).toEqual(["1. X", "2. X", "3. X"]);
    await userEvent.click(screen.getAllByTestId("delete-listed-mark")[0]);
    expect(listed()).toEqual(["1. X", "2. X"]); // the old mark 2 is mark 1 now, on the picture too
    expect(screen.getAllByTestId("mark-number").map((badge) => badge.textContent)).toEqual(["1", "2"]);
    for (let left = 2; left > 0; left--) await userEvent.click(screen.getAllByTestId("delete-listed-mark")[0]);
    tap(100, 75);
    expect(listed()).toEqual(["1. X"]); // not 4
  });

  it("offers no drawing tools for an entry drawn on a diagram this build lacks, and still lists its marks", () => {
    mount(entry({ diagram_version: 99, marks: [{ id: "11111111-1111-4111-8111-111111111111", number: 1, side: "left", tool: "x", points: [[0.5, 0.5]] }], next_mark_number: 2 }));
    expect(screen.getByTestId("unsupported-diagram")).toBeTruthy();
    expect(screen.queryByRole("toolbar", { name: "Drawing tools" })).toBeNull();
    expect(screen.getByTestId("marks-list").textContent).toContain("1. X");
  });

  it("offers the orders this horse was treated on, one entry per order, and links the chosen one", async () => {
    services = [SERVICE(1004, "Massage", "2026-10-14"), SERVICE(1004, "Stretching", "2026-10-14"), SERVICE(1007, "Massage", "2026-10-20")];
    const order = (services[2] as { transaction_id: string }).transaction_id;
    answers.push(ok(entry({ order_id: order, order_number: 1007, version: 2 })));
    mount();
    const select = (await screen.findByLabelText(/Linked order/)) as HTMLSelectElement;
    await waitFor(() => expect(select.options.length).toBe(3)); // none, order 1004 (once, though it has two services), order 1007
    expect(mocked.mock.calls.some((call) => call[1] === `/transactions/services?subject_type=horse&subject_id=${HORSE}`)).toBe(true); // this horse's, nobody else's
    expect([...select.options].map((option) => option.text)).toEqual(["No linked order", "Order 1004 · Massage · 2026-10-14", "Order 1007 · Massage · 2026-10-20"]);
    await userEvent.selectOptions(select, order);
    expect(status()).toBe("Unsaved changes");
    await userEvent.click(screen.getByTestId("save-draft"));
    expect(calls()).toEqual([[ORG, `/horses/${HORSE}/journal/${ENTRY}`, { method: "PATCH", body: { order_id: order }, ifMatch: 1 }]]);
    await waitFor(() => expect(status()).toBe("All changes saved"));
  });

  it("shows an order that is already linked even when the horse has no service on it, and can unlink it", async () => {
    answers.push(ok(entry({ order_id: null, order_number: null, version: 2 })));
    mount(entry({ order_id: "00000009-0000-4000-8000-000000000000", order_number: 1009 }));
    const select = (await screen.findByLabelText(/Linked order/)) as HTMLSelectElement;
    expect(select.value).toBe("00000009-0000-4000-8000-000000000000");
    expect([...select.options].map((option) => option.text)).toEqual(["No linked order", "Order 1009"]);
    await userEvent.selectOptions(select, "");
    await userEvent.click(screen.getByTestId("save-draft"));
    expect(calls()).toEqual([[ORG, `/horses/${HORSE}/journal/${ENTRY}`, { method: "PATCH", body: { order_id: null }, ifMatch: 1 }]]);
  });

  it("keeps the marks of each side apart", async () => {
    mount();
    await userEvent.click(screen.getByTestId("tool-o"));
    tap(100, 75);
    await userEvent.click(screen.getByTestId("side-right"));
    expect(screen.getByTestId("no-marks")).toBeTruthy();
    expect(screen.getByTestId("diagram-right")).toBeTruthy();
    await userEvent.click(screen.getByTestId("side-left"));
    expect(screen.getAllByTestId("mark")).toHaveLength(1);
  });

  it("sends the marks with the save", async () => {
    answers.push(ok(entry({ version: 2 })));
    mount();
    await userEvent.click(screen.getByTestId("tool-x"));
    tap(200, 150);
    await userEvent.click(screen.getByTestId("save-draft"));
    const body = (calls()[0][2] as { body: { marks: { tool: string; points: number[][] }[] } }).body;
    expect(body.marks).toHaveLength(1);
    expect(body.marks[0]).toMatchObject({ tool: "x", points: [[0.5, 0.5]] });
  });
});

describe("saving marks", () => {
  it("is shown as saved when the backend answers with the same marks written in its own field order", async () => {
    mount();
    await userEvent.click(screen.getByTestId("tool-x"));
    tap(200, 150);
    const drawn = (JSON.parse(JSON.stringify(document.querySelector('[data-testid="mark"]')?.getAttribute("data-mark-id") ?? "")) as string);
    // the backend writes id, number, side, tool, points (the browser built them in another order)
    answers.push(ok(entry({ version: 2, marks: [{ points: [[0.5, 0.5]], tool: "x", side: "left", number: 1, id: drawn } as never] })));
    await userEvent.click(screen.getByTestId("save-draft"));
    await waitFor(() => expect(status()).toBe("All changes saved"));
  });
});

describe("the visit date", () => {
  it("is a day, not a time: shown as a date, and a changed day is saved as noon of that day", async () => {
    answers.push(ok(entry({ visit_at: "2026-11-03T12:00:00Z", version: 2 })));
    mount();
    const field = screen.getByLabelText("Visit date") as HTMLInputElement;
    expect(field.type).toBe("date");
    expect(field.value).toMatch(/^\d{4}-\d{2}-\d{2}$/);
    expect(screen.queryByLabelText(/Visit date and time/)).toBeNull();
    fireEvent.change(field, { target: { value: "2026-11-03" } });
    await userEvent.click(screen.getByTestId("save-draft"));
    const sent = (calls()[0][2] as { body: { visit_at: string } }).body.visit_at;
    expect(new Date(sent).getHours()).toBe(12); // noon in the browser's own time zone
    expect(sent.startsWith("2026-11-03") || sent.startsWith("2026-11-02") || sent.startsWith("2026-11-04")).toBe(true);
  });
});

describe("the practitioner", () => {
  it("is chosen from the organization's members, like who performed a service on an order, and saved by id", async () => {
    answers.push(ok(entry({ practitioner_user_id: COLLEAGUES[1].user_id, practitioner_name: "Erik Employee", version: 2 })));
    mount();
    const select = (await screen.findByLabelText("Practitioner")) as HTMLSelectElement;
    await waitFor(() => expect([...select.options].map((option) => option.text)).toEqual(["Tina Therapist", "Erik Employee"]));
    expect(select.value).toBe(COLLEAGUES[0].user_id); // the author unless someone else is chosen
    await userEvent.selectOptions(select, COLLEAGUES[1].user_id);
    expect(status()).toBe("Unsaved changes");
    await userEvent.click(screen.getByTestId("save-draft"));
    expect(calls()[0][2]).toMatchObject({ method: "PATCH", body: { practitioner_user_id: COLLEAGUES[1].user_id }, ifMatch: 1 });
  });

  it("asks only for the people who work with the journal, and offers nobody else", async () => {
    mount();
    await screen.findByLabelText("Practitioner");
    expect(mocked.mock.calls.some((call) => call[1] === "/members/people?journal=true")).toBe(true);
    expect(mocked.mock.calls.some((call) => call[1] === "/members/people")).toBe(false); // not the list of every member
  });

  it("asks to choose someone for an old entry that has no practitioner on the list, and sends nothing for it", async () => {
    mount(entry({ practitioner_user_id: null, practitioner_name: "Former Colleague" }));
    const select = (await screen.findByLabelText("Practitioner")) as HTMLSelectElement;
    expect(select.options[0].text).toBe("Choose a practitioner"); // no confusing second copy of a name
    await userEvent.type(screen.getByLabelText(/Observations/), "x");
    answers.push(ok(entry({ body: "x", version: 2 })));
    await userEvent.click(screen.getByTestId("save-draft"));
    expect(calls()[0][2]).toMatchObject({ body: { body: "x" } });
  });
});

describe("when saving does not work", () => {
  it("a change made elsewhere is refused, said plainly, and nothing is shown as saved", async () => {
    answers.push(fail(409, { detail: { code: "stale_record", message: "stale", current_version: 3 } }));
    mount();
    await userEvent.type(screen.getByLabelText(/Observations/), "x");
    await userEvent.click(screen.getByTestId("save-draft"));
    expect((await screen.findByTestId("stale")).textContent).toContain("changed somewhere else");
    expect(status()).toBe("Unsaved changes");
    await userEvent.click(screen.getByRole("button", { name: "Reload" }));
    expect(router.refresh).toHaveBeenCalled();
  });

  it("a validation message from the backend appears at the control", async () => {
    answers.push(fail(422, { detail: [{ loc: ["body", "body"], msg: "String should have at most 20000 characters", type: "string_too_long" }] }));
    mount();
    await userEvent.type(screen.getByLabelText(/Observations/), "x");
    await userEvent.click(screen.getByTestId("save-draft"));
    expect(await screen.findByText(/at most 20000/)).toBeTruthy();
  });
});

describe("deleting a draft", () => {
  it("asks first, then deletes against the version it was opened on and goes back to the journal", async () => {
    answers.push(ok(undefined));
    mount(entry({ version: 4 }));
    await userEvent.click(screen.getByTestId("delete-draft"));
    expect(calls()).toHaveLength(0); // the first click only asks
    await userEvent.click(screen.getByTestId("delete-draft-confirm"));
    await waitFor(() => expect(calls()).toHaveLength(1));
    expect(calls()[0]).toEqual([ORG, `/horses/${HORSE}/journal/${ENTRY}`, { method: "DELETE", ifMatch: 4 }]);
    await waitFor(() => expect(router.push).toHaveBeenCalledWith(`/o/${ORG}/horses/${HORSE}/journal`));
  });

  it("stays on the entry and says why when the draft was changed or finalized elsewhere", async () => {
    answers.push(fail(409, { detail: { code: "journal_entry_final", message: "final" } }));
    mount();
    await userEvent.click(screen.getByTestId("delete-draft"));
    await userEvent.click(screen.getByTestId("delete-draft-confirm"));
    expect((await screen.findByRole("alert")).textContent).toContain("finalized elsewhere");
    expect(router.push).not.toHaveBeenCalled();
  });
});

describe("backing out of a question", () => {
  it("says where it goes: back to the draft for finalizing, and keeping the draft for deleting", async () => {
    mount();
    await userEvent.click(screen.getByTestId("finalize"));
    expect(screen.getByRole("button", { name: "No, back to the draft" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Keep" })).toBeNull();
    await userEvent.click(screen.getByTestId("finalize-keep"));
    expect(screen.getByTestId("finalize")).toBeTruthy(); // back where it was, nothing sent
    await userEvent.click(screen.getByTestId("delete-draft"));
    expect(screen.getByRole("button", { name: "No, keep the draft" })).toBeTruthy();
    expect(calls()).toHaveLength(0);
  });
});

describe("finalizing", () => {
  it("asks first, saves the unsaved changes, then finalizes with the new version and shows the frozen entry", async () => {
    answers.push(ok(entry({ body: "Done", version: 2 })), ok(entry({ body: "Done", version: 3, status: "final" })));
    mount();
    await userEvent.type(screen.getByLabelText(/Observations/), "Done");
    await userEvent.click(screen.getByTestId("finalize"));
    expect(calls()).toHaveLength(0); // the first click only asks
    await userEvent.click(screen.getByTestId("finalize-confirm"));
    await waitFor(() => expect(calls()).toHaveLength(2));
    expect(calls()[0][2]).toMatchObject({ method: "PATCH", ifMatch: 1 });
    expect(calls()[1]).toEqual([ORG, `/horses/${HORSE}/journal/${ENTRY}/finalize`, { method: "POST", ifMatch: 2 }]);
    await waitFor(() => expect(router.refresh).toHaveBeenCalled());
  });

  it("does not finalize when the save before it fails", async () => {
    answers.push(fail(409, { detail: { code: "stale_record", message: "stale", current_version: 3 } }));
    mount();
    await userEvent.type(screen.getByLabelText(/Observations/), "x");
    await userEvent.click(screen.getByTestId("finalize"));
    await userEvent.click(screen.getByTestId("finalize-confirm"));
    await screen.findByTestId("stale");
    expect(calls()).toHaveLength(1);
    expect(router.refresh).not.toHaveBeenCalled();
  });
});


describe("saving by itself", () => {
  it("saves the draft a moment after the last change, once, against the version it was opened on", async () => {
    answers.push(ok(entry({ body: "Stiff shoulder", version: 2 })));
    mount(entry(), 60);
    await userEvent.type(screen.getByLabelText(/Observations/), "Stiff shoulder"); // many keystrokes, one save
    expect(status()).toBe("Unsaved changes");
    await waitFor(() => expect(status()).toBe("All changes saved"));
    expect(saves()).toEqual([[ORG, `/horses/${HORSE}/journal/${ENTRY}`, { method: "PATCH", body: { body: "Stiff shoulder" }, ifMatch: 1 }]]);
    expect(screen.getByTestId("saved").textContent).toBe("Draft saved automatically.");
  });

  it("waits while the writing goes on, and the next change after a save is saved against the new version", async () => {
    answers.push(ok(entry({ body: "a", version: 2 })), ok(entry({ body: "ab", version: 3 })));
    mount(entry(), 80);
    await userEvent.type(screen.getByLabelText(/Observations/), "a");
    await waitFor(() => expect(saves()).toHaveLength(1));
    await userEvent.type(screen.getByLabelText(/Observations/), "b");
    await waitFor(() => expect(saves()).toHaveLength(2));
    expect(saves()[1][2]).toEqual({ method: "PATCH", body: { body: "ab" }, ifMatch: 2 });
  });

  it("saves nothing when nothing changed, and nothing by itself when it is switched off", async () => {
    mount(entry(), 30);
    await new Promise((resolve) => setTimeout(resolve, 120));
    expect(saves()).toEqual([]);
    const { unmount } = mount(entry(), null);
    await userEvent.type(screen.getAllByLabelText(/Observations/)[1], "x");
    await new Promise((resolve) => setTimeout(resolve, 120));
    expect(saves()).toEqual([]);
    unmount();
  });

  it("stops when the draft was changed somewhere else, and says so", async () => {
    answers.push(fail(409, { detail: { code: "stale_record", message: "stale", current_version: 3 } }));
    mount(entry(), 40);
    await userEvent.type(screen.getByLabelText(/Observations/), "x");
    await screen.findByTestId("stale");
    await userEvent.type(screen.getByLabelText(/Observations/), "y"); // more writing does not try again: it cannot succeed
    await new Promise((resolve) => setTimeout(resolve, 200));
    expect(saves()).toHaveLength(1);
    expect(screen.queryByTestId("autosave-note")).toBeNull();
  });

  it("does not send again what the server refused as invalid, until it is different", async () => {
    answers.push(fail(422, { detail: [{ loc: ["body", "body"], msg: "String should have at most 20000 characters", type: "string_too_long" }] }), ok(entry({ body: "xy", version: 2 })));
    mount(entry(), 40);
    await userEvent.type(screen.getByLabelText(/Observations/), "x");
    await waitFor(() => expect(saves()).toHaveLength(1));
    await new Promise((resolve) => setTimeout(resolve, 200));
    expect(saves()).toHaveLength(1); // the same text is not sent again and again
    await userEvent.type(screen.getByLabelText(/Observations/), "y");
    await waitFor(() => expect(saves()).toHaveLength(2)); // changed: tried again
    await waitFor(() => expect(status()).toBe("All changes saved"));
  });

  it("tries again later when the connection failed, and saves then", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      answers.push(fail(503, {}), ok(entry({ body: "x", version: 2 })));
      mount(entry(), 40);
      await userEvent.type(screen.getByLabelText(/Observations/), "x", { advanceTimers: vi.advanceTimersByTime });
      await vi.advanceTimersByTimeAsync(100);
      await waitFor(() => expect(saves()).toHaveLength(1));
      expect(await screen.findByText(/It will be tried again shortly/)).toBeTruthy();
      await vi.advanceTimersByTimeAsync(10_500);
      await waitFor(() => expect(saves()).toHaveLength(2));
      await waitFor(() => expect(status()).toBe("All changes saved"));
    } finally {
      vi.useRealTimers();
    }
  });

  it("saves at once when the tab is left, without waiting for the pause", async () => {
    answers.push(ok(entry({ body: "x", version: 2 })));
    mount(entry(), 60_000);
    await userEvent.type(screen.getByLabelText(/Observations/), "x");
    expect(saves()).toEqual([]);
    Object.defineProperty(document, "visibilityState", { configurable: true, get: () => "hidden" });
    try {
      document.dispatchEvent(new Event("visibilitychange"));
      await waitFor(() => expect(saves()).toHaveLength(1));
    } finally {
      Object.defineProperty(document, "visibilityState", { configurable: true, get: () => "visible" });
    }
  });

  it("saves drawn marks by itself too", async () => {
    answers.push(ok(entry({ version: 2 })));
    mount(entry(), 40);
    await userEvent.click(screen.getByTestId("tool-x"));
    tap(100, 75);
    await waitFor(() => expect(saves()).toHaveLength(1));
    expect((saves()[0][2] as { body: { marks: unknown[] } }).body.marks).toHaveLength(1);
  });
});
