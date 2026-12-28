import { NextRequest, NextResponse } from "next/server";
import {
  exactFields, isOwnerCallback, isOwnerId, isOwnerOperationId, isOwnerReceipt,
  isOwnerRequest, isOwnerReview, isOwnerRevoke, isOwnerState, OWNER_ISSUER, OWNER_WEB,
} from "@/lib/owner-connections";
import { readJsonObject, refuseCrossSite, requireSessionToken } from "@/lib/route-guards";
import { bodyBytes, refusal, relay } from "../relay";

// Limit actual streamed bytes before parsing, even without Content-Length.
async function boundedObject(request: NextRequest) {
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

export async function POST(request: NextRequest, context: { params: Promise<{ action: string }> }) {
  const refused = refuseCrossSite(request);
  if (refused) return refused;

  const token = await requireSessionToken();
  if (token instanceof NextResponse) return refusal(401, "unauthenticated");
  const { action } = await context.params;
  const body = await boundedObject(request);
  if (body instanceof NextResponse) return body;

  const { workspace_id, connection_ref, request: setup, decision, state, operation_id } = body;
  const hosted = request.nextUrl.origin === OWNER_WEB;
  switch (action) {
    case "review":
      if (exactFields(body, "workspace_id", "request") && isOwnerId(workspace_id) && isOwnerRequest(setup)
        && setup.resource.startsWith(OWNER_ISSUER + "/") === hosted) {
        return relay(request, token, "/review", data => isOwnerReview(data, setup), body, workspace_id);
      }
      break;
    case "decision":
      if (exactFields(body, "workspace_id", "connection_ref", "decision", "state")
        && isOwnerId(workspace_id) && isOwnerId(connection_ref) && isOwnerState(state)
        && (decision === "allow" || decision === "deny")) {
        return relay(request, token, "/decision", data => isOwnerCallback(data, state, decision, undefined, hosted), body, workspace_id);
      }
      break;
    case "revoke":
      if (exactFields(body, "workspace_id", "connection_ref") && isOwnerId(workspace_id) && isOwnerId(connection_ref)) {
        return relay(request, token, "/revoke", isOwnerRevoke, body, workspace_id);
      }
      break;
    case "stop":
    case "stop-status":
      if (exactFields(body, "operation_id") && isOwnerOperationId(operation_id)) {
        return relay(request, token, action === "stop" ? "/stop" : "/stop-status",
          data => isOwnerReceipt(data, operation_id), body);
      }
      break;
    default: return refusal(404);
  }
  return refusal(400, "invalid_request");
}
