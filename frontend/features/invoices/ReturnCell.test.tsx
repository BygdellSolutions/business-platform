import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { ReturnCell } from "./ReturnCell";

const today = "2026-12-17";

describe("the invoice list's Return cell", () => {
  it("says Overdue in red once the follow-up date has passed", () => {
    render(<ReturnCell invoice={{ return_follow_up_on: "2026-10-16", return_follow_up_due: true }} today={today} />);
    expect(screen.getByTestId("return-box")).toHaveTextContent("Overdue");
    expect(screen.getByTestId("return-box")).toHaveClass("tone-danger");
    expect(document.body.textContent).toContain("· follow up");
  });

  it("says Due in amber on the day", () => {
    render(<ReturnCell invoice={{ return_follow_up_on: today, return_follow_up_due: true }} today={today} />);
    expect(screen.getByTestId("return-box")).toHaveTextContent("Due");
    expect(screen.getByTestId("return-box")).toHaveClass("tone-warning");
  });

  it("says Open before the date", () => {
    render(<ReturnCell invoice={{ return_follow_up_on: "2026-12-24", return_follow_up_due: false }} today={today} />);
    expect(screen.getByTestId("return-box")).toHaveTextContent("Open");
    expect(screen.getByTestId("return-box")).not.toHaveClass("tone-danger");
  });
});
