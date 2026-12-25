import type { LibraryItem } from "./dashboard-payloads";
import { dateInZone, formatCalendarDate } from "./zoned-dates";

/** The day an item may run again, `YYYY-MM-DD` in the workspace's zone, where a person has set one. */
export function notBeforeDay(item: Pick<LibraryItem, "marks">, tz: string): string | null {
  const until = item.marks?.find(({ kind }) => kind === "seasonal")?.until;
  return until ? dateInZone(until, tz) : null;
}

/** A day as the page names it: Dec 1, and with its year where that isn't this one. */
export function dayLabel(day: string): string {
  const thisYear = day.startsWith(`${new Date().getUTCFullYear()}-`);
  return formatCalendarDate(day, { month: "short", day: "numeric", ...(thisYear ? {} : { year: "numeric" }) });
}
