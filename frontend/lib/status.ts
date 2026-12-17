/**
 * Status colours: ONE meaning per tone, used by every badge, notice and status text (the full table is docs/status-colours.md).
 * Never write a raw colour class (text-red-700, bg-amber-100, ...) for a status: pick a tone here and render `badge ${tone}`
 * (or `tone-text ${tone}` for plain text). The guard test status-colours.test.ts fails on raw colours.
 */
export const TONE = {
  danger: "tone-danger", // overdue, failed, out of stock, a problem to fix
  warning: "tone-warning", // needs action soon: draft, due today, low stock, money to pay back, unsaved
  success: "tone-success", // done or healthy: paid, completed, in stock, upcoming and on track
  info: "tone-info", // in flight, informational: issued, unpaid, incoming
  primary: "tone-primary", // waiting on someone else: waiting for stock or delivery, invoiced
  purple: "tone-purple", // partway: partially paid, partially fulfilled, partly invoiced
  neutral: "tone-neutral", // finished or inactive: cancelled, credited, fulfilled, inactive
  orange: "tone-orange", // an open case to handle: open return, not invoiced
  teal: "tone-teal", // communication: sent
} as const;

/**
 * How near a date is that somebody must act on (a follow-up, a due date): red once passed, amber today and up to 7 days
 * ahead, green after that. `day` and `today` are YYYY-MM-DD. Every "due" or "overdue" label in the app comes from here.
 */
export function dueState(day: string, today: string): { label: string; tone: string; overdue: boolean } {
  const days = Math.round((Date.parse(day) - Date.parse(today)) / 86_400_000);
  if (days < 0) return { label: "Overdue", tone: TONE.danger, overdue: true };
  if (days === 0) return { label: "Today", tone: TONE.warning, overdue: false };
  if (days <= 7) return { label: "Within 7 days", tone: TONE.warning, overdue: false };
  return { label: "Upcoming", tone: TONE.success, overdue: false };
}
