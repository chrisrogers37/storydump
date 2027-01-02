import { NextRequest, NextResponse } from "next/server";
import { isChangeList } from "@/lib/owner-changes";
import { isOwnerId, OWNER_WEB } from "@/lib/owner-connections";
import { refuseCrossSite, requireSessionToken } from "@/lib/route-guards";
import { bodyBytes, refusal, relay } from "../relay";

export async function GET(request: NextRequest) {
  const refused = refuseCrossSite(request);
  if (refused) return refused;
  if (request.nextUrl.origin !== OWNER_WEB) return refusal(404);
  const token = await requireSessionToken();
  if (token instanceof NextResponse) return refusal(401, "unauthenticated");

  const { search, searchParams } = request.nextUrl;
  if (search.length > bodyBytes + 1) return refusal(413);
  const workspace = searchParams.get("workspace_id");
  const connection = searchParams.get("connection_ref");
  const change = searchParams.get("change_ref");
  if (searchParams.size !== (change === null ? 2 : 3) || !isOwnerId(workspace) || !isOwnerId(connection)
    || (change !== null && !isOwnerId(change))) return refusal(400, "invalid_request");

  const query = `workspace_id=${workspace}&connection_ref=${connection}` + (change ? "&change_ref=" + change : "");
  return relay(request, token, "/changes?" + query, data => isChangeList(data, change), undefined, workspace);
}
