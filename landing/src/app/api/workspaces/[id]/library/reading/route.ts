import { NextRequest, NextResponse } from "next/server";
import type { LibraryOptions } from "@/lib/dashboard-payloads";
import { sourceProgress } from "@/lib/overview-reading";
import { requireWorkspace, passThrough } from "@/lib/route-guards";
import { targetFetch } from "@/lib/target-api";
import { isSelectedWorkspace } from "@/lib/workspace-selection";

const answer = (body: object, status = 200) =>
  NextResponse.json(body, { status, headers: { "Cache-Control": "private, no-store" } });

/**
 * How far the past posts of the selected workspace are indexed, for an Overview
 * that updates itself. The id in the address is only compared with the selection:
 * a page left open on another workspace is told so.
 */
export async function GET(request: NextRequest, context: { params: Promise<{ id: string }> }) {
  const guard = await requireWorkspace(context);
  if (guard instanceof NextResponse) return guard;
  if (!isSelectedWorkspace(request.headers.get("cookie") ?? "", guard.id)) {
    return answer({ error: "workspace_changed" }, 409);
  }
  const options = await targetFetch<LibraryOptions>(
    `/workspaces/${guard.id}/library/options`, guard.token, { signal: AbortSignal.timeout(2000) },
  );
  if (!options.ok && options.status >= 400) return passThrough(options);
  const sources = options.ok ? sourceProgress(options.data) : null;
  return sources ? answer({ sources }) : answer({ error: "reading_unavailable" }, 502);
}
