import { NextRequest, NextResponse } from "next/server";
import { privateHeaders } from "@/lib/browser-auth";
import { isOwnerId, isSyntheticIssuer, OWNER_ISSUER, OWNER_WEB } from "@/lib/owner-connections";
import { resolveSessionToken } from "@/lib/session";
import { targetFetch, TARGET_API_URL } from "@/lib/target-api";
import { isSelectedWorkspace } from "@/lib/workspace-selection";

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
  workspace: string | null = null,
) {
  // Both ends are pinned. Local fixtures remain confined to their own origins.
  const web = request.nextUrl.origin;
  const origin = request.headers.get("origin");
  if (origin !== null && origin !== web) return refusal(403);
  if (web === OWNER_WEB) {
    if (TARGET_API_URL !== OWNER_ISSUER && TARGET_API_URL !== OWNER_ISSUER + "/") return refusal(503);
    if (body && origin !== web) return refusal(403);
    if (workspace && !isSelectedWorkspace(request.headers.get("cookie") ?? "", workspace)) return refusal(403);
  } else {
    const fixture = (url: string) => isSyntheticIssuer(url) || /^http:\/\/(?:localhost|127\.0\.0\.1)(?::\d+)?$/.test(url);
    if (!fixture(web) || !fixture(TARGET_API_URL)) return refusal(403);
  }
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
