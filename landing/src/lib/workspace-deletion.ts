import type { WorkspaceConfig } from "./dashboard-payloads";
import { formatScheduleTime, knownTimeZone, scheduleInstant } from "./zoned-dates";

/**
 * When a workspace being deleted can last be restored, on its own clock:
 * "January 22 at 9:00 PM EST (UTC-05:00)". The server names an instant, 30
 * days after the delete to the second, so a day alone would promise hours it
 * does not give, and the UTC day is the next one for an evening in New York.
 * Null when the server named none.
 */
export function restoreDeadline({ restorable_until, tz }: Pick<WorkspaceConfig, "restorable_until" | "tz">): string | null {
  const at = scheduleInstant(restorable_until);
  return at && formatScheduleTime(at, knownTimeZone(tz) ?? "UTC", { month: "long", day: "numeric" });
}

/** "until " and `restoreDeadline`'s words; never a date invented here. */
export function restoreDeadlineCopy(deadline: string | null): string {
  return `until ${deadline ?? "the grace period ends"}`;
}
