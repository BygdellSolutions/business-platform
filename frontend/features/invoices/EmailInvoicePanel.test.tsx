import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { EmailInvoicePanel, failureText } from "@/features/invoices/EmailInvoicePanel";
import type { InvoiceEmailDraft, InvoiceEmailLog } from "@/lib/api/types";

const { refresh } = vi.hoisted(() => ({ refresh: vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh, push: vi.fn() }) }));
vi.mock("@/components/shell/org-context", () => ({ useOrgId: () => "00000000-0000-4000-8000-0000000000a1" }));

afterEach(() => vi.unstubAllGlobals());

const draft = (over: Partial<InvoiceEmailDraft> = {}): InvoiceEmailDraft => ({ to: "kund@example.test", subject: "Faktura 1001 från Org A", message: "", ...over });
const log = (over: Partial<InvoiceEmailLog> = {}): InvoiceEmailLog => ({ id: "e1", to_email: "kund@example.test", subject: "s", note: null, status: "sent", error: null, created_at: "2026-10-18T10:00:00Z", sent_by_name: "Tina", ...over });

function answer(status: number, body: unknown) {
  const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } }));
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

describe("EmailInvoicePanel", () => {
  it("says an email left at sending may have gone out, in the warning tone", () => {
    render(<EmailInvoicePanel invoiceId="inv1" draft={draft()} canSend emails={[log({ status: "sending" })]} timeZone={null} />);
    expect(screen.getByText("Unknown: may have been sent")).toHaveClass("tone-warning");
  });

  it("reads the list again when the send fails, since the email may be on record", async () => {
    refresh.mockClear();
    answer(500, {});
    render(<EmailInvoicePanel invoiceId="inv1" draft={draft()} canSend emails={[]} timeZone={null} />);
    await userEvent.click(screen.getByTestId("send-invoice-email"));
    await waitFor(() => expect(refresh).toHaveBeenCalled());
  });

  it("fills in the customer's address and sends the invoice with the message", async () => {
    const fetchMock = answer(201, log({ status: "sent" }));
    render(<EmailInvoicePanel invoiceId="inv1" draft={draft()} canSend emails={[]} timeZone={null} />);

    expect(screen.getByLabelText("Send to")).toHaveValue("kund@example.test");
    await userEvent.type(screen.getByLabelText("Message (optional)"), "Tack!");
    expect(screen.getByLabelText("Subject")).toHaveValue("Faktura 1001 från Org A");
    await userEvent.click(screen.getByTestId("send-invoice-email"));

    await waitFor(() => expect(screen.getByTestId("email-sent")).toHaveTextContent("Invoice sent to kund@example.test."));
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("/api/o/00000000-0000-4000-8000-0000000000a1/invoices/inv1/email");
    expect(JSON.parse(String(init.body))).toEqual({ to: "kund@example.test", subject: "Faktura 1001 från Org A", note: "Tack!" });
  });

  it("says plainly when it did not go, and never shows the provider's words", async () => {
    answer(201, log({ status: "failed", error: "unauthorized" }));
    render(<EmailInvoicePanel invoiceId="inv1" draft={draft()} canSend emails={[]} timeZone={null} />);
    await userEvent.click(screen.getByTestId("send-invoice-email"));
    await waitFor(() => expect(screen.getByTestId("email-failed")).toHaveTextContent("Email sending is not working right now"));
    expect(screen.queryByTestId("email-sent")).toBeNull();
  });

  it("asks for an address when the customer has none, and cannot send without one", async () => {
    render(<EmailInvoicePanel invoiceId="inv1" draft={draft({ to: "" })} canSend emails={[]} timeZone={null} />);
    expect(screen.getByTestId("no-customer-email")).toBeInTheDocument();
    expect(screen.getByTestId("send-invoice-email")).toBeDisabled();
  });

  it("starts from the pre-made text, sends what was changed, and goes back to the pre-made text for the next one", async () => {
    const fetchMock = answer(201, log({ status: "sent" }));
    render(<EmailInvoicePanel invoiceId="inv1" draft={draft({ subject: "Rubrik", message: "Hej Anna, tack!" })} canSend emails={[]} timeZone={null} />);
    const box = screen.getByLabelText("Message (optional)");
    expect(box).toHaveValue("Hej Anna, tack!");

    await userEvent.type(box, " Ring mig.");
    await userEvent.click(screen.getByTestId("send-invoice-email"));

    await waitFor(() => expect(screen.getByTestId("email-sent")).toBeInTheDocument());
    expect(JSON.parse(String((fetchMock.mock.calls[0] as [string, RequestInit])[1].body)).note).toBe("Hej Anna, tack! Ring mig.");
    expect(box).toHaveValue("Hej Anna, tack!");
  });

  it("serves a receipt too: its own address to send to, its own words, and no mention of an invoice", async () => {
    const fetchMock = answer(201, log({ status: "sent" }));
    render(<EmailInvoicePanel invoiceId="order1" kind="receipt" draft={draft({ subject: "Kvitto 1001" })} canSend emails={[]} timeZone={null} />);

    expect(screen.getByTestId("email-receipt")).toBeInTheDocument();
    expect(screen.getByTestId("send-invoice-email")).toHaveTextContent("Send receipt by email");
    expect(screen.getByText(/The receipt is attached as a PDF/)).toBeInTheDocument();
    expect(screen.queryByText(/invoice number/)).toBeNull();
    await userEvent.click(screen.getByTestId("send-invoice-email"));

    await waitFor(() => expect(screen.getByTestId("email-sent")).toHaveTextContent("Receipt sent to kund@example.test."));
    expect((fetchMock.mock.calls[0] as [string, RequestInit])[0]).toBe("/api/o/00000000-0000-4000-8000-0000000000a1/invoices/receipts/order1/email");
  });

  it("tells a reader who cannot send a receipt who can", () => {
    render(<EmailInvoicePanel invoiceId="order1" kind="receipt" draft={draft()} canSend={false} emails={[]} timeZone={null} />);
    expect(screen.getByText("Only people who can change records can email receipts.")).toBeInTheDocument();
  });

  it("shows the list to a reader but no form", () => {
    render(<EmailInvoicePanel invoiceId="inv1" draft={draft()} canSend={false} emails={[log(), log({ id: "e2", status: "failed", error: "rejected" })]} timeZone={null} />);
    expect(screen.queryByTestId("send-invoice-email")).toBeNull();
    expect(screen.getAllByTestId("invoice-email")).toHaveLength(2);
    expect(screen.getByText("Only owners, admins and accountants can email invoices.")).toBeInTheDocument();
  });

  it("explains each failure in plain words", () => {
    expect(failureText("rejected")).toContain("address was refused");
    expect(failureText("unavailable")).toContain("Try again in a moment");
    expect(failureText("not_configured")).toContain("not working right now");
    expect(failureText(null)).toContain("not working right now");
  });
});

describe("EmailInvoicePanel: what each attempt says", () => {
  it("says Sent for an email the service delivered or accepted to deliver, and Not sent for one that failed", () => {
    const emails = [log({ id: "a", status: "sent" }), log({ id: "b", status: "queued" }), log({ id: "c", status: "failed", error: "rejected" })];
    render(<EmailInvoicePanel invoiceId="inv1" draft={draft()} canSend emails={emails} timeZone={null} bare />);
    const rows = screen.getAllByTestId("invoice-email").map((row) => row.textContent ?? "");
    expect(rows[0]).toContain("Sent");
    expect(rows[1]).toContain("Sent");
    expect(rows[2]).toContain("Not sent");
    expect(screen.queryByText(/On its way/)).toBeNull();
  });
});

describe("EmailInvoicePanel: the PDF of a sent reminder", () => {
  it("offers a download for a reminder that went out, and none for an ordinary email or a failed one", () => {
    const emails = [
      log({ id: "r1", reminder_due_date: "2026-12-31", reminder_fee: "0.00", has_pdf: true }),
      log({ id: "p1" }),
      log({ id: "r2", reminder_due_date: "2026-12-31", has_pdf: true, status: "failed", error: "unavailable" }),
    ];
    render(<EmailInvoicePanel invoiceId="inv1" draft={draft()} canSend emails={emails} timeZone={null} bare />);
    expect(screen.getAllByRole("button", { name: "Download PDF" })).toHaveLength(1);
    expect(screen.getAllByTestId("invoice-email")[0]).toHaveTextContent("Reminder");
  });
});

describe("EmailInvoicePanel as a payment reminder", () => {
  const reminder = { ...draft({ subject: "Påminnelse för faktura 1001" }), due_date: "2026-12-31", fee: "20.00", max_fee: "60.00", outstanding: "1062.50", original_due_date: "2026-12-01" };

  it("shows what is owed, sends the new date and the fee with the same invoice, and says it is a reminder", async () => {
    const fetchMock = answer(201, log({ reminder_due_date: "2026-12-31", reminder_fee: "40.00" }));
    render(<EmailInvoicePanel invoiceId="inv1" draft={reminder} reminder={reminder} currency="SEK" today="2026-12-17" canSend emails={[]} timeZone={null} bare />);

    expect(screen.queryByTestId("reminder-fields")).toBeNull(); // an ordinary invoice email until the reminder button is pressed
    await userEvent.click(screen.getByTestId("toggle-reminder"));
    expect(screen.getByLabelText("Subject")).toHaveValue("Påminnelse för faktura 1001");
    expect(screen.getByTestId("reminder-owed")).toHaveTextContent("1062.50 SEK");
    expect(screen.getByLabelText("New date to pay by")).toHaveValue("2026-12-31");
    expect(screen.getByLabelText(/Reminder fee/)).toHaveValue("20.00");
    await userEvent.clear(screen.getByLabelText(/Reminder fee/));
    await userEvent.type(screen.getByLabelText(/Reminder fee/), "40.00");
    await userEvent.click(screen.getByRole("button", { name: "Send reminder" }));

    await waitFor(() => expect(fetchMock).toHaveBeenCalled());
    const [, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(JSON.parse(String(init.body))).toMatchObject({ reminder_due_date: "2026-12-31", reminder_fee: "40.00", to: "kund@example.test" });
    expect(await screen.findByTestId("email-sent")).toHaveTextContent("Reminder sent");
  });

  it("an ordinary invoice email sends no reminder fields", async () => {
    const fetchMock = answer(201, log());
    render(<EmailInvoicePanel invoiceId="inv1" draft={draft()} canSend emails={[]} timeZone={null} />);
    await userEvent.click(screen.getByTestId("send-invoice-email"));
    await waitFor(() => expect(fetchMock).toHaveBeenCalled());
    expect(String((fetchMock.mock.calls[0] as [string, RequestInit])[1].body)).not.toContain("reminder");
  });
});
