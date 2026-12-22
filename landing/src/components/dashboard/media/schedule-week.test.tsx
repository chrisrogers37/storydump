// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ScheduleDialog } from "./schedule-dialog";
import { scheduleWeekHref, type ScheduleWeek } from "@/lib/schedule-week";

const cafe = { id: "11111111-1111-4111-8111-111111111111", state: "active", display_name: "Example Cafe", handle: null, tz: null } as const;
const studio = { ...cafe, id: "22222222-2222-4222-8222-222222222222", display_name: "Example Studio", tz: "Asia/Tokyo" };
const NEW_YORK = "America/New_York";
const day = (date: string, kinds: Partial<ScheduleWeek["days"][number]> = {}) =>
  ({ date, planned: [], repeats: [], slots: [], ...kinds });
const week = (days: ScheduleWeek["days"], state: Partial<ScheduleWeek> = {}): ScheduleWeek =>
  ({ days, current: false, partial: false, ...state });
const january = week([
  day("2027-01-04", { planned: [{ at: "2027-01-04T14:00:00+00:00", name: "menu.jpg" }] }),
  day("2027-01-07", {
    planned: [{ at: "2027-01-07T19:30:00+00:00", name: "harbor.jpg" }],
    repeats: [{ at: "2027-01-07T14:00:00+00:00", name: "menu.jpg" }],
    slots: [{ at: "2027-01-07T14:00:00+00:00" }, { at: "2027-01-07T22:00:00+00:00" }],
  }),
  day("2027-01-10"),
]);

const request = vi.fn<typeof fetch>();
let root: Root;
let host: HTMLDivElement;

beforeEach(async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("fetch", request.mockReset().mockRejectedValue(new Error("Unexpected request")));
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  await act(async () => root.render(<ScheduleDialog
    workspaceId="workspace" item={{ id: "item", file_name: "window-table.jpg" }} onClose={() => {}}
    targets={{ accounts: [cafe, studio], workspaceTz: NEW_YORK }} returnFocusTo={{ current: null }}
  />));
});

afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  vi.unstubAllGlobals();
});

/** Answer the week's read with *body*, and any command with *command*. */
function answer(body: unknown, command: () => Response = () => Response.json({ outcome: "executed" })) {
  request.mockImplementation(async (url) => String(url).includes("/schedule-week?") ? Response.json(body) : command());
}

async function change(field: HTMLInputElement | HTMLSelectElement, value: string) {
  await act(async () => {
    Object.getOwnPropertyDescriptor(Object.getPrototypeOf(field), "value")!.set!.call(field, value);
    field.dispatchEvent(new Event(field instanceof HTMLInputElement ? "input" : "change", { bubbles: true }));
  });
}
const dialog = () => document.querySelector('[role="dialog"]')!;
const choose = (localAt: string) => change(dialog().querySelector<HTMLInputElement>('input[type="datetime-local"]')!, localAt);
const pick = (account: { id: string }) => change(dialog().querySelector("select")!, account.id);
const submit = () => act(async () => dialog().querySelector("form")!.requestSubmit());
const press = (text: string) => act(async () =>
  [...dialog().querySelectorAll("button")].find(({ textContent }) => textContent === text)!.click());

/** Each day the week lists, as its date and what each kind holds. */
function listed() {
  return [...dialog().querySelectorAll("section ol > li")].map((item) => ({
    date: item.firstElementChild!.textContent,
    chosen: item.getAttribute("aria-current") === "date",
    ...Object.fromEntries([...item.querySelectorAll("dt")].map((kind) =>
      [kind.textContent, [...kind.nextElementSibling!.querySelectorAll("li")].map(({ textContent }) => textContent)])),
  }));
}

it("shows the chosen week with each kind apart, and never the Story that is not saved yet", async () => {
  answer(january);
  expect(dialog().textContent).toContain("Choose a time to see what is already coming up that week.");
  expect(request).not.toHaveBeenCalled();
  await choose("2027-01-07T14:00");
  expect(request.mock.calls.map(([url]) => url)).toEqual([scheduleWeekHref("workspace", cafe.id, "2027-01-04", NEW_YORK)]);
  expect(listed()).toEqual([
    { date: "Mon, Jan 4", chosen: false, Planned: ["9:00 AM menu.jpg"] },
    { date: "Thu, Jan 7", chosen: true, Planned: ["2:30 PM harbor.jpg"], Repeats: ["9:00 AM menu.jpg"], "Regular slots": ["9:00 AM", "5:00 PM"] },
    { date: "Sun, Jan 10", chosen: false },
  ]);
  const shown = dialog().querySelector("section")!.textContent;
  expect(shown).toContain("Already coming up on Example Cafe");
  expect(shown).toContain("Mon, Jan 4 to Sun, Jan 10 (America/New_York)");
  expect(shown).toContain("Sun, Jan 10Nothing coming up");
  expect(shown).not.toContain("window-table.jpg");
  expect(dialog().textContent).toContain("Adds one extra Story.");
});

it("reads a regular slot at the same time of day on both sides of a clock change", async () => {
  answer(week([
    day("2027-03-13", { slots: [{ at: "2027-03-13T14:00:00+00:00" }] }),
    day("2027-03-14", { slots: [{ at: "2027-03-14T13:00:00+00:00" }] }),
  ]));
  await choose("2027-03-14T12:00");
  expect(listed()).toEqual([
    { date: "Sat, Mar 13", chosen: false, "Regular slots": ["9:00 AM"] },
    { date: "Sun, Mar 14", chosen: true, "Regular slots": ["9:00 AM"] },
  ]);
});

it("reads again for another week or account, and not for another time in the same week", async () => {
  answer(january);
  await choose("2027-01-07T14:00");
  await choose("2027-01-05T09:00");
  await choose("2027-01-11T09:00");
  await pick(studio);
  expect(request.mock.calls.map(([url]) => url)).toEqual([
    scheduleWeekHref("workspace", cafe.id, "2027-01-04", NEW_YORK),
    scheduleWeekHref("workspace", cafe.id, "2027-01-11", NEW_YORK),
    scheduleWeekHref("workspace", studio.id, "2027-01-11", "Asia/Tokyo"),
  ]);
});

it("never shows one account's week under another", async () => {
  const late = Promise.withResolvers<Response>();
  request.mockReturnValueOnce(late.promise);
  await choose("2027-01-07T14:00");
  answer(week([day("2027-01-07", { planned: [{ at: "2027-01-07T01:00:00+00:00", name: "studio.jpg" }] })]));
  await pick(studio);
  expect(request.mock.calls[0][1]!.signal!.aborted).toBe(true);
  await act(async () => late.resolve(Response.json(january)));
  expect(dialog().querySelector("section")!.textContent).toContain("Already coming up on Example Studio");
  expect(listed()).toEqual([{ date: "Thu, Jan 7", chosen: true, Planned: ["10:00 AM studio.jpg"] }]);

  const next = Promise.withResolvers<Response>();
  request.mockReturnValueOnce(next.promise);
  await pick(cafe);
  expect(dialog().querySelector("section")!.textContent).toBe("Already coming up on Example CafeLoading that week…");
});

it.each([
  ["the network is down", () => Promise.reject(new Error("offline"))],
  ["the read is refused", async () => Response.json({ error: "target_router_unreachable" }, { status: 503 })],
  ["the answer is not a week", async () => Response.json({ outcome: "executed" })],
])("leaves scheduling usable when %s", async (_, read) => {
  request.mockImplementationOnce(read);
  await choose("2027-01-07T14:00");
  expect(dialog().querySelector("section")!.textContent).toContain("That week could not be loaded. You can still schedule this Story.");
  request.mockResolvedValueOnce(Response.json({ outcome: "executed" }));
  await press("Schedule");
  expect(request.mock.calls.at(-1)![0]).toBe("/api/workspaces/workspace/commands/schedule_item");
  expect(dialog().textContent).toContain("One extra Story planned for Example Cafe.");
});

it("keeps the week, on one read, through the question before an override, and there on a wide screen only", async () => {
  answer(january, () => Response.json(
    { reason: "locked", facts: { overridable: true, in_the_way: ["recent"] } }, { status: 409 },
  ));
  const wideOnly = () => dialog().querySelector("section")!.closest('[class~="hidden"][class~="lg:block"]') !== null;
  await choose("2027-01-07T14:00");
  expect(wideOnly()).toBe(false);
  await submit();
  expect(dialog().textContent).toContain("Schedule it anyway?");
  expect(wideOnly()).toBe(true);
  expect(listed()).toHaveLength(3);
  await press("Back");
  expect(wideOnly()).toBe(false);
  expect(listed()).toHaveLength(3);
  expect(request.mock.calls.filter(([url]) => String(url).includes("/schedule-week?"))).toHaveLength(1);
});

it("reads the same week afresh the next time it opens, and shows nothing old meanwhile", async () => {
  answer(january);
  await choose("2027-01-07T14:00");
  await press("Cancel");
  request.mockReturnValueOnce(new Promise(() => {}));
  await choose("2027-01-07T14:00");
  expect(dialog().querySelector("section")!.textContent).toBe("Already coming up on Example CafeLoading that week…");
});

it.each([
  ["a week under way", week([day("2026-12-26", { slots: [{ at: "2026-12-26T14:00:00+00:00" }] }), day("2026-12-27")], { current: true }),
    "Now to Sun, Dec 27 (America/New_York). Stories already due are not listed."],
  ["an empty week", week([day("2026-12-28"), day("2027-01-03")]), "Nothing is coming up that week."],
  ["a week that has passed", week([]), "That week has passed."],
])("says so for %s", async (_, body, copy) => {
  answer(body);
  await choose("2026-12-26T12:00");
  expect(dialog().querySelector("section")!.textContent).toContain(copy);
});

it.each([
  ["a day", [day("2026-12-28", { slots: [{ at: "2026-12-28T14:00:00+00:00" }] }), day("2026-12-29")]],
  ["the week", [day("2026-12-28"), day("2026-12-29")]],
])("never calls %s empty when the read was cut", async (_, days) => {
  answer(week(days, { partial: true }));
  await choose("2026-12-28T12:00");
  const shown = dialog().querySelector("section")!.textContent;
  expect(shown).toContain("There may be more that week than is shown here.");
  expect(shown).not.toMatch(/Nothing (is )?coming up/);
});

it("counts what a crowded day leaves out", async () => {
  const slots = Array.from({ length: 24 }, (_, hour) => ({ at: `2027-01-07T${String(hour).padStart(2, "0")}:00:00+00:00` }));
  answer(week([day("2027-01-07", { slots })]));
  await choose("2027-01-07T14:00");
  const [{ "Regular slots": shown }] = listed() as unknown as Record<string, string[]>[];
  expect(shown).toHaveLength(9);
  expect(shown.at(-1)).toBe("+16 more");
});

it.each([
  ["the same day on both clocks", "2027-01-07T19:00:00+00:00", NEW_YORK, "2027-01-07", "See it on the Calendar."],
  ["another day on the workspace's clock", "2027-01-03T15:30:00+00:00", "Asia/Tokyo", "2027-01-03",
    "See it on the Calendar, under Sun, Jan 3 in the workspace's time zone."],
])("links a saved Story to its Calendar day: %s", async (_, at, tz, date, copy) => {
  answer(january, () => Response.json({ outcome: "executed", schedule_slot_at: at, tz, warnings: [] }));
  await choose("2027-01-07T14:00");
  await submit();
  expect(dialog().querySelector(`a[href="/dashboard/media/calendar?day=${date}"]`)?.textContent).toBe("See it on the Calendar");
  expect(dialog().textContent).toContain(copy);
  expect(dialog().querySelector("section")).toBeNull();
});
