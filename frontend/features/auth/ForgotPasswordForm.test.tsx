import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ForgotPasswordForm } from "@/features/auth/ForgotPasswordForm";

afterEach(() => vi.unstubAllGlobals());

const PRE = "P".repeat(43);
const reply = (status: number, body: unknown = {}) => Promise.resolve(new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } }));

async function ask(status: number) {
  const fetchMock = vi.fn().mockImplementation((url: string) => (url === "/api/auth/pre" ? reply(200, { token: PRE }) : reply(status, { ok: true })));
  vi.stubGlobal("fetch", fetchMock);
  render(<ForgotPasswordForm />);
  await waitFor(() => expect(screen.getByTestId("forgot-submit")).toBeEnabled());
  await userEvent.type(screen.getByLabelText("Email"), "ada@example.test");
  await userEvent.click(screen.getByTestId("forgot-submit"));
  return fetchMock;
}

describe("ForgotPasswordForm", () => {
  it("sends the address with the pre-auth header and says what happens next without confirming the account", async () => {
    const fetchMock = await ask(202);

    await waitFor(() => expect(screen.getByTestId("forgot-sent")).toHaveTextContent("If that address has an account"));
    const [url, init] = fetchMock.mock.calls.find(([u]) => u === "/api/auth/password-reset") as [string, RequestInit & { headers: Record<string, string> }];
    expect(url).toBe("/api/auth/password-reset");
    expect(init.headers["x-pre-auth"]).toBe(PRE);
    expect(JSON.parse(String(init.body))).toEqual({ email: "ada@example.test" });
  });

  it("says so when there were too many attempts, and keeps the form", async () => {
    await ask(429);

    await waitFor(() => expect(screen.getByTestId("forgot-error")).toHaveTextContent("Too many attempts"));
    expect(screen.queryByTestId("forgot-sent")).toBeNull();
  });
});
