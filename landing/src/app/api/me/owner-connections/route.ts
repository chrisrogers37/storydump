import { NextRequest, NextResponse } from "next/server";
import { isOwnerId, isOwnerPage, OWNER_ISSUER, OWNER_WEB } from "@/lib/owner-connections";
import { requireSessionToken } from "@/lib/route-guards";
import { bodyBytes, refusal, relay } from "./relay";

export async function GET(request: NextRequest) {
  const token = await requireSessionToken();
  if (token instanceof NextResponse) return refusal(401, "unauthenticated");

  const { search, searchParams } = request.nextUrl;
  if (search.length > bodyBytes + 1) return refusal(413);
  const workspace = searchParams.get("workspace_id");
  const cursor = searchParams.get("cursor");
  if (!isOwnerId(workspace) || (cursor !== null && !isOwnerId(cursor))
    || searchParams.size !== (cursor === null ? 1 : 2)) return refusal(400, "invalid_request");

  const query = `?workspace_id=${workspace}${cursor ? `&cursor=${cursor}` : ""}`;
  const hosted = request.nextUrl.origin === OWNER_WEB;
  return relay(request, token, query, data => isOwnerPage(data)
    && data.connections.every(row => row.resource.startsWith(OWNER_ISSUER + "/") === hosted), undefined, workspace);
}
