import { describe, expect, it } from "vitest";

import { dueState } from "@/lib/status";

describe("dueState", () => {
  it("is red once passed, amber from today through 7 days, green after that", () => {
    const state = (day: string) => dueState(day, "2026-12-28");
    expect(state("2026-12-27")).toEqual({ label: "Overdue", tone: "tone-danger", overdue: true });
    expect(state("2026-12-28")).toEqual({ label: "Today", tone: "tone-warning", overdue: false });
    expect(state("2027-01-04")).toEqual({ label: "Within 7 days", tone: "tone-warning", overdue: false });
    expect(state("2027-01-05")).toEqual({ label: "Upcoming", tone: "tone-success", overdue: false });
  });
});
