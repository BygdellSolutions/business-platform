import Link from "next/link";

import { BUTTON_VARIANTS, PRIMARY_LINK } from "@/components/ui/Button";
import { AttentionStrip } from "@/features/dashboard/AttentionStrip";
import { SummaryCard } from "@/features/dashboard/SummaryCard";
import { TodayList } from "@/features/dashboard/TodayList";
import type { Appointment, DraftOverview, InventorySummary, InvoicingSummary, Organization, SalesSummary } from "@/lib/api/types";
import { windowOf } from "@/lib/calendar";
import { getCredential } from "@/lib/auth/credential";
import { getMemberships } from "@/lib/orgs";
import { canUseJournal, canWriteRecords } from "@/lib/roles";
import { serverRead } from "@/lib/server-api";

/**
 * The organization at a glance: what needs doing (draft orders and invoices, invoices past their due date, returns, stock
 * problems) and how the month is going. Each figure comes from the module that owns it and counts this organization
 * only; amounts are per currency. Every card links to the list where the work is done.
 */
const MONTH = /^\d{4}-(0[1-9]|1[0-2])$/;

export default async function Dashboard({
  params,
  searchParams,
}: {
  params: Promise<{ orgId: string }>;
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const { orgId } = await params;
  const requested = (await searchParams).month;
  // Only a well-formed month up to the organization's current one is passed on (the backend refuses a future month);
  // anything else shows the current month.
  const { today, timezone } = await serverRead<Organization>(orgId, "/api/organization");
  const month = typeof requested === "string" && MONTH.test(requested) && requested <= today.slice(0, 7) ? requested : null;
  const monthQuery = month ? `?${new URLSearchParams({ month })}` : "";
  // The layout has already validated the user and the organization; this read is memoized.
  const credential = await getCredential();
  const result = credential ? await getMemberships(credential) : null;
  const organization = result?.status === "ok" ? result.memberships.find((m) => m.id === orgId) : undefined;
  const role = organization?.role;
  const todayWindow = windowOf("day", today, timezone);
  const [sales, invoicing, inventory, journal, bookings] = await Promise.all([
    serverRead<SalesSummary>(orgId, "/api/transactions/summary", monthQuery),
    serverRead<InvoicingSummary>(orgId, "/api/invoices/summary", monthQuery),
    serverRead<InventorySummary>(orgId, "/api/inventory/summary"),
    // Accountants and viewers have no journal: nothing is even asked of the backend for them.
    canUseJournal(role) ? serverRead<DraftOverview>(orgId, "/api/journal/summary") : Promise.resolve(null),
    serverRead<Appointment[]>(orgId, "/api/appointments", `?${new URLSearchParams(todayWindow)}`),
  ]);
  const base = `/o/${orgId}`;

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-wrap items-baseline justify-between gap-4">
        <div>
          <h1 className="text-[28px] leading-tight font-semibold tracking-tight">Dashboard</h1>
          <p className="text-sm text-zinc-600 dark:text-zinc-400">
            You are working in <strong data-testid="dashboard-org">{organization?.name}</strong> as <strong>{role}</strong> · {sales.today}
          </p>
        </div>
        <div className="flex flex-wrap gap-3 text-sm" data-testid="quick-actions">
          {canWriteRecords(role) && (
            <>
              <Link href={`${base}/transactions/new`} className={PRIMARY_LINK}>
                New order
              </Link>
              <Link href={`${base}/customers/new`} className={BUTTON_VARIANTS.secondary}>
                New customer
              </Link>
            </>
          )}
        </div>
      </div>

      <AttentionStrip
        items={[
          { label: "past due date", count: invoicing.past_due.count, href: `${base}/invoices?payment=overdue` },
          { label: "ready to invoice", count: invoicing.ready_to_invoice.count, href: `${base}/invoices/new` },
          { label: "refunds due", count: invoicing.refund_due.count, href: `${base}/invoices?payment=refund_due` },
          { label: "returns to follow up", count: invoicing.returns_follow_up_due, href: `${base}/invoices?returns=follow_up_due` },
          { label: "horses to follow up", count: journal?.follow_ups_due ?? 0, href: `${base}/follow-ups` },
          { label: "out of stock", count: inventory.out_of_stock, href: `${base}/inventory?state=out_of_stock` },
          { label: "low on stock", count: inventory.low_stock, href: `${base}/inventory?state=low_stock` },
        ]}
      />

      <TodayList orgId={orgId} appointments={bookings} zone={timezone} />

      <section aria-label="To do" className="flex flex-col gap-2">
        <h2 className="text-lg font-semibold">To do</h2>
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <SummaryCard title="Draft orders" count={sales.drafts} href={`${base}/transactions?status=draft`} testId="card-drafts" />
          {/* Orders are invoiced from the order itself, by delivery; this fills when a role that may not invoice completed or
              delivered one, the invoice step was refused, or an order nobody has invoiced yet gets a later delivery. */}
          {invoicing.ready_to_invoice.count > 0 && (
            <SummaryCard
              title="Ready to invoice"
              count={invoicing.ready_to_invoice.count}
              amounts={invoicing.ready_to_invoice.amounts}
              href={`${base}/invoices/new`}
              note="Delivered and not on an invoice yet (only what is delivered is invoiced)."
              testId="card-ready"
              tone="attention"
            />
          )}
          {journal !== null && (
            <SummaryCard
              title="Draft journal entries"
              count={journal.drafts}
              href={`${base}/journal`}
              note={role === "employee" ? "Your entries that are not finalized yet." : "Entries not finalized yet, of every horse."}
              testId="card-draft-journals"
              tone="attention"
            />
          )}
          {journal !== null && (
            <SummaryCard
              title="Journal follow-ups due"
              count={journal.follow_ups_due}
              href={`${base}/follow-ups`}
              note="Horses whose follow-up date is today or has passed."
              testId="card-follow-ups"
              tone="attention"
            />
          )}
          <SummaryCard title="Draft invoices" count={invoicing.draft_invoices} href={`${base}/invoices?state=draft`} testId="card-draft-invoices" />
          <SummaryCard
            title="Past due date"
            count={invoicing.past_due.count}
            amounts={invoicing.past_due.amounts}
            href={`${base}/invoices?payment=overdue`}
            note="Issued, past the due date and not fully paid: what is still remaining."
            testId="card-past-due"
            tone="attention"
          />
          <SummaryCard
            title="Returns to handle"
            count={invoicing.returns_open}
            // The count is every open return, so the link lists every open return (the follow-up-due filter showed fewer).
            href={`${base}/invoices?returns=open`}
            note={
              invoicing.returns_follow_up_due > 0
                ? `${invoicing.returns_follow_up_due} to follow up today or earlier.`
                : "Open return cases (requested, goods received or approved, not yet credited)."
            }
            testId="card-returns"
            tone={invoicing.returns_follow_up_due > 0 ? "attention" : undefined}
          />
          {invoicing.refund_due.count > 0 && (
            <SummaryCard
              title="Refunds due"
              count={invoicing.refund_due.count}
              amounts={invoicing.refund_due.amounts}
              href={`${base}/invoices?payment=refund_due`}
              note="Paid beyond what is owed after credit notes: money to pay back."
              testId="card-refund-due"
              tone="attention"
            />
          )}
        </div>
      </section>

      {inventory.tracked_items > 0 && (
        <section aria-label="Stock" className="flex flex-col gap-2">
          <h2 className="text-lg font-semibold">Stock</h2>
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <SummaryCard title="Out of stock" count={inventory.out_of_stock} href={`${base}/inventory?state=out_of_stock`} testId="card-out-of-stock" tone="attention" />
            <SummaryCard title="Low stock" count={inventory.low_stock} href={`${base}/inventory?state=low_stock`} testId="card-low-stock" tone="attention" />
            <SummaryCard
              title="Sales waiting for stock"
              count={inventory.open_backorders}
              note={inventory.backordered_items > 0 ? `${inventory.backordered_items} product(s)` : undefined}
              href={`${base}/inventory?state=backordered`}
              testId="card-backorders"
              tone="attention"
            />
            <SummaryCard title="Deliveries on their way" count={inventory.incoming_deliveries} href={`${base}/inventory?state=incoming`} testId="card-incoming" />
          </div>
        </section>
      )}

      <section aria-label="Pending" className="flex flex-col gap-2">
        <h2 className="text-lg font-semibold">Pending</h2>
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          <SummaryCard
            title="Unpaid invoices"
            count={invoicing.unpaid.count}
            amounts={invoicing.unpaid.amounts}
            href={`${base}/invoices?payment=open`}
            note="Issued and not fully paid: what is still remaining."
            testId="card-unpaid"
          />
          <SummaryCard
            title="Not yet due"
            count={invoicing.not_yet_due.count}
            amounts={invoicing.not_yet_due.amounts}
            href={`${base}/invoices?payment=not_yet_due`}
            note="Remaining, due date not passed (or none)."
            testId="card-not-yet-due"
          />
          <SummaryCard
            title="Partially paid"
            count={invoicing.partially_paid.count}
            amounts={invoicing.partially_paid.amounts}
            href={`${base}/invoices?state=partially_paid`}
            note="Some paid; the amount is what is left."
            testId="card-partially-paid"
          />
        </div>
      </section>

      <section aria-label="Month" className="flex flex-col gap-2">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 className="text-lg font-semibold" data-testid="month-heading">
            {sales.next_month === null ? "This month" : "Month"} · {sales.month} ({sales.month_start} – {sales.month_end})
          </h2>
          <form action={base} className="flex items-center gap-2 text-sm" data-testid="month-picker">
            <Link href={`${base}?month=${sales.previous_month}`} className="rounded border border-zinc-400 px-2 py-1" aria-label="Previous month" data-testid="previous-month">
              ←
            </Link>
            <input type="month" name="month" defaultValue={sales.month} max={sales.today.slice(0, 7)} aria-label="Month" className="rounded border border-zinc-400 px-2 py-1 dark:bg-zinc-900" />
            <button type="submit" className={BUTTON_VARIANTS.secondary}>
              Show
            </button>
            {sales.next_month !== null && (
              <>
                <Link href={`${base}?month=${sales.next_month}`} className="rounded border border-zinc-400 px-2 py-1" aria-label="Next month" data-testid="next-month">
                  →
                </Link>
                <Link href={base} className="underline">
                  This month
                </Link>
              </>
            )}
          </form>
        </div>
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <SummaryCard
            title="Completed sales"
            count={sales.completed_this_month.count}
            amounts={sales.completed_this_month.amounts}
            href={`${base}/transactions?status=completed&date_from=${sales.month_start}&date_to=${sales.month_end}`}
            note="Including VAT."
            testId="card-completed"
          />
          <SummaryCard title="Services performed" count={sales.services_this_month} testId="card-services" />
          <SummaryCard
            title="Invoiced"
            count={invoicing.issued_this_month.count}
            amounts={invoicing.issued_this_month.amounts}
            href={`${base}/invoices?state=issued&date_from=${sales.month_start}&date_to=${sales.month_end}`}
            note="Issued invoices, including VAT."
            testId="card-invoiced"
          />
          <SummaryCard
            title="Paid"
            count={invoicing.paid_this_month.count}
            amounts={invoicing.paid_this_month.amounts}
            href={`${base}/invoices?paid_from=${sales.month_start}&paid_to=${sales.month_end}`}
            note="Invoice payments and counter sales in this month."
            testId="card-paid"
          />
          <SummaryCard
            title="Counter sales"
            count={invoicing.counter_sales_this_month.count}
            amounts={invoicing.counter_sales_this_month.amounts}
            note="Orders paid now (Swish, card, cash), including VAT."
            testId="card-counter-sales"
          />
        </div>
      </section>

      <section aria-label="Year" className="flex flex-col gap-2">
        <h2 className="text-lg font-semibold" data-testid="year-heading">
          {sales.year_end === sales.today ? "This year" : "Year"} · {sales.year} ({sales.year_start} – {sales.year_end})
        </h2>
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <SummaryCard
            title="Completed sales"
            count={sales.completed_this_year.count}
            amounts={sales.completed_this_year.amounts}
            href={`${base}/transactions?status=completed&date_from=${sales.year_start}&date_to=${sales.year_end}`}
            note="Including VAT."
            testId="card-year-completed"
          />
          <SummaryCard title="Services performed" count={sales.services_this_year} testId="card-year-services" />
          <SummaryCard
            title="Invoiced"
            count={invoicing.issued_this_year.count}
            amounts={invoicing.issued_this_year.amounts}
            href={`${base}/invoices?state=issued&date_from=${sales.year_start}&date_to=${sales.year_end}`}
            note="Issued invoices, including VAT."
            testId="card-year-invoiced"
          />
          <SummaryCard
            title="Paid"
            count={invoicing.paid_this_year.count}
            amounts={invoicing.paid_this_year.amounts}
            href={`${base}/invoices?paid_from=${sales.year_start}&paid_to=${sales.year_end}`}
            note="Invoice payments and counter sales in this year."
            testId="card-year-paid"
          />
          <SummaryCard
            title="Counter sales"
            count={invoicing.counter_sales_this_year.count}
            amounts={invoicing.counter_sales_this_year.amounts}
            note="Orders paid now (Swish, card, cash), including VAT."
            testId="card-year-counter-sales"
          />
        </div>
      </section>


    </div>
  );
}
