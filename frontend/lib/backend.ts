import "server-only";

/**
 * The ONLY module that talks to FastAPI.
 *
 * Browsers never call FastAPI and never send identity or organization headers. Server
 * components and the BFF route handler call `backendFetch`, which builds the request headers
 * from scratch: nothing the client sent is copied, and `X-Dev-User-Email` / `X-Organization-Id`
 * are added here and nowhere else. FastAPI stays the authority: it independently verifies
 * the user and their membership in the organization on every scoped request; the header is
 * only a selector.
 *
 * Every upstream request also carries, set here and nowhere else: the BFF internal secret (when configured; always
 * in production) and the request id the BFF generated. Neither can come from the browser.
 */

import type { Credential } from "@/lib/auth/credential";
import { REQUEST_ID_HEADER, currentRequestId, errorType, logEvent, newRequestId } from "@/lib/observability";
import { BFF_SECRET_HEADER, backendOrigin, bffSecret } from "@/lib/runtime-config";
import { UUID, isUuid } from "@/lib/uuid";

const TIMEOUT_MS = 15_000;
const READINESS_TIMEOUT_MS = 3_000;
/** The complete copy of an organization's data is streamed for as long as it takes (the backend ends it after twenty minutes). */
export const EXPORT_TIMEOUT_MS = 20 * 60 * 1000;

export { UUID, isUuid };

/** The backend origin (see lib/runtime-config.ts: development defaults to localhost, production requires a private address and never falls back). */
export function backendUrl(): string {
  return backendOrigin();
}

/** Areas of the FastAPI app the browser may reach through the BFF. */
export const ALLOWED_API_AREAS = [
  "appointments",
  "customers",
  "suppliers",
  "items",
  "horses",
  "transactions",
  "custom-fields",
  "invoices",
  "invoiceable-transactions",
  "inventory",
  "organization",
  "members",
  "invitations",
  "me",
] as const;

const SEGMENT = /^[A-Za-z0-9][A-Za-z0-9_-]*$/;

/**
 * `/api/...` path for the catch-all segments, or null if anything is off. Segments may
 * contain only letters, digits, `_` and `-`, so `..`, `.`, slashes, backslashes, percent
 * escapes and empty segments can never reach the backend, and the first segment must be a
 * known API area.
 */
export function apiPathFromSegments(segments: string[] | undefined): string | null {
  if (!segments || segments.length === 0 || segments.length > 6) return null;
  if (!segments.every((segment) => SEGMENT.test(segment))) return null;
  if (!(ALLOWED_API_AREAS as readonly string[]).includes(segments[0])) return null;
  return `/api/${segments.join("/")}`;
}

export interface BackendIdentity {
  /**
   * Who is calling, as the server holds it (see `lib/auth/credential`). Null only for the few operations that
   * happen BEFORE a session exists (login, setup-link redemption).
   */
  credential: Credential | null;
  /** The organization the request is scoped to (X-Organization-Id), if any. */
  orgId?: string;
}

/**
 * The version a change is based on (optimistic concurrency, see the backend's
 * app/modules/sales/versioning.py), as it may travel in an If-Match header: a quoted or bare
 * integer. Returns the normalized quoted form, null if there is none, or "invalid". It is the
 * ONLY client-supplied header the BFF forwards; it carries a number and no authority.
 */
export function parseIfMatch(value: string | null | undefined): string | null | "invalid" {
  if (value === null || value === undefined) return null;
  const found = /^"?(\d{1,9})"?$/.exec(value.trim());
  return found ? `"${found[1]}"` : "invalid";
}

export interface HeaderOptions {
  json?: boolean;
  ifMatch?: string;
  accept?: string;
  /** A CSRF token the BFF has ALREADY validated against the browser's cookie (session mode, mutations only). */
  csrf?: string;
  /** The client address the BFF itself established (login and setup only); see `clientAddress`. */
  clientAddress?: string;
  /** A client-generated retry key, already validated by `isRequestKey` (organization creation only). */
  idempotencyKey?: string;
  /** The BFF-generated correlation id (never one the browser sent). */
  requestId?: string;
}

/** The shape of an `Idempotency-Key`: 32 random bytes, base64url without padding (43 characters). */
export function isRequestKey(value: string | null | undefined): value is string {
  return typeof value === "string" && /^[A-Za-z0-9_-]{43}$/.test(value);
}

/**
 * Headers for a backend request, built from scratch: nothing the client sent is copied. The only values are
 * the BFF's own (the internal secret and the request id), the credential (as `Authorization: Bearer` or, in
 * development, `X-Dev-User-Email`), the organization taken from the URL, and the few validated extras above.
 */
export function buildBackendHeaders(identity: BackendIdentity, options: HeaderOptions = {}): Headers {
  const headers = new Headers({ accept: options.accept ?? "application/json" });
  const secret = bffSecret();
  if (secret !== null) headers.set(BFF_SECRET_HEADER, secret);
  if (options.requestId) headers.set(REQUEST_ID_HEADER, options.requestId);
  const { credential } = identity;
  if (credential?.kind === "dev") headers.set("x-dev-user-email", credential.email);
  if (credential?.kind === "session") headers.set("authorization", `Bearer ${credential.token}`);
  if (identity.orgId) headers.set("x-organization-id", identity.orgId);
  if (options.json) headers.set("content-type", "application/json");
  if (options.ifMatch) headers.set("if-match", options.ifMatch);
  if (options.csrf) headers.set("x-csrf-token", options.csrf);
  if (options.clientAddress) headers.set("x-client-ip", options.clientAddress);
  if (options.idempotencyKey) headers.set("idempotency-key", options.idempotencyKey);
  return headers;
}

export interface BackendRequest {
  method?: "GET" | "POST" | "PATCH" | "DELETE";
  /** Query string including the leading "?", or "". */
  search?: string;
  /** A JSON body as text. */
  body?: string;
  /** A normalized If-Match value (see parseIfMatch). */
  ifMatch?: string;
  /** The media type to ask for; JSON unless the BFF is fetching the one binary resource it passes through. */
  accept?: string;
  csrf?: string;
  clientAddress?: string;
  idempotencyKey?: string;
  /** How long the whole exchange may take, body included; the default suits an ordinary API call. */
  timeoutMs?: number;
}

/**
 * The ONE binary resource the BFF passes through: the frozen PDF of an invoice. Everything else it
 * relays is JSON text.
 */
// An invoice's PDF, a credit note's, a receipt's, the PDF of a payment reminder email (all served under the invoices area), or the PDF of a finalized journal entry.
const INVOICE_PDF_PATH = /^\/api\/invoices\/(?:(?:credit-notes\/|receipts\/)?[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\/emails\/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\/pdf$|^\/api\/horses\/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\/journal\/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\/pdf$/i;

export function isInvoicePdfPath(apiPath: string): boolean {
  return INVOICE_PDF_PATH.test(apiPath);
}

// A file kept with a horse: the upload (POST, a JSON body that carries the file as base64) and the file itself (GET, binary).
const HORSE_DOCUMENTS_PATH = /^\/api\/horses\/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\/documents$/i;
const HORSE_DOCUMENT_FILE_PATH = /^\/api\/horses\/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\/documents\/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\/file$/i;

/** A document is at most 10 MB; as base64 inside JSON that is about 13.4 MB, so this one path may carry a bigger body than the others. */
export const MAX_DOCUMENT_UPLOAD_BODY_BYTES = 14_200_000;

export function isHorseDocumentsPath(apiPath: string): boolean {
  return HORSE_DOCUMENTS_PATH.test(apiPath);
}

export function isHorseDocumentFilePath(apiPath: string): boolean {
  return HORSE_DOCUMENT_FILE_PATH.test(apiPath);
}

/** The one streamed download: the complete copy of the organization's data (POST). */
export function isOrganizationExportPath(apiPath: string): boolean {
  return apiPath === "/api/organization/export";
}

export async function backendFetch(
  identity: BackendIdentity,
  path: string,
  request: BackendRequest = {},
): Promise<Response> {
  if (!path.startsWith("/api/") || path.includes("..") || path.includes("//")) {
    throw new Error(`refusing to call a non-API path: ${path}`);
  }
  if (identity.orgId !== undefined && !isUuid(identity.orgId)) {
    throw new Error("refusing to call the backend with a malformed organization id");
  }
  const requestId = currentRequestId() ?? newRequestId();
  const method = request.method ?? "GET";
  const started = performance.now();
  const took = () => Math.round((performance.now() - started) * 10) / 10;
  try {
    const response = await fetch(`${backendUrl()}${path}${request.search ?? ""}`, {
      method,
      headers: buildBackendHeaders(identity, {
        json: request.body !== undefined,
        ifMatch: request.ifMatch,
        accept: request.accept,
        csrf: request.csrf,
        clientAddress: request.clientAddress,
        idempotencyKey: request.idempotencyKey,
        requestId,
      }),
      body: request.body,
      cache: "no-store",
      redirect: "manual",
      signal: AbortSignal.timeout(request.timeoutMs ?? TIMEOUT_MS),
    });
    logEvent(response.status >= 500 ? "error" : "info", "upstream", { request_id: requestId, method, path, status: response.status, duration_ms: took() });
    return response;
  } catch (error) {
    // The class only: a fetch failure's message can name the backend host.
    logEvent("error", "upstream", { request_id: requestId, method, path, status: 0, duration_ms: took(), error_type: errorType(error) });
    throw error;
  }
}

/** Is the backend ready (database reachable and at exactly its image's schema head)? Never throws; never says more than yes or no. */
export async function backendReady(): Promise<boolean> {
  const requestId = currentRequestId() ?? newRequestId();
  try {
    const response = await fetch(`${backendUrl()}/health/ready`, {
      method: "GET",
      headers: buildBackendHeaders({ credential: null }, { requestId }),
      cache: "no-store",
      redirect: "manual",
      signal: AbortSignal.timeout(READINESS_TIMEOUT_MS),
    });
    if (response.status !== 200) return false;
    const data = (await response.json().catch(() => undefined)) as { status?: unknown } | undefined;
    return data?.status === "ready";
  } catch (error) {
    logEvent("warn", "readiness_check_failed", { request_id: requestId, error_type: errorType(error) });
    return false;
  }
}
