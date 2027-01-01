import { NextRequest, NextResponse } from "next/server";
import { isChange } from "@/lib/owner-changes";
import { exactFields, isOwnerId, OWNER_WEB } from "@/lib/owner-connections";
import { refuseCrossSite, requireSessionToken } from "@/lib/route-guards";
import { isStoryReference } from "@/lib/story-review";
import { boundedObject, refusal, relay } from "../../relay";

export async function POST(request: NextRequest) {
  const refused = refuseCrossSite(request);
  if (refused) return refused;
  if (request.nextUrl.origin !== OWNER_WEB) return refusal(404);
  const token = await requireSessionToken();
  if (token instanceof NextResponse) return refusal(401, "unauthenticated");

  const body = await boundedObject(request);
  if (body instanceof NextResponse) return body;
  const { workspace_id, connection_ref, change_ref, decision } = body;
  const withImage = Object.hasOwn(body, "review_code");
  if (!exactFields(body, "workspace_id", "connection_ref", "change_ref", "decision", ...(withImage ? ["review_code"] : []))
    || (withImage && (decision !== "apply" || !isStoryReference(body.review_code)))
    || !isOwnerId(workspace_id) || !isOwnerId(connection_ref) || !isOwnerId(change_ref)
    || (decision !== "apply" && decision !== "decline")) return refusal(400, "invalid_request");

  return relay(request, token, "/changes/decision", data => isChange(data)
    && data.change_ref === change_ref && data.state !== "pending"
    && (decision !== "apply" || withImage === (data.operation === "preview_publish")), body, workspace_id);
}
