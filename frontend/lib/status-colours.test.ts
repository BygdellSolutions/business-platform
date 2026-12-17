import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

/**
 * The status-colour standard (docs/status-colours.md): a status is shown with a tone from lib/status.ts, never a raw Tailwind
 * colour. Without this test the next screen quietly picks its own orange for "due" and the colours drift apart again.
 */
const RAW = /\b(?:[a-z-]+:)*(?:text|bg|border|ring|fill|stroke|from|to|via|divide|outline|decoration)-(?:red|amber|orange|yellow|lime|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose)-\d{2,3}\b/g;

function sources(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    if (name === "node_modules" || name === ".next" || name === "e2e") return [];
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return sources(path);
    return /\.tsx?$/.test(name) && !/\.test\.tsx?$/.test(name) && name !== "status.ts" ? [path] : [];
  });
}

describe("status colours", () => {
  it("no screen writes a raw colour class; statuses use the tones", () => {
    const offenders = sources(process.cwd()).flatMap((file) =>
      (readFileSync(file, "utf8").match(RAW) ?? []).map((hit) => `${file.slice(process.cwd().length + 1)}: ${hit}`),
    );
    expect(offenders).toEqual([]);
  });

  it("the check itself sees a raw colour", () => {
    expect('className="text-orange-700 dark:text-orange-300"'.match(RAW)).toHaveLength(2);
    expect('className="badge tone-danger tone-text border-(--danger)"'.match(RAW)).toBeNull();
  });
});
