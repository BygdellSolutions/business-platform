import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { PaymentsPanel } from "@/features/invoices/PaymentsPanel";
import { invoice } from "@/features/invoices/testing";
import type { Invoice, InvoicePayment } from "@/lib/api/types";
import type { MoneyString } from "@/lib/decimal";

vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh: vi.fn(), push: vi.fn() }) }));
vi.mock("@/components/shell/org-context", () => ({ useOrgId: () => "00000000-0000-4000-8000-0000000000a1" }));

afterEach(() => vi.unstubAllGlobals());

const money = (value: string) => value as MoneyString;

const issued = (over: Partial<Invoice> = {}) =>
  invoice({ status: "issued", payment_status: "unpaid", paid_amount: money("0.00"), outstanding_amount: money("1062.50"), refund_due_amount: money("0.00"), reminder_fee_unpaid: money("0.00"), ...over });
const paid = (over: Partial<Invoice> = {}) => issued({ payment_status: "paid", paid_amount: money("1062.50"), outstanding_amount: money("0.00"), ...over });
const payment = (over: Partial<InvoicePayment> = {}): InvoicePayment => ({
  id: "p1", kind: "payment", amount: money("1062.50"), fee_amount: money("0.00"), paid_on: "2026-12-20", method: "bankgiro", reference: null, note: null,
  reverses_payment_id: null, reversed: false, created_at: "2026-12-20T10:00:00Z", created_by_name: "Tina", ...over,
});

const panel = (value: Invoice) => render(<PaymentsPanel invoice={value} canRecord today="2026-12-20" timeZone={null} />);

async function record() {
  const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify(paid()), { status: 201, headers: { "content-type": "application/json" } }));
  vi.stubGlobal("fetch", fetchMock);
  await userEvent.click(screen.getByTestId("record-payment"));
  await waitFor(() => expect(fetchMock).toHaveBeenCalled());
  return JSON.parse(String((fetchMock.mock.calls[0] as [string, RequestInit])[1].body));
}

describe("PaymentsPanel and the reminder fee", () => {
  it("prefills an unpaid reminder fee next to the amount and sends both", async () => {
    panel(issued({ reminder_fee_unpaid: money("60.00") }));
    expect(screen.getByLabelText("Reminder fee (SEK)")).toHaveValue("60.00");
    expect(await record()).toMatchObject({ amount: "1062.50", fee_amount: "60.00" });
  });

  it("has no fee field, and sends none, when no fee is unpaid", async () => {
    panel(issued());
    expect(screen.queryByLabelText("Reminder fee (SEK)")).toBeNull();
    expect(await record()).not.toHaveProperty("fee_amount");
  });

  it("still takes the fee on an invoice that is paid", async () => {
    panel(paid({ reminder_fee_unpaid: money("60.00") }));
    expect(await record()).toMatchObject({ amount: "0.00", fee_amount: "60.00" });
  });

  it("gives the fee its own column only when a payment carried one", () => {
    const view = panel(paid({ payments: [payment()] }));
    expect(screen.queryByText("Reminder fee")).toBeNull();
    view.unmount();

    panel(paid({ payments: [payment({ fee_amount: money("60.00") })] }));
    expect(screen.getByRole("columnheader", { name: /Reminder fee/ })).toBeTruthy();
    expect(within(screen.getByTestId("payment-row")).getByText(/60[.,]00/)).toBeTruthy();
  });
});
