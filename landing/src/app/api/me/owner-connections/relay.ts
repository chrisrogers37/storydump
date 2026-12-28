import { NextRequest, NextResponse } from "next/server";
import { privateHeaders } from "@/lib/browser-auth";
import { isOwnerId } from "@/lib/owner-connections";
import { resolveSessionToken } from "@/lib/session";
import { targetFetch } from "@/lib/target-api";

export const bodyBytes = 8192;

export function refusal(status: number, error = `http_${status}`) {
  return NextResponse.json({ error }, { status, headers: privateHeaders });
}

export async function relay(
  request: NextRequest,
  token: string,
  suffix: string,
  accepts: (data: unknown) => boolean,
  body?: Record<string, unknown>,
) {
  // A tab left open across a change of person must not stop the new person's
  // connections. Check exactly the session we forward. The API still checks
  // the session, membership and selection independently on every operation.
  const actor = request.headers.get("X-Owner-Actor");
  if (!isOwnerId(actor) || request.headers.has("authorization")) return refusal(401, "unauthenticated");
  try {
    if ((await resolveSessionToken(token))?.userId !== actor) return refusal(401, "unauthenticated");
    const result = await targetFetch(`/me/owner-connections${suffix}`, token, {
      expectedStatus: 200,
      signal: AbortSignal.timeout(10_000),
      ...(body && { method: "POST", body: JSON.stringify(body) }),
    });
    if (!result.ok) {
      // A redirect or parse error can carry an upstream 3xx or 2xx status.
      if (result.status === 401) return refusal(401, "unauthenticated");
      return result.status >= 400 ? refusal(result.status) : refusal(502, "malformed_response");
    }
    if (!accepts(result.data)) return refusal(502, "malformed_response");
    return NextResponse.json(result.data, { headers: privateHeaders });
  } catch {
    return refusal(503, "unavailable");
  }
}
