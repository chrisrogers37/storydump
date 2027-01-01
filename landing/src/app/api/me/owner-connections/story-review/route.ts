import { NextRequest, NextResponse } from "next/server";
import { exactFields, isOwnerId, OWNER_WEB } from "@/lib/owner-connections";
import { refuseCrossSite, requireSessionToken } from "@/lib/route-guards";
import { isStoryReference, isStoryReview } from "@/lib/story-review";
import { boundedObject, refusal, relay } from "../relay";

export async function POST(request: NextRequest) {
  const refused = refuseCrossSite(request);
  if (refused) return refused;
  if (request.nextUrl.origin !== OWNER_WEB) return refusal(404);
  const token = await requireSessionToken();
  if (token instanceof NextResponse) return refusal(401, "unauthenticated");

  const body = await boundedObject(request);
  if (body instanceof NextResponse) return body;
  const { workspace_id, review_ref } = body;
  if (!exactFields(body, "workspace_id", "review_ref") || !isOwnerId(workspace_id)
    || !isStoryReference(review_ref)) return refusal(400, "invalid_request");

  return relay(request, token, "/story-review", data => isStoryReview(data, review_ref), body, workspace_id);
}
