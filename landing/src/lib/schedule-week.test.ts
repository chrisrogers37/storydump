import { describe, expect, it } from "vitest";
import type { UpcomingResponse } from "./calendar-month";
import { calendarPlace, readScheduleWeek, scheduleWeekHref, upcomingRange, weekOf } from "./schedule-week";
import { dateInZone } from "./zoned-dates";

const A = "11111111-1111-4111-8111-111111111111";
const B = "22222222-2222-4222-8222-222222222222";
const NEW_YORK = "America/New_York";

/** A row of any of the read's lists: only what the week reads. */
const row = (schedule_slot_at: string, file_name?: string, ig_account_id = A) => ({
  schedule_slot_at, ig_account_id, ...(file_name ? { file_name } : {}),
});

function read(
  lists: Record<string, unknown>,
  { from = "2027-01-04", tz = NEW_YORK, now = "2026-12-22T12:00:00Z" } = {},
) {
  const upcoming = {
    planned: [], repeating: [], predicted: [],
    planned_truncated: false, repeating_truncated: false, predicted_truncated: false, ...lists,
  } as unknown as UpcomingResponse;
  return readScheduleWeek(upcoming, { accountId: A, from, tz, now: new Date(now) });
}

/** What each day lists, by kind. An empty kind and an empty day are left out. */
function filled(week: ReturnType<typeof read>) {
  return Object.fromEntries(week!.days.flatMap(({ date, ...kinds }) => {
    const listed = Object.entries(kinds).filter(([, entries]) => entries.length > 0)
      .map(([kind, entries]) => [kind, entries.map(({ at, name }) => name ?? at)]);
    return listed.length > 0 ? [[date, Object.fromEntries(listed)]] : [];
  }));
}

describe("weekOf", () => {
  it.each([
    ["a Monday", "2027-01-04T09:00", "2027-01-04"],
    ["a Sunday, the week's last day", "2027-01-10T23:59", "2027-01-04"],
    ["a week that starts the year before", "2027-01-01T09:00", "2026-12-28"],
    ["no time yet", "", null],
    ["a year still being typed", "0202-01-04T09:00", null],
  ])("reads %s", (_, localAt, monday) => {
    expect(weekOf(localAt)).toBe(monday);
  });
});

describe("readScheduleWeek", () => {
  it("keeps planned Stories, repeats and regular slots apart on their days", () => {
    // The series' next Story is planned. Its later occurrences are repeats.
    const week = read({
      planned: [row("2027-01-04T14:00:00+00:00", "menu.jpg"), row("2027-01-07T19:30:00+00:00", "harbor.jpg")],
      repeating: [row("2027-01-07T14:00:00+00:00", "menu.jpg"), row("2027-01-08T14:00:00+00:00", "menu.jpg")],
      predicted: [row("2027-01-07T14:00:00+00:00"), row("2027-01-07T22:00:00+00:00")],
    });
    expect(filled(week)).toEqual({
      "2027-01-04": { planned: ["menu.jpg"] },
      "2027-01-07": {
        planned: ["harbor.jpg"],
        repeats: ["menu.jpg"],
        slots: ["2027-01-07T14:00:00+00:00", "2027-01-07T22:00:00+00:00"],
      },
      "2027-01-08": { repeats: ["menu.jpg"] },
    });
    expect(week).toMatchObject({ current: false, partial: false });
    expect(week!.days.map(({ date }) => date)).toEqual([
      "2027-01-04", "2027-01-05", "2027-01-06", "2027-01-07", "2027-01-08", "2027-01-09", "2027-01-10",
    ]);
  });

  it.each([
    // Sunday, Mar 14 is an hour short, so its last half hour comes at 03:30 UTC and not 04:30.
    ["forward", "2027-03-08", "2027-03-14", "2027-03-15T03:30:00+00:00", "2027-03-15T04:30:00+00:00"],
    // Sunday, Nov 7 is an hour long, so its last half hour comes at 04:30 UTC and not 03:30.
    ["back", "2027-11-01", "2027-11-07", "2027-11-08T04:30:00+00:00", "2027-11-08T05:30:00+00:00"],
  ])("ends the week with its Sunday when the clocks go %s", (_, from, sunday, last, next) => {
    const week = read({ planned: [row(last, "last.jpg"), row(next, "next week.jpg")] }, { from });
    expect(filled(week)).toEqual({ [sunday]: { planned: ["last.jpg"] } });
  });

  it("holds only the chosen account's, from every list", () => {
    const at = "2027-01-05T15:00:00+00:00";
    const week = read({
      planned: [row(at, "theirs.jpg", B), row(at, "ours.jpg")],
      repeating: [row(at, "theirs.jpg", B), row(at, "ours again.jpg")],
      predicted: [row(at, undefined, B), row("2027-01-05T16:00:00+00:00")],
    });
    expect(filled(week)).toEqual({
      "2027-01-05": { planned: ["ours.jpg"], repeats: ["ours again.jpg"], slots: ["2027-01-05T16:00:00+00:00"] },
    });
  });

  it("reads each day on the account's clock, whatever day the read placed it on", () => {
    // 15:30 UTC on Sunday is half past midnight on Monday in Tokyo, and Sunday morning in New York.
    const at = "2027-01-03T15:30:00+00:00";
    const placed = { ...row(at, "early.jpg"), day: "2027-01-03", tz: "Asia/Tokyo" };
    expect(filled(read({ planned: [placed] }, { tz: "Asia/Tokyo" }))).toEqual({ "2027-01-04": { planned: ["early.jpg"] } });
    expect(filled(read({ planned: [placed] }))).toEqual({});
  });

  it("starts a week under way today, on the account's clock", () => {
    // 5 AM on Wednesday in Tokyo. A Story due an hour ago can still be waiting for the worker.
    const week = read({ planned: [
      row("2027-01-05T01:00:00+00:00", "yesterday.jpg"), row("2027-01-05T19:00:00+00:00", "due.jpg"), row("2027-01-06T01:00:00+00:00", "today.jpg"),
    ] }, { tz: "Asia/Tokyo", now: "2027-01-05T20:00:00Z" });
    expect(week!.days[0].date).toBe("2027-01-06");
    expect(filled(week)).toEqual({ "2027-01-06": { planned: ["today.jpg"] } });
    expect(week!.current).toBe(true);
  });

  it("has no days once the week has passed", () => {
    expect(read({}, { now: "2027-01-11T12:00:00Z" })).toEqual({ days: [], current: false, partial: false });
  });

  it.each(["planned_truncated", "repeating_truncated", "predicted_truncated"])("says when %s cut the read", (flag) => {
    expect(read({ [flag]: true })!.partial).toBe(true);
  });

  it("names a past post without its Instagram id", () => {
    const post = { ...row("2027-01-04T14:00:00+00:00", "Instagram 178414000"),
      provenance: { provider: "instagram_past_posts", origin_handle: null, original_at: null } };
    expect(filled(read({ planned: [post] }))).toEqual({ "2027-01-04": { planned: ["Instagram post"] } });
  });

  it.each([
    ["a missing list", { repeating: undefined }],
    ["a time that is not one", { predicted: [row("soon")] }],
    ["a row that is not one", { planned: [null] }],
  ])("is unread, never empty, for %s", (_, lists) => {
    expect(read(lists)).toBeNull();
  });
});

describe("upcomingRange", () => {
  it("covers the week in every pair of zones", () => {
    // The widest pair, 26 hours apart: the account's Monday starts on the workspace's Saturday, and
    // the other way about its Sunday ends on the workspace's Tuesday.
    const { from, to } = upcomingRange("2027-01-04");
    expect(from <= dateInZone("2027-01-03T10:00:00Z", "Etc/GMT+12")).toBe(true);
    expect(to > dateInZone("2027-01-11T11:59:59Z", "Pacific/Kiritimati")).toBe(true);
  });
});

describe("calendarPlace", () => {
  it("opens the Calendar on the workspace's day, and names it only when the account's day differs", () => {
    const slot = { at: "2027-01-03T15:30:00+00:00", tz: "Asia/Tokyo" };
    expect(calendarPlace(slot, NEW_YORK)).toEqual({ href: "/dashboard/media/calendar?day=2027-01-03", otherDay: "2027-01-03" });
    expect(calendarPlace(slot, "Asia/Tokyo")).toEqual({ href: "/dashboard/media/calendar?day=2027-01-04", otherDay: null });
  });

  it("links a saved Story across midnight on the spring clock change", () => {
    const slot = { at: "2027-03-15T03:30:00Z", tz: NEW_YORK };
    expect(calendarPlace(slot, "UTC", { accountId: "a2", storyId: "saved" })).toEqual({
      href: "/dashboard/media/calendar?day=2027-03-15&account=a2&story=saved",
      otherDay: "2027-03-15",
    });
  });

  it("reads UTC for a workspace without a zone, as the Calendar does", () => {
    expect(calendarPlace({ at: "2027-01-03T15:30:00+00:00", tz: "Asia/Tokyo" }, null))
      .toEqual({ href: "/dashboard/media/calendar?day=2027-01-03", otherDay: "2027-01-03" });
  });
});

it("asks this tier for one account's week on its clock", () => {
  expect(scheduleWeekHref("workspace", A, "2027-01-04", NEW_YORK)).toBe(
    `/api/workspaces/workspace/library/schedule-week?account=${A}&from=2027-01-04&tz=America%2FNew_York`,
  );
});
