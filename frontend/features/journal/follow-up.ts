/** How near a follow-up is, coloured like the stock badges (red, amber, green). `day` and `today` are YYYY-MM-DD. */
export function followUpState(day: string, today: string): { label: string; tone: string } {
  const days = Math.round((Date.parse(day) - Date.parse(today)) / 86_400_000);
  if (days < 0) return { label: "Overdue", tone: "tone-danger" };
  if (days === 0) return { label: "Today", tone: "tone-warning" };
  if (days <= 7) return { label: "Within 7 days", tone: "tone-warning" };
  return { label: "Upcoming", tone: "tone-success" };
}
