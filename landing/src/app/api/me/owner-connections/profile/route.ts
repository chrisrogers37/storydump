import { NextRequest, NextResponse } from "next/server";
import { isHostedProfile, isOwnerId, OWNER_WEB } from "@/lib/owner-connections";
import { refuseCrossSite, requireSessionToken } from "@/lib/route-guards";
import { refusal, relay } from "../relay";

/** The account fallback deliberately omits the selection, even with a stale cookie. */
export async function GET(request: NextRequest) {
  const refused = refuseCrossSite(request);
  if (refused) return refused;
  if (request.nextUrl.origin !== OWNER_WEB) return refusal(404);
  const token = await requireSessionToken();
  if (token instanceof NextResponse) return refusal(401, "unauthenticated");
  const workspace = request.headers.get("X-Owner-Workspace");
  if (request.nextUrl.search || (workspace !== null && !isOwnerId(workspace))) return refusal(400);
  const suffix = workspace ? "/profile?workspace_id=" + workspace : "/profile";
  return relay(request, token, suffix, data => isHostedProfile(data)
    && (workspace !== null || data.clients.length === 0), undefined, workspace);
}
