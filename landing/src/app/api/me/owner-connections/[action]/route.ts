import { NextRequest, NextResponse } from "next/server";
import {
  exactFields, isOwnerCallback, isOwnerId, isOwnerOperationId, isOwnerReceipt,
  isOwnerRequest, isOwnerReview, isOwnerRevoke, isOwnerState, OWNER_ISSUER, OWNER_WEB,
} from "@/lib/owner-connections";
import { refuseCrossSite, requireSessionToken } from "@/lib/route-guards";
import { boundedObject, refusal, relay } from "../relay";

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
