import { describe, expect, it } from "vitest";

import { attachmentHeader, DEFAULT_PDF_NAME, pdfFilename } from "@/lib/pdf-filename";

describe("pdfFilename", () => {
  it.each([
    ['attachment; filename="invoice-7.pdf"', "invoice-7.pdf"],
    ['attachment; filename="Journal entry no. 2 - Blixten.pdf"', "Journal entry no. 2 - Blixten.pdf"],
    ["attachment; filename=\"Journalanteckning nr 2 - Alvan.pdf\"; filename*=UTF-8''Journalanteckning%20nr%202%20-%20%C3%84lvan.pdf", "Journalanteckning nr 2 - Älvan.pdf"],
  ])("accepts %j", (given, expected) => {
    expect(pdfFilename(given)).toBe(expected);
  });

  it.each([
    null,
    "attachment",
    'attachment; filename="../../Journal entry no. 2 - x.pdf"',
    'attachment; filename="Journal entry no. 2 - x/y.pdf"',
    'attachment; filename="Journal entry no. 2 - x.exe"',
    'attachment; filename="Umeå HK.pdf"', // a readable name is only taken in a journal entry's shape
    "attachment; filename=\"invoice.pdf\"; filename*=UTF-8''%E0%A4%A", // a broken escape falls back to the plain name
  ])("falls back to the neutral name for %j", (given) => {
    const name = pdfFilename(given);
    expect(name).toBe(DEFAULT_PDF_NAME);
  });

  it("ignores a UTF-8 name that is not a safe name and keeps the plain one", () => {
    expect(pdfFilename("attachment; filename=\"Journal entry no. 2 - a.pdf\"; filename*=UTF-8''Journal%20entry%20no.%202%20-%20..%2F..%2Fx.pdf")).toBe("Journal entry no. 2 - a.pdf");
  });
});

describe("attachmentHeader", () => {
  it("sends a plain name as it is and adds the UTF-8 name only when it differs", () => {
    expect(attachmentHeader("invoice-7.pdf")).toBe('attachment; filename="invoice-7.pdf"');
    const header = attachmentHeader("Journal entry no. 3 - Zoë (II).pdf");
    expect(header).toBe("attachment; filename=\"Journal entry no. 3 - Zoe (II).pdf\"; filename*=UTF-8''Journal%20entry%20no.%203%20-%20Zo%C3%AB%20%28II%29.pdf");
    expect(pdfFilename(header)).toBe("Journal entry no. 3 - Zoë (II).pdf"); // what the proxy sends is what the browser reads back
  });
});
