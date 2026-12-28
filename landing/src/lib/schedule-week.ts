import { callBff } from "./bff";
import { addDays, parseDay, type UpcomingResponse } from "./calendar-month";
import { withPastPostsName } from "./past-posts-media";
import { isoWeekday } from "./repeat";
import { dateInZone, scheduleInstant } from "./zoned-dates";

/**
 * What is already coming up on one account in the week of a chosen time, for
 * the Schedule dialog (#157). It is the Calendar's own read, `GET …/upcoming`.
 * The Calendar draws every account on the workspace's days, and this keeps one
 * account's rows on that account's days, the clock the chosen time is typed on.
 */

/** A time on the week. A regular slot has no name: its Story is picked when the time comes. */
export type WeekEntry = { at: string; name?: string };

/** One day on the account's clock, each kind soonest first. */
export type WeekDay = {
  date: string;
  /** Stories a person planned, a series' next one included. */
  planned: WeekEntry[];
  /** A series' later occurrences. */
  repeats: WeekEntry[];
  /** When the posting schedule looks for a Story. */
  slots: WeekEntry[];
};

export type ScheduleWeek = {
  /** The week's days from today on, so none once it has passed, and only what is not yet due. */
  days: WeekDay[];
  /** Whether it holds today. */
  current: boolean;
  /** Whether the read stopped at a limit, so a day may hold more than it lists. */
  partial: boolean;
};

/** The Monday of a typed time's week, as the Calendar starts one, or null until there is a date. */
export function weekOf(localAt: string): string | null {
  const date = parseDay(localAt.slice(0, 10));
  return date && addDays(date, 1 - isoWeekday(date));
}

/**
 * The workspace days to ask for. Two zones can be 26 hours apart, so a week on
 * the account's clock can reach two workspace days past either end.
 */
export function upcomingRange(from: string): { from: string; to: string } {
  return { from: addDays(from, -2), to: addDays(from, 9) };
}

/** One account's week from the read, or null for an answer that is not whole: never an empty week. */
export function readScheduleWeek(
  upcoming: UpcomingResponse,
  { accountId, from, tz, now }: { accountId: string; from: string; tz: string; now: Date },
): ScheduleWeek | null {
  const today = dateInZone(now, tz);
  const days = Array.from({ length: 7 }, (_, n) => addDays(from, n))
    .filter((date) => date >= today)
    .map((date): WeekDay => ({ date, planned: [], repeats: [], slots: [] }));
  for (const [kind, rows] of [
    ["planned", upcoming?.planned], ["repeats", upcoming?.repeating], ["slots", upcoming?.predicted],
  ] as const) {
    if (!Array.isArray(rows)) return null;
    for (const row of rows) {
      const at = scheduleInstant(row?.schedule_slot_at);
      if (!at) return null;
      if (row.ig_account_id !== accountId || at <= now) continue;
      const date = dateInZone(at, tz);
      days.find((day) => day.date === date)?.[kind].push({
        at: row.schedule_slot_at,
        ...("file_name" in row ? { name: withPastPostsName(row).file_name } : {}),
      });
    }
  }
  return {
    days,
    current: days[0]?.date === today,
    partial: upcoming.planned_truncated || upcoming.repeating_truncated || upcoming.predicted_truncated,
  };
}

/** This tier's route for one account's week. */
export function scheduleWeekHref(workspaceId: string, accountId: string, from: string, tz: string): string {
  const query = new URLSearchParams({ account: accountId, from, tz });
  return `/api/workspaces/${encodeURIComponent(workspaceId)}/library/schedule-week?${query}`;
}

/** The week, or null when it could not be read. */
export async function loadScheduleWeek(href: string, signal: AbortSignal): Promise<ScheduleWeek | null> {
  const read = await callBff(href, { signal, cache: "no-store" });
  return read.ok && Array.isArray(read.data.days) ? (read.data as ScheduleWeek) : null;
}

/** Only a fresh schedule receipt identifies a particular Story on the day. */
export type SavedStory = { accountId: string; storyId: string };

/**
 * Where a saved Story is on the Calendar, which reads every day in the
 * workspace's zone. `otherDay` is that day when the account's clock says another.
 */
export function calendarPlace(
  slot: { at: string; tz: string },
  workspaceTz: string | null,
  saved?: SavedStory,
): { href: string; otherDay: string | null } {
  const day = dateInZone(slot.at, workspaceTz ?? "UTC");
  const query = new URLSearchParams({ day });
  if (saved) {
    query.set("account", saved.accountId);
    query.set("story", saved.storyId);
  }
  return {
    href: `/dashboard/media/calendar?${query}`,
    otherDay: day === dateInZone(slot.at, slot.tz) ? null : day,
  };
}
