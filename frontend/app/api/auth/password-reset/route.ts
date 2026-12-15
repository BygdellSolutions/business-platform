import type { NextRequest } from "next/server";

import { callAuthEndpoint, json, preAuthProblem, problem, readJsonObject, retryAfter, sessionModeOnly } from "@/lib/auth/handlers";
import { instrument } from "@/lib/observability";

/** "Forgot password?": ask FastAPI to email a reset link. It answers the same whether or not the address has an account. */
export const POST = instrument(async function POST(request: NextRequest) {
  const refused = sessionModeOnly() ?? preAuthProblem(request);
  if (refused) return refused;

  const body = await readJsonObject(request);
  if (body === null || typeof body.email !== "string" || body.email.length > 320) return problem(400, "invalid_request", "This request could not be understood.");

  const unavailable = () => problem(502, "unavailable", "Password recovery is unavailable right now.");
  let upstream: Response;
  try {
    upstream = await callAuthEndpoint(request, "/api/auth/password-reset", { email: body.email });
  } catch {
    return unavailable();
  }
  if (upstream.status === 202) return json({ ok: true }, 202);
  if (upstream.status === 429) return problem(429, "throttled", "Too many attempts. Try again later.", retryAfter(upstream));
  return unavailable();
});
