import type { WorkspaceConfig } from "./dashboard-payloads";
import { destinationName } from "./destination";
import type { Destination } from "./types";
import { knownTimeZone } from "./zoned-dates";

/**
 * The posting schedule, said in words the card can show.
 *
 * `slotLabels` mirrors `fn_next_slot` (`04_functions.sql`): a window of `end - start`
 * hours (24 when they are equal) split into `postsPerDay` equal parts, the
 * first slot at the window start. The card shows these so "3 posts between
 * 10 AM and 10 PM" reads as "10 AM, 2 PM, 6 PM", and so a workspace running
 * on UTC sees, in its own hours, why a slot passed when nothing arrived.
 */
/**
 * The posting window in hours, as `fn_next_slot` (`04_functions.sql`) reads it: `end - start`,
 * wrapping through midnight, and 24 when the two are equal.
 *
 * Not exported: `slotLabels` and `postingIntervalMinutes` are the two things
 * that answer with it, and the Calendar asks the second of those. It exists
 * as its own function so those two cannot disagree: a bare
 * `end - start` guarded on `> 0` drops both shapes this handles — a wrap gives
 * a negative, an equal pair gives zero — and the card would read "interval
 * not set" for them. Many workspaces run 14 → 2, the columns' default, so that
 * is what they would see on the one page whose job is to say when posts go
 * out. A new one starts on 10 → 22.
 */
function windowHours(
  startHour: number | null,
  endHour: number | null,
): number | null {
  if (startHour === null || endHour === null) return null;
  return endHour === startHour ? 24 : (((endHour - startHour) % 24) + 24) % 24;
}

/**
 * The gap between consecutive slots, in minutes — the Calendar's "Posting
 * Rate". Null where the schedule has no answer, which is not the same as zero.
 */
export function postingIntervalMinutes(
  startHour: number | null,
  endHour: number | null,
  postsPerDay: number | null,
): number | null {
  const hours = windowHours(startHour, endHour);
  if (hours === null || !postsPerDay || postsPerDay < 1) return null;
  return Math.round((hours * 60) / postsPerDay);
}

export function slotLabels(
  startHour: number | null,
  endHour: number | null,
  postsPerDay: number | null,
): string[] {
  if (startHour === null || endHour === null || !postsPerDay || postsPerDay < 1)
    return [];
  const hours = windowHours(startHour, endHour)!;
  const labels: string[] = [];
  for (let k = 0; k < postsPerDay; k += 1) {
    const minutes = Math.round(
      (startHour * 60 + (k * hours * 60) / postsPerDay) % (24 * 60),
    );
    labels.push(formatMinutes(minutes));
  }
  return labels;
}

function formatMinutes(minutesOfDay: number): string {
  const h24 = Math.floor(minutesOfDay / 60);
  const m = minutesOfDay % 60;
  const h12 = h24 % 12 === 0 ? 12 : h24 % 12;
  const suffix = h24 < 12 ? "AM" : "PM";
  return `${h12}:${String(m).padStart(2, "0")} ${suffix}`;
}

const FALLBACK_ZONES = [
  "UTC",
  "America/New_York",
  "America/Chicago",
  "America/Denver",
  "America/Los_Angeles",
  "America/Phoenix",
  "America/Anchorage",
  "Pacific/Honolulu",
  "America/Toronto",
  "America/Vancouver",
  "America/Mexico_City",
  "America/Sao_Paulo",
  "Europe/London",
  "Europe/Paris",
  "Europe/Berlin",
  "Europe/Madrid",
  "Asia/Dubai",
  "Asia/Kolkata",
  "Asia/Singapore",
  "Asia/Tokyo",
  "Australia/Sydney",
];

/**
 * The IANA zones a person can pick from: the browser's full list where it
 * has one (`Intl.supportedValuesOf`), else a short one — plus UTC and the
 * saved value, so a stored zone the list lacks still shows as what it is.
 */
export function timeZoneOptions(current: string | null): string[] {
  let known: string[] = FALLBACK_ZONES;
  try {
    const intl = Intl as unknown as {
      supportedValuesOf?: (key: string) => string[];
    };
    const fromBrowser = intl.supportedValuesOf?.("timeZone");
    if (Array.isArray(fromBrowser) && fromBrowser.length > 0)
      known = fromBrowser;
  } catch {
    // An older runtime: the short list stands.
  }
  const all = new Set<string>(known);
  all.add("UTC");
  if (current) all.add(current);
  return [...all].sort();
}

export const PAUSED_CHECKS_COPY = "This workspace is paused. New scheduled checks are on hold.";

type WorkspaceSchedule = Pick<WorkspaceConfig, "posts_per_day" | "posting_hours_start" | "posting_hours_end" | "tz">;

export function accountScheduleZone(account: Destination, config: Pick<WorkspaceConfig, "tz">) {
  return knownTimeZone(account.tz === null ? config.tz : account.tz);
}

/** Read the configured cadence without projecting a slot or copying the clock. */
export function accountScheduleSummary(account: Destination, config: WorkspaceSchedule) {
  function number(key: "posts_per_day" | "posting_hours_start" | "posting_hours_end", min: number, max: number) {
    const value = account[key] === null ? config[key] : account[key];
    return typeof value === "number" && Number.isInteger(value) && value >= min && value <= max
      ? value : null;
  }
  const frequency = number("posts_per_day", 1, 50);
  const start = number("posting_hours_start", 0, 23);
  const end = number("posting_hours_end", 0, 23);
  const zone = accountScheduleZone(account, config);
  const parts: string[] = [];
  if (frequency !== null) parts.push(`${frequency} ${frequency === 1 ? "check" : "checks"} per day`);
  const hour = (value: number) => formatMinutes(value * 60);
  if (start !== null && end !== null) {
    parts.push(start === end ? `24-hour window starting at ${hour(start)}` :
      `${hour(start)}–${hour(end)}${end < start ? " next day" : ""}`);
  } else if (start !== null) {
    parts.push(`window starts at ${hour(start)}`);
  } else if (end !== null) {
    parts.push(`window ends at ${hour(end)}`);
  }
  if (zone) parts.push(zone);
  else if (start !== null || end !== null) parts.push("time zone unconfirmed");

  if (!parts.length) return null;
  const hasOverride = (typeof account.posts_per_day === "number" && frequency !== null) ||
    (typeof account.posting_hours_start === "number" && start !== null) ||
    (typeof account.posting_hours_end === "number" && end !== null) ||
    (typeof account.tz === "string" && zone !== null);
  const label = account.handle?.trim() ? `@${account.handle.trim().replace(/^@+/, "")}` : destinationName(account);
  return { label, hasOverride, details: parts.join(" · ") };
}
