// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ScheduleDialog, askedOutcome } from "./schedule-dialog";

const cafe = { id: "11111111-1111-4111-8111-111111111111", state: "active", display_name: "Example Cafe", handle: null, tz: null } as const;
const studio = { ...cafe, id: "22222222-2222-4222-8222-222222222222", display_name: "Example Studio" };
const UNCONFIRMED = "We couldn't confirm whether this Story was planned. Try again: it won't be planned twice.";

const request = vi.fn<typeof fetch>();
const onClose = vi.fn();
let root: Root;
let host: HTMLDivElement;

const show = (tz: string | null = null) => act(async () => root.render(<ScheduleDialog
  workspaceId="workspace" item={{ id: "item", file_name: "window-table.jpg" }} onClose={onClose}
  targets={{ accounts: [{ ...cafe, tz }, studio], workspaceTz: "America/New_York" }} returnFocusTo={{ current: null }}
/>));

beforeEach(async () => {
  vi.useFakeTimers({ toFake: ["Date"], now: new Date("2027-01-02T12:00:00Z") });
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("fetch", request.mockReset());
  onClose.mockReset();
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  await show();
});

afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

/** Answer each press in turn; an error is a dropped connection. The week's own read always finds an empty week. */
function answer(...presses: (Response | Error | Promise<Response>)[]) {
  request.mockImplementation(async (url) => {
    if (String(url).includes("/schedule-week?")) return Response.json({ days: [], current: false, partial: false });
    const next = presses.shift() ?? new Error("Unexpected request");
    if (next instanceof Error) throw next;
    return next;
  });
}
const refusal = (error: string, facts: object) => Response.json({ error, facts }, { status: 409 });
const replayed = () => Response.json({ outcome: "replayed" });
const signedOut = () => Response.json({ error: "unauthenticated" }, { status: 401 });
/** The item already has a Story on the account. */
const taken = (story: object) => refusal("illegal_transition", { existing: { state: "scheduled", origin: "planned", cancel_requested: false, ...story } });

/** What each press sent. */
const sent = () => request.mock.calls.filter(([url]) => String(url).endsWith("/commands/schedule_item"))
  .map(([, init]) => JSON.parse(String(init!.body)));

const dialog = () => document.querySelector('[role="dialog"]')!;
const notice = () => dialog().querySelector('[role="alert"]')?.textContent;
const noticeLink = () => dialog().querySelector('[role="alert"] a')?.getAttribute("href");
const when = () => dialog().querySelector<HTMLInputElement>('input[type="datetime-local"]')!;
const change = (field: Element, value: string) => act(async () => {
  Object.getOwnPropertyDescriptor(Object.getPrototypeOf(field), "value")!.set!.call(field, value);
  field.dispatchEvent(new Event(field instanceof HTMLInputElement ? "input" : "change", { bubbles: true }));
});
const choose = (localAt: string) => change(when(), localAt);
/** The form's two lists. */
const pick = (list: "account" | "repeat", value: string) =>
  change(dialog().querySelectorAll("select")[list === "account" ? 0 : 1], value);
const press = (text: string) => act(async () =>
  [...dialog().querySelectorAll("button")].find(({ textContent }) => textContent === text)!.click());

it("says why an item stopped qualifying after the page loaded, and keeps what was typed", async () => {
  answer(refusal("media_unsuitable", { source_reason: "source_off" }));
  await choose("2027-01-07T14:00");
  await press("Schedule");
  expect(notice()).toBe("This item can't be scheduled: its source is Off. An owner or admin can change that in Settings, under Posting mix.");
  expect(when().value).toBe("2027-01-07T14:00");
});

it.each([
  ["to its day on the Calendar while its time is still to come", null, { schedule_slot_at: "2027-01-05T01:30:00+00:00" },
    "This item is already scheduled on that account for Mon, Jan 4, 8:30 PM (America/New_York). See it on the Calendar.", "/dashboard/media/calendar?day=2027-01-04"],
  ["to the workspace's day when the account's clock says another", "Asia/Tokyo", { schedule_slot_at: "2027-01-03T15:30:00+00:00" },
    "This item is already scheduled on that account for Mon, Jan 4, 12:30 AM (Asia/Tokyo). See it on the Calendar, under Sun, Jan 3 in the workspace's time zone.", "/dashboard/media/calendar?day=2027-01-03"],
  ["to the Queue once its time has passed", null, { state: "awaiting_approval", schedule_slot_at: "2027-01-02T11:59:00+00:00" },
    "This item is already waiting to post on that account. See it in the Queue.", "/dashboard/queue"],
  ["to the Queue when a regular slot chose it", null, { origin: "cadence", schedule_slot_at: "2027-01-02T11:59:00+00:00" },
    "This item is already waiting to post on that account. See it in the Queue.", "/dashboard/queue"],
  ["nowhere while it is being cancelled", null, { cancel_requested: true, schedule_slot_at: "2027-01-05T01:30:00+00:00" },
    "This item's Story on that account is just being cancelled, so try again in a moment.", undefined],
  ["nowhere when it comes without its time", null, {}, "This item is already scheduled on that account.", undefined],
])("links a Story that already has the item %s", async (_, tz, story, copy, href) => {
  await show(tz);
  answer(taken(story));
  await choose("2027-01-07T14:00");
  await press("Schedule");
  expect(notice()).toBe(copy);
  expect(noticeLink()).toBe(href);
});

it("sends one request when a button is pressed twice", async () => {
  const first = Promise.withResolvers<Response>(), second = Promise.withResolvers<Response>();
  answer(first.promise, second.promise);
  await choose("2027-01-07T14:00");
  await press("Schedule");
  await press("Schedule");
  expect(sent()).toHaveLength(1);
  await act(async () => first.resolve(refusal("locked", { overridable: true, in_the_way: ["recent"] })));
  await press("Schedule anyway");
  await press("Schedule anyway");
  expect(sent()).toHaveLength(2);
  await act(async () => second.resolve(Response.json({ outcome: "executed" })));
  expect(dialog().textContent).toContain("One extra Story planned for Example Cafe.");
});

it("shows the Story as planned when a second press finds that the first one worked", async () => {
  answer(new Error("offline"), replayed());
  await choose("2027-01-07T14:00");
  await press("Schedule");
  expect(notice()).toBe(UNCONFIRMED);
  await press("Schedule");
  expect(sent()[1]).toEqual(sent()[0]);
  expect(notice()).toBeUndefined();
  expect(dialog().textContent).toContain(
    "One extra Story planned for Example Cafe. Scheduled for Thu, Jan 7, 2:00 PM (America/New_York).");
});

it("stays on the question when the answer to an override is lost, and asks it again as the same try", async () => {
  answer(refusal("locked", { overridable: true, in_the_way: ["recent"] }), new Error("offline"), replayed());
  await choose("2027-01-07T14:00");
  await press("Schedule");
  await press("Schedule anyway");
  expect(dialog().textContent).toContain("It was posted on this account recently. Schedule it anyway?");
  expect(notice()).toBe(UNCONFIRMED);
  await press("Schedule anyway");
  expect(sent()[2]).toEqual(sent()[1]);
  expect(sent()[2].override_locks).toBe(true);
  expect(dialog().textContent).toContain("One extra Story planned for Example Cafe.");
});

it.each([
  ["time", () => choose("2027-01-08T14:00"), () => choose("2027-01-07T14:00"), { local_at: "2027-01-08T14:00" }],
  ["account", () => pick("account", studio.id), () => pick("account", cafe.id), { ig_account_id: studio.id }],
  ["repeat", () => pick("repeat", "week"), () => pick("repeat", "never"), { repeat: { unit: "week", every: 1, days: [4] } }],
])("sends another %s as a try of its own, retries it as that, and still knows the first one", async (_, another, back, asked) => {
  answer(new Error("offline"), new Error("offline"), new Error("offline"), replayed());
  await choose("2027-01-07T14:00");
  await press("Schedule");
  await another();
  await press("Schedule");
  await press("Schedule");
  expect(notice()).toBe(UNCONFIRMED);
  await back();
  await press("Schedule");
  const [first, other, otherAgain, firstAgain] = sent();
  expect(other).toMatchObject(asked);
  expect(other.submission_id).not.toBe(first.submission_id);
  expect(otherAgain).toEqual(other);
  expect(firstAgain).toEqual(first);
  expect(dialog().textContent).toContain("One extra Story planned for Example Cafe.");
});

it.each([
  ["the same time", "2027-01-07T14:00"],
  ["another time", "2027-01-08T14:00"],
])("still knows a lost try when nobody is signed in at the next press, for %s", async (_, next) => {
  answer(new Error("offline"), signedOut(), replayed());
  await choose("2027-01-07T14:00");
  await press("Schedule");
  await choose(next);
  await press("Schedule");
  expect(notice()).toContain("This Story may already be planned.");
  await choose("2027-01-07T14:00");
  await press("Schedule");
  expect(sent()[2]).toEqual(sent()[0]);
  expect(dialog().textContent).toContain("One extra Story planned for Example Cafe.");
});

it("links the Story a lost try planned when the next press is refused for it", async () => {
  answer(new Error("offline"), taken({ schedule_slot_at: "2027-01-07T19:00:00+00:00" }));
  await choose("2027-01-07T14:00");
  await press("Schedule");
  await press("Schedule");
  expect(notice()).toBe("This item is already scheduled on that account for Thu, Jan 7, 2:00 PM (America/New_York). See it on the Calendar.");
});

it("lets a lost try go when it closes, and says that a Story may have been planned", async () => {
  answer(new Error("offline"), signedOut(), Response.json({ outcome: "executed" }));
  await choose("2027-01-07T14:00");
  await press("Schedule");
  await press("Schedule");
  await press("Cancel");
  expect(onClose).toHaveBeenLastCalledWith(true);
  await choose("2027-01-07T14:00");
  await press("Schedule");
  expect(sent()[2].submission_id).not.toBe(sent()[0].submission_id);
});

it("does not say so after a refusal", async () => {
  answer(refusal("media_unsuitable", { source_reason: "source_off" }));
  await choose("2027-01-07T14:00");
  await press("Schedule");
  await press("Cancel");
  expect(onClose).toHaveBeenLastCalledWith(false);
});

it("describes a series the first try saved by what it asked for", () => {
  const plan = { accountId: cafe.id, itemId: "item", localAt: "2027-01-07T14:00" };
  expect(askedOutcome({ ...plan, repeat: { unit: "week", every: 2, days: [4] } }, "Asia/Tokyo")).toEqual({
    when: "Thu, Jan 7, 2:00 PM (Asia/Tokyo)", slot: null, repeats: "every 2 weeks on Thu at 2:00 PM", noChat: false,
  });
  // With no day chosen, a weekly series goes on the date's own.
  expect(askedOutcome({ ...plan, repeat: { unit: "week" } }, "Asia/Tokyo").repeats).toBe("every week on Thu at 2:00 PM");
  expect(askedOutcome(plan, "Asia/Tokyo").repeats).toBeNull();
});
