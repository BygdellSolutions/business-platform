/**
 * The name of a downloaded PDF, accepted only in the shapes the backend makes (shared by the BFF, which re-sends it, and the browser,
 * which saves the file under it): `invoice-7.pdf`, or a journal entry's readable "Journal entry no. 2 - Blixten.pdf" (letters of any
 * language; never a path). The header carries a plain ASCII name for every client, plus the real UTF-8 name when it differs.
 */
export const DEFAULT_PDF_NAME = "invoice.pdf";

const INVOICE = /^(?:invoice|credit-note|receipt)(?:-[A-Za-z0-9._-]{1,60})?\.pdf$/;
const JOURNAL = /^(?:Journal entry no\.|Journalanteckning nr) \d{1,9} - [\p{L}\p{N} ._,()-]{1,80}\.pdf$/u;
const HEADER = /^attachment;\s*filename="([^"\\\r\n]*)"(?:;\s*filename\*=UTF-8''([A-Za-z0-9%._-]*))?$/;

const accepted = (name: string) => INVOICE.test(name) || JOURNAL.test(name);

export function pdfFilename(disposition: string | null): string {
  const found = HEADER.exec(disposition ?? "");
  if (!found) return DEFAULT_PDF_NAME;
  if (found[2] !== undefined) {
    try {
      const real = decodeURIComponent(found[2]);
      if (accepted(real)) return real;
    } catch {
      // A malformed escape: fall back to the plain name.
    }
  }
  return accepted(found[1]) ? found[1] : DEFAULT_PDF_NAME;
}

export function attachmentHeader(name: string): string {
  const plain = name.normalize("NFKD").replace(/[\u0300-\u036f]/g, "").replace(/[^A-Za-z0-9 ._,()-]/g, "_");
  if (plain === name) return `attachment; filename="${name}"`;
  const encoded = encodeURIComponent(name).replace(/[()]/g, (c) => `%${c.charCodeAt(0).toString(16).toUpperCase()}`);
  return `attachment; filename="${plain}"; filename*=UTF-8''${encoded}`;
}
