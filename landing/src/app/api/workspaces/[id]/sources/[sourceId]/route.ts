import { NextRequest, NextResponse } from "next/server";
import { isUuid } from "@/lib/session";
import { passThrough, readJsonBody, refuseCrossSite, requireWorkspace } from "@/lib/route-guards";
import { targetFetch } from "@/lib/target-api";

/**
 * DELETE /api/workspaces/[id]/sources/[sourceId] — remove a folder from the
 * sync. The API PAUSES the source rather than deleting it (the media and
 * its history stay; picking the folder again revives it).
 */
export async function DELETE(
  request: NextRequest,
  context: { params: Promise<{ id: string; sourceId: string }> },
) {
  const refused = refuseCrossSite(request);
  if (refused) return refused;

  const guard = await requireWorkspace(context);
  if (guard instanceof NextResponse) return guard;
  const { token, id } = guard;
  const { sourceId } = await context.params;
  if (!isUuid(sourceId)) {
    return NextResponse.json({ error: "invalid_source" }, { status: 400 });
  }
  const parsed=request.headers.get("content-type")?.startsWith("application/json") ? await readJsonBody(request) : {raw:{}};
  if(parsed instanceof NextResponse)return parsed;
  const result = await targetFetch<{ source_id?: string; state?: string }>(
    `/workspaces/${id}/sources/${sourceId}`,
    token,
    { method: "DELETE",body:JSON.stringify(parsed.raw),resourceMetadata:true },
  );
  if (!result.ok) return passThrough(result);
  const state = result.data?.state;
  if (result.data?.source_id !== sourceId || (state !== "paused" && state !== "removed")) {
    return NextResponse.json({ error: "malformed_response" }, { status: 502 });
  }
  return NextResponse.json({ ...result.data, sourceId });
}
