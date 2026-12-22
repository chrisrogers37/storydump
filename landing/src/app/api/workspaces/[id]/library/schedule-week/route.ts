import { NextRequest, NextResponse } from "next/server";
import { parseDay, type UpcomingResponse } from "@/lib/calendar-month";
import { requireWorkspace, passThrough } from "@/lib/route-guards";
import { readScheduleWeek, upcomingRange } from "@/lib/schedule-week";
import { isUuid } from "@/lib/session";
import { targetFetch } from "@/lib/target-api";
import { isSelectedWorkspace } from "@/lib/workspace-selection";
import { knownTimeZone } from "@/lib/zoned-dates";

const answer = (body: object, status = 200) =>
  NextResponse.json(body, { status, headers: { "Cache-Control": "private, no-store" } });
const invalid = () => answer({ error: "invalid_week" }, 400);
const unavailable = () => answer({ error: "schedule_week_unavailable" }, 502);

/** What is coming up on one account in one week, for the Schedule dialog. */
export async function GET(request: NextRequest, context: { params: Promise<{ id: string }> }) {
  const guard = await requireWorkspace(context);
  if (guard instanceof NextResponse) return guard;
  if (!isSelectedWorkspace(request.headers.get("cookie") ?? "", guard.id)) {
    return NextResponse.json({ error: "workspace_changed" }, { status: 409 });
  }
  const query = request.nextUrl.searchParams;
  const accountId = query.get("account");
  const from = parseDay(query.get("from"));
  if (!isUuid(accountId) || !from) return invalid();
  const range = new URLSearchParams(upcomingRange(from));
  const upcoming = await targetFetch<UpcomingResponse>(
    `/workspaces/${guard.id}/upcoming?${range}`, guard.token, { signal: AbortSignal.timeout(2000) },
  );
  if (!upcoming.ok) return upcoming.status >= 400 ? passThrough(upcoming) : unavailable();
  const tz = knownTimeZone(query.get("tz"));
  if (!tz) return invalid();
  const week = readScheduleWeek(upcoming.data, { accountId, from, tz, now: new Date() });
  return week ? answer(week) : unavailable();
}
