import { NextRequest, NextResponse } from "next/server";
import { requireWorkspace, passThrough } from "@/lib/route-guards";
import { isSelectedWorkspace } from "@/lib/workspace-selection";
import { readScheduleTargets } from "@/lib/library-schedule";
import { targetFetch } from "@/lib/target-api";
import type { AccountsResponse, WorkspaceConfig } from "@/lib/dashboard-payloads";

export async function GET(request: NextRequest, context: { params: Promise<{ id: string }> }) {
  const guard = await requireWorkspace(context);
  if (guard instanceof NextResponse) return guard;
  if (!isSelectedWorkspace(request.headers.get("cookie") ?? "", guard.id)) {
    return NextResponse.json({ error: "workspace_changed" }, { status: 409 });
  }
  const signal = AbortSignal.timeout(2000);
  const root = `/workspaces/${guard.id}`;
  const [accounts, config] = await Promise.all([
    targetFetch<AccountsResponse>(`${root}/accounts`, guard.token, { signal }),
    targetFetch<WorkspaceConfig>(root, guard.token, { signal }),
  ]);
  for (const result of [accounts, config]) {
    if (!result.ok && result.status >= 400) return passThrough(result);
  }
  const targets = accounts.ok && config.ok && config.data?.id === guard.id
    ? readScheduleTargets({ accounts: accounts.data?.accounts, workspaceTz: config.data?.tz })
    : null;
  return NextResponse.json(
    targets ?? { error: "schedule_context_unavailable" },
    { status: targets ? 200 : 502, headers: { "Cache-Control": "private, no-store" } },
  );
}
