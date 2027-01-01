import { NextRequest, NextResponse } from "next/server";
import { privateHeaders } from "@/lib/browser-auth";
import { isOwnerId, isSyntheticIssuer, OWNER_ISSUER, OWNER_WEB } from "@/lib/owner-connections";
import { readJsonObject } from "@/lib/route-guards";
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
  maxResultBytes?: number,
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
      ...(maxResultBytes && { maxResultBytes }),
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

// Limit actual streamed bytes before parsing, even without Content-Length.
export async function boundedObject(request: NextRequest) {
  const invalid = () => refusal(400, "malformed_body");
  const type = request.headers.get("content-type") ?? "";
  if (!request.body || request.nextUrl.search || request.headers.has("content-encoding")
    || !/^application\/json(?:\s*;\s*charset=(?:utf-8|"utf-8"))?$/i.test(type)) return invalid();
  if (Number(request.headers.get("content-length")) > bodyBytes) return refusal(413);
  const reader = request.body.getReader();
  const bytes = new Uint8Array(bodyBytes);
  let length = 0;
  const deadline = AbortSignal.timeout(3000);
  const cancel = () => { void reader.cancel().catch(() => {}); };
  deadline.addEventListener("abort", cancel);
  try {
    while (true) {
      const { value, done } = await reader.read();
      if (deadline.aborted) return refusal(408);
      if (done) break;
      if (length + value.length > bodyBytes) {
        cancel();
        return refusal(413);
      }
      bytes.set(value, length);
      length += value.length;
    }
    const raw = new TextDecoder("utf-8", { fatal: true }).decode(bytes.subarray(0, length));
    const parsed = await readJsonObject(new NextRequest(request.url, {
      method: "POST", headers: { "content-type": type }, body: raw,
    }));
    // Accept the dashboard's postJson encoding only. Re-serialization must
    // never silently drop a duplicate field before the issuer sees the body.
    return parsed instanceof NextResponse || JSON.stringify(parsed) !== raw ? invalid() : parsed;
  } catch {
    return invalid();
  } finally {
    deadline.removeEventListener("abort", cancel);
    reader.releaseLock();
  }
}
