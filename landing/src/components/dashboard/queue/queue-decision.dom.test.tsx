// @vitest-environment jsdom

/** What the Queue says after Posted myself, Skip and Reject, in the place of the row that goes. */

import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { Intent } from "@/lib/intents";
import { QueueList } from "./queue-list";

const refresh = vi.hoisted(() => vi.fn());
vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh }) }));

const story = {
  id: "11111111-1111-4111-8111-111111111111", state: "awaiting_approval", ig_account_id: "account",
  media_item_id: "item", schedule_slot_at: "2027-01-07T14:00:00Z", approval_mode: "manual", approval_rule: null,
  published_via: null, publish_step: null, cancel_requested: false, ig_permalink: null,
  entered_state_at: "2027-01-07T14:00:00Z", created_at: "2027-01-07T14:00:00Z", origin: "cadence",
  scheduled_by_user_id: null, scheduled_by: null, tz: "UTC", miss_reason: null, repeat: null,
  file_name: "Concert night.jpg", media_kind: "image", has_thumbnail: false, thumbnail_version: null,
  caption: null, category: null, link_url: null, account_handle: "example_creator", account_display_name: null,
} as unknown as Intent;
const sibling = (id: string, file_name: string) => ({ ...story, id, media_item_id: id, file_name });
const first = sibling("22222222-2222-4222-8222-222222222222", "Rehearsal.jpg");
const last = sibling("33333333-3333-4333-8333-333333333333", "Encore.jpg");

let host: HTMLDivElement;
let root: Root;

const draw = (intents: Intent[]) => act(() => root.render(
  <QueueList workspaceId="workspace" intents={intents} tz="UTC" apiPublishingEnabled={false} dryRun={false}
    truncatedAt={null} emptyState={<p>Empty Queue.</p>} />,
));
const buttons = (label: string) => [...document.querySelectorAll("button")].filter((b) => b.textContent === label);

const button = (row: Intent, label: string) =>
  [...[...host.querySelectorAll("li")].find((li) => li.textContent!.startsWith(row.file_name))!.querySelectorAll("button")]
    .find(({ textContent }) => textContent === label)!;

/** Taps *row*'s button, and Reject's own question after it. */
async function tap(label: string, reply: unknown, { status = 200, row = story } = {}) {
  vi.stubGlobal("fetch", vi.fn(async () => Response.json(reply, { status })));
  await act(async () => button(row, label).click());
  if (label === "Reject") await act(async () => buttons("Reject").at(-1)!.click());
}
/** The one region that is always there, whatever it says: for a screen reader only. */
const region = () => host.querySelector<HTMLElement>(":scope > [role=status]")!;
/** The list as it reads: a Story by its name, the line in full. */
const list = () => [...host.querySelectorAll("li")].map((li) => li.querySelector("button") ? li.querySelector("p")!.textContent : li.textContent);
const scrolled = vi.fn();
/** The page's clock. In the moment after a row has left, the list takes no tap. */
let clock: number;

beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  refresh.mockReset();
  scrolled.mockReset();
  clock = 0;
  vi.spyOn(performance, "now").mockImplementation(() => clock);
  HTMLElement.prototype.scrollIntoView = function (this: Element, how) { scrolled(this.textContent, how); };
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({})));
  draw([first, story, last]);
});

afterEach(() => {
  act(() => root.unmount());
  host.remove();
  Reflect.deleteProperty(HTMLElement.prototype, "scrollIntoView");
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const TAPS = [
  ["Posted myself", "posted", "Marked as posted."],
  ["Skip", "skipped", "Skipped. It can come up again later."],
  ["Reject", "rejected", "Rejected. It stays out until someone allows it again in the Library."],
] as const;

it.each(TAPS)("puts what %s did in the row's place at once, in sight, and keeps it there", async (label, state, text) => {
  const before = region();
  expect(before.textContent).toBe("");
  await tap(label, { outcome: "executed", intent_id: story.id, state });
  const said = `Concert night.jpg · example_creator ${text}`;
  expect(list()).toEqual(["Rehearsal.jpg", said, "Encore.jpg"]);
  expect(scrolled).toHaveBeenCalledExactlyOnceWith(said, { block: "nearest" });
  // A screen reader hears a region that was there before its words.
  expect(region()).toBe(before);
  expect(before.textContent).toBe(said);
  expect(refresh).toHaveBeenCalledOnce();
  draw([first, last]);
  expect(list()).toEqual(["Rehearsal.jpg", said, "Encore.jpg"]);
  expect(region()).toBe(before);
  expect(scrolled).toHaveBeenCalledOnce();
});

it("keeps an ended Story away when the next tap comes before the list is read again", async () => {
  await tap("Skip", { outcome: "executed", intent_id: story.id, state: "skipped" });
  clock += 500;
  let answer!: (reply: Response) => void;
  vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>((done) => { answer = done; })));
  await act(async () => button(last, "Skip").click());
  expect(list()).toEqual(["Rehearsal.jpg", "Encore.jpg"]);
  await act(async () => answer(Response.json({ outcome: "executed", intent_id: last.id, state: "skipped" })));
  expect(list()).toEqual(["Rehearsal.jpg", "Encore.jpg · example_creator Skipped. It can come up again later."]);
});

it("stays under the rows it stood below when others come and go", async () => {
  await tap("Skip", { outcome: "executed", intent_id: last.id, state: "skipped" }, { row: last });
  const said = "Encore.jpg · example_creator Skipped. It can come up again later.";
  draw([sibling("44444444-4444-4444-8444-444444444444", "Soundcheck.jpg"), first, sibling("55555555-5555-4555-8555-555555555555", "Backstage.jpg")]);
  expect(list()).toEqual(["Soundcheck.jpg", "Rehearsal.jpg", said, "Backstage.jpg"]);
  draw([sibling("55555555-5555-4555-8555-555555555555", "Backstage.jpg")]);
  expect(list()).toEqual([said, "Backstage.jpg"]);
});

it("stands above the empty Queue after the last one, and in the list until that is read", async () => {
  draw([story]);
  clock += 500;
  await tap("Posted myself", { outcome: "executed", intent_id: story.id, state: "posted" });
  const said = "Concert night.jpg · example_creator Marked as posted.";
  expect(list()).toEqual([said]);
  expect(host.textContent).not.toContain("Nothing is waiting");
  draw([]);
  expect(list()).toEqual([]);
  expect(host.textContent).toBe(`${said}${said}Empty Queue.`);
  expect(scrolled).toHaveBeenLastCalledWith(said, { block: "nearest" });
});

it.each([
  [{ state: "skipped", settled_by: "Maya" }, "Already skipped by Maya. Your tap changed nothing."],
  [{ state: "posted", settled_by: null }, "Already posted. Your tap changed nothing."],
  [{ state: "posted", settled_by: "Maya", published_via: "dry_run" }, "This Story already finished as a simulation. Your tap changed nothing."],
  [{ state: "expired", settled_by: null }, "Already expired. Your tap changed nothing."],
  [{ state: "publishing", settled_by: null }, "This Story had already moved on. Your tap changed nothing."],
])("says who or what was faster, under the row and then in its place: %j", async (settled, text) => {
  await tap("Posted myself", { outcome: "answered", intent_id: story.id, ...settled });
  expect([...host.querySelectorAll("li")[1].querySelectorAll("[role=status]")].at(-1)!.textContent).toBe(text);
  expect(region().textContent).toBe("");
  draw([first, last]);
  expect(list()[1]).toBe(`Concert night.jpg · example_creator ${text}`);
  expect(region().textContent).toBe(list()[1]);
});

it("leaves a Story that goes on in the list, with the line under it", async () => {
  await tap("Skip", { outcome: "answered", intent_id: story.id, state: "approved", settled_by: "Maya" });
  draw([first, { ...story, state: "approved" }, last]);
  expect(host.querySelectorAll("li")).toHaveLength(3);
  expect(host.querySelectorAll("li")[1].textContent).toContain("Already approved by Maya. Your tap changed nothing.");
});

it("says so when the same tap was received before", async () => {
  await tap("Skip", { outcome: "replayed" });
  draw([first, last]);
  expect(list()[1]).toContain("Storydump had already received this tap.");
});

it("keeps a refusal under its row, and in its place once the row is gone", async () => {
  await tap("Skip", { error: "illegal_transition" }, { status: 409 });
  expect(region().textContent).toBe("");
  expect(host.querySelector("li [role=alert]")?.textContent).toContain("already moved on");
  draw([first, last]);
  expect(list()[1]).toMatch(/^Concert night\.jpg · example_creator This post already moved on/);
  expect(region().querySelector("[role=alert]")?.textContent).toBe(list()[1]);
});

it.each([[500, "target_error"], [503, "target_router_unreachable"]])("keeps no word of an answer that was lost (%i): the tap may have gone through", async (status, error) => {
  await tap("Skip", { error }, { status });
  expect(host.querySelector("li [role=alert]")?.textContent).toContain("Nothing changed");
  draw([first, last]);
  expect(list()).toEqual(["Rehearsal.jpg", "Encore.jpg"]);
  expect(region().textContent).toBe("");
});

it("takes no second tap while the line is new, for the Story that came up below it", async () => {
  await tap("Posted myself", { outcome: "executed", intent_id: story.id, state: "posted" });
  const same = button(last, "Posted myself");
  clock += 499;
  await act(async () => same.click());
  expect(fetch).toHaveBeenCalledOnce();
  clock += 1;
  await act(async () => same.click());
  expect(fetch).toHaveBeenCalledTimes(2);
});

it.each([
  { outcome: "executed", state: "posted", intent_id: first.id },
  { outcome: "executed", state: "skipped", intent_id: story.id },
  {},
])("claims nothing from an answer that doesn't fit, and leaves the row to the re-read: %j", async (reply) => {
  await tap("Posted myself", reply);
  expect(list()).toEqual(["Rehearsal.jpg", "Concert night.jpg", "Encore.jpg"]);
  draw([first, last]);
  expect(list()).toEqual(["Rehearsal.jpg", "Encore.jpg"]);
  expect(region().textContent).toBe("");
  expect(refresh).toHaveBeenCalledOnce();
});

it("makes room for the next tap's line", async () => {
  await tap("Skip", { outcome: "executed", intent_id: story.id, state: "skipped" });
  draw([first, last]);
  clock += 500;
  await tap("Posted myself", { outcome: "executed", intent_id: last.id, state: "posted" }, { row: last });
  expect(list()).toEqual(["Rehearsal.jpg", "Encore.jpg · example_creator Marked as posted."]);
});
