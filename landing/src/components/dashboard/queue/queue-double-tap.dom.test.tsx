// @vitest-environment jsdom

/** A second tap in the Queue, which lands on the Story that came up when a row left or lost its buttons. */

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
const second = sibling("22222222-2222-4222-8222-222222222222", "Rehearsal.jpg");
const last = sibling("33333333-3333-4333-8333-333333333333", "Encore.jpg");
/** What an approval leaves: the Story stays in the list, without buttons. */
const approved = { ...story, state: "approved", entered_state_at: "2027-01-07T14:05:00Z" } as Intent;

let host: HTMLDivElement;
let root: Root;
let clock: number;
const send = vi.fn();

const draw = (intents: Intent[]) => act(() => root.render(
  <QueueList workspaceId="workspace" intents={intents} tz="UTC" apiPublishingEnabled dryRun={false} truncatedAt={null} />,
));
const button = (row: Intent, label: string) =>
  [...[...host.querySelectorAll("li")].find((li) => li.textContent!.startsWith(row.file_name))!.querySelectorAll("button")]
    .find(({ textContent }) => textContent === label)!;
/** Presses a button *ms* later. */
const press = async (ms: number, pressed: HTMLElement) => { clock += ms; await act(async () => pressed.click()); };
/** The Stories a request went out for, in order. */
const sent = () => send.mock.calls.map(([, init]) => JSON.parse(init.body).intent_id);

beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("fetch", send.mockReset().mockImplementation(async () => Response.json({})));
  clock = 0;
  vi.spyOn(performance, "now").mockImplementation(() => clock);
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  draw([story, second, last]);
});

afterEach(() => {
  act(() => root.unmount());
  host.remove();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it.each([
  ["Posted myself", [second, last]],
  ["Skip", [second, last]],
  ["Approve", [approved, second, last]],
])("on %s decides nothing for half a second, and leaves the button and the focus as they are", async (label, reread) => {
  await press(0, button(story, label));
  // However long the list takes to be read again.
  clock += 3_000;
  draw(reread);
  const next = button(second, label);
  next.focus();
  await press(499, next);
  expect(sent()).toEqual([story.id]);
  expect(next.disabled).toBe(false);
  expect(document.activeElement).toBe(next);
  await press(1, next);
  expect(sent()).toEqual([story.id, second.id]);
});

it("waits again when a further row leaves, also one without buttons, as a Story that has posted", async () => {
  draw([approved, second, last]);
  clock += 400;
  draw([second, last]);
  await press(499, button(second, "Skip"));
  draw([last]);
  await press(499, button(last, "Skip"));
  expect(sent()).toEqual([]);
  await press(1, button(last, "Skip"));
  expect(sent()).toEqual([last.id]);
});

it("takes a tap at once where no row left: the list was read again, or another Story came", async () => {
  draw([story, second, last].map((intent) => ({ ...intent })));
  await press(0, button(second, "Skip"));
  draw([story, second, sibling("44444444-4444-4444-8444-444444444444", "Soundcheck.jpg"), last]);
  await press(0, button(last, "Skip"));
  expect(sent()).toEqual([second.id, last.id]);
});

it("takes the answer to a question that is open over the list at once", async () => {
  await press(0, button(last, "Reject"));
  draw([second, last]);
  await press(0, [...document.querySelectorAll<HTMLElement>('[role="dialog"] button')].find(({ textContent }) => textContent === "Reject")!);
  expect(sent()).toEqual([last.id]);
});
