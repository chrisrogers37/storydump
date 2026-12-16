import { NextRequest, NextResponse } from "next/server";
import { isUuid } from "@/lib/session";
import { passThrough, refuseCrossSite, requireWorkspace } from "@/lib/route-guards";
import { targetFetch } from "@/lib/target-api";

/**
 * DELETE /api/workspaces/[id]/bindings/[bindingId] — remove a Telegram group
 * from the workspace. The API REVOKES the binding rather than
 * deleting it: cards still queued for the group are dropped, cards already
 * posted stay in its history, and a fresh bind link brings it back. Admin
 * floor is the API's.
 */
export async function DELETE(
  request: NextRequest,
  context: { params: Promise<{ id: string; bindingId: string }> },
) {
  const refused = refuseCrossSite(request);
  if (refused) return refused;

  const guard = await requireWorkspace(context);
  if (guard instanceof NextResponse) return guard;
  const { token, id } = guard;
  const { bindingId } = await context.params;
  if (!isUuid(bindingId)) {
    return NextResponse.json({ error: "invalid_binding" }, { status: 400 });
  }
  const result = await targetFetch<{ binding_id?: string; state?: string }>(
    `/workspaces/${id}/bindings/${bindingId}`,
    token,
    { method: "DELETE" },
  );
  // targetFetch preserves the upstream 2xx status even if JSON parsing failed.
  if (!result.ok && result.status >= 300) return passThrough(result);
  if (!result.ok || result.data?.binding_id !== bindingId || result.data.state !== "revoked") {
    return NextResponse.json({ error: "malformed_response" }, { status: 502 });
  }
  return NextResponse.json({ bindingId: result.data.binding_id, state: result.data.state });
}
