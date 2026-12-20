import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("server-only", () => ({}));
const serverRead = vi.fn();
const serverReadOrNull = vi.fn();
vi.mock("@/lib/server-api", () => ({ serverRead: (...args: unknown[]) => serverRead(...args), serverReadOrNull: (...args: unknown[]) => serverReadOrNull(...args) }));

import { readRecordHistory } from "@/lib/history-server";

const ID = "11111111-2222-4333-8444-555555555555";

describe("readRecordHistory", () => {
  beforeEach(() => {
    serverRead.mockReset();
    serverReadOrNull.mockReset();
  });

  it("looks up names only for values that are ids, never for text a custom field holds", async () => {
    serverRead.mockResolvedValue({
      people: [],
      events: [{ id: 1, changes: { customer_id: { from: "../../admin/secret", to: ID }, owner_id: { from: "x?y=1", to: null } } }],
    });
    serverReadOrNull.mockResolvedValue({ name: "Anna" });

    const data = await readRecordHistory("org", "horse", "h1");

    const paths = serverReadOrNull.mock.calls.map((call) => call[1]);
    expect(paths).toEqual([`/api/customers/${ID}`]); // the id is fetched; the path-like text never reaches a URL
    expect(data.names).toEqual({ [ID]: "Anna" });
  });
});
