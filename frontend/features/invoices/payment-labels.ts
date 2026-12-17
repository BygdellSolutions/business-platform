import type { Invoice, ReturnState } from "@/lib/api/types";

/** Payment words, in a plain module (not a client component) so server pages can use them too. */
export const PAYMENT_STATES: Record<NonNullable<Invoice["payment_status"]>, string> = {
  unpaid: "Unpaid",
  partially_paid: "Partially paid",
  paid: "Paid",
};

/** The badge tone of each return state: waiting on us (amber), approved and about to be credited (blue), done (green), turned down (grey). */
export const RETURN_TONES: Record<ReturnState, string> = {
  requested: "tone-warning",
  goods_received: "tone-warning",
  approved: "tone-info",
  rejected: "tone-neutral",
  credited: "tone-success",
};

export const RETURN_STATES: Record<ReturnState, string> = {
  requested: "Requested",
  goods_received: "Goods received",
  approved: "Approved, to credit",
  rejected: "Rejected",
  credited: "Credited",
};

export const PAYMENT_METHODS = [
  { value: "bankgiro", label: "Bankgiro" },
  { value: "plusgiro", label: "Plusgiro" },
  { value: "bank_transfer", label: "Bank transfer" },
  { value: "swish", label: "Swish" },
  { value: "card", label: "Card" },
  { value: "cash", label: "Cash" },
  { value: "other", label: "Other" },
];
